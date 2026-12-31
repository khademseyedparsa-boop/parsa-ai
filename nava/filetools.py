"""Safe, offline reading of uploaded files and ZIP archives (stdlib only).

Everything here works on in-memory bytes with hard limits, so a hostile or huge ZIP
cannot exhaust memory or write files to unexpected places.
"""
from __future__ import annotations

import io
import re
import struct
import zipfile
import zlib
import xml.etree.ElementTree as ET

from . import config

# Extensions that are treated as readable plain text (also inside ZIP archives).
TEXT_EXTS = {
    ".txt", ".text", ".log", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".jsonl",
    ".xml", ".html", ".htm", ".xhtml", ".css", ".scss", ".js", ".mjs", ".cjs", ".jsx", ".ts",
    ".tsx", ".py", ".pyw", ".java", ".kt", ".c", ".h", ".cpp", ".cc", ".hpp", ".cs", ".go",
    ".rs", ".rb", ".php", ".swift", ".sql", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".conf",
    ".env", ".bat", ".cmd", ".ps1", ".sh", ".srt", ".vtt", ".tex", ".properties", ".gradle",
    ".vue", ".svg", ".gitignore", ".editorconfig", ".dockerfile",
}
IMAGE_EXTS = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
              ".webp": "image/webp", ".bmp": "image/bmp"}
OFFICE_EXTS = {".docx", ".xlsx", ".pptx"}
ZIP_EXTS = {".zip", ".apk", ".jar", ".epub", ".xpi", ".crx"}

_MIME_BY_EXT = {
    ".zip": "application/zip", ".pdf": "application/pdf", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


class FileError(Exception):
    """User-facing upload problem (Persian message)."""


def fa_int(n: int) -> str:
    return str(int(n)).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def human_size(n: int) -> str:
    n = float(n or 0)
    if n < 1024:
        return f"{fa_int(n)} بایت"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f}".replace(".", "٫") + " کیلوبایت"
    return f"{n / (1024 * 1024):.1f}".replace(".", "٫") + " مگابایت"


def sanitize_name(raw: str, default: str = "file") -> str:
    """Display-safe filename: no directories, control chars or Windows-reserved symbols."""
    s = str(raw or "").replace("\\", "/").split("/")[-1]
    s = re.sub(r"[\x00-\x1f\x7f]", "", s)
    s = re.sub(r'[<>:"|?*]', "_", s).strip(" .")
    s = " ".join(s.split())
    if not s:
        s = default
    if len(s) > 110:
        stem, dot, ext = s.rpartition(".")
        if dot and len(ext) <= 10:
            s = stem[: 110 - len(ext) - 1] + "." + ext
        else:
            s = s[:110]
    return s


def ext_of(name: str) -> str:
    m = re.search(r"(\.[A-Za-z0-9]{1,10})$", str(name or ""))
    return m.group(1).lower() if m else ""


def stored_ext(name: str) -> str:
    """Extension we are willing to use for the stored copy on disk."""
    ext = ext_of(name)
    safe = {".zip", ".pdf", ".docx", ".xlsx", ".pptx", ".txt", ".md", ".csv", ".json", ".xml", ".html",
            ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".py", ".js", ".css", ".log", ".wav"}
    return ext if ext in safe else ".bin"


def sniff_image_mime(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:2] == b"BM":
        return "image/bmp"
    return None


def image_size(data: bytes, mime: str | None = None) -> tuple[int, int] | None:
    """Read pixel dimensions from image headers (PNG/GIF/JPEG/BMP/WebP)."""
    mime = mime or sniff_image_mime(data)
    try:
        if mime == "image/png" and len(data) >= 24:
            w, h = struct.unpack(">II", data[16:24])
            return (int(w), int(h)) if w and h else None
        if mime == "image/gif" and len(data) >= 10:
            w, h = struct.unpack("<HH", data[6:10])
            return (int(w), int(h)) if w and h else None
        if mime == "image/bmp" and len(data) >= 26:
            w, h = struct.unpack("<ii", data[18:26])
            return (abs(int(w)), abs(int(h))) if w and h else None
        if mime == "image/jpeg":
            i = 2
            n = len(data)
            while i + 9 < n:
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
                if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return (int(w), int(h)) if w and h else None
                if seg_len < 2:
                    break
                i += 2 + seg_len
        if mime == "image/webp" and len(data) >= 30:
            chunk = data[12:16]
            if chunk == b"VP8X":
                w = 1 + int.from_bytes(data[24:27], "little")
                h = 1 + int.from_bytes(data[27:30], "little")
                return (w, h)
            if chunk == b"VP8 ":
                w = struct.unpack("<H", data[26:28])[0] & 0x3FFF
                h = struct.unpack("<H", data[28:30])[0] & 0x3FFF
                return (w, h) if w and h else None
            if chunk == b"VP8L" and len(data) >= 25:
                bits = struct.unpack("<I", data[21:25])[0]
                w = 1 + (bits & 0x3FFF)
                h = 1 + ((bits >> 14) & 0x3FFF)
                return (w, h)
    except Exception:
        return None
    return None


def _decode_text(data: bytes, strict: bool = False) -> str | None:
    if not data:
        return ""
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except Exception:
            return None
    if not strict and b"\x00" in data[:2048]:
        return None
    for enc in ("utf-8-sig", "utf-8", "cp1256", "windows-1256", "latin-1"):
        try:
            return data.decode(enc)
        except Exception:
            continue
    return None


def _looks_textual(data: bytes, ext: str = "") -> bool:
    if ext in TEXT_EXTS:
        return True
    if not data:
        return False
    sample = data[:2048]
    if b"\x00" in sample:
        return False
    try:
        sample.decode("utf-8")
    except Exception:
        try:
            sample.decode("cp1256")
        except Exception:
            try:
                sample.decode("latin-1")
            except Exception:
                return False
    # Reject binary blobs that merely happen to decode as latin-1.
    printable = sum(1 for b in sample if b in (9, 10, 13) or 32 <= b < 127 or b >= 128)
    return printable / max(1, len(sample)) > 0.85


def _clip(text: str, limit: int = config.MAX_EXTRACT_CHARS) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "\n… (ادامهٔ متن به دلیل حجم زیاد حذف شد)"


def _extract_docx(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())
        xml = zf.read("word/document.xml") if "word/document.xml" in names else b""
        if not xml:
            return ""
        if len(xml) > 12 * 1024 * 1024:
            xml = xml[: 12 * 1024 * 1024]
        root = ET.fromstring(xml)
        wns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        paras = []
        for p in root.iter(wns + "p"):
            txt = "".join(t.text or "" for t in p.iter(wns + "t")).strip()
            if txt:
                paras.append(txt)
        return "\n".join(paras)


def _extract_pptx(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        slides = []
        for n in zf.namelist():
            m = re.match(r"ppt/slides/slide(\d+)\.xml$", n)
            if m:
                slides.append((int(m.group(1)), n))
        slides.sort()
        out = []
        for idx, name in slides:
            info = zf.getinfo(name)
            if info.file_size > 4 * 1024 * 1024:
                continue
            root = ET.fromstring(zf.read(name))
            texts = [t.text.strip() for t in root.iter("{http://schemas.openxmlformats.org/drawingml/2006/main}t")
                     if t.text and t.text.strip()]
            if texts:
                out.append(f"اسلاید {idx}: " + " | ".join(texts))
        return "\n".join(out)


def _extract_xlsx(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            info = zf.getinfo("xl/sharedStrings.xml")
            if info.file_size < 12 * 1024 * 1024:
                root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
                for si in root.iter(ns + "si"):
                    shared.append("".join(t.text or "" for t in si.iter(ns + "t")))
        sheets = sorted(
            [(int(m.group(1)), n) for n in names for m in [re.match(r"xl/worksheets/sheet(\d+)\.xml$", n)] if m]
        )
        ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
        out: list[str] = []
        total_chars = 0
        for idx, name in sheets:
            info = zf.getinfo(name)
            if info.file_size > 8 * 1024 * 1024:
                continue
            root = ET.fromstring(zf.read(name))
            rows_out = []
            for r_i, row in enumerate(root.iter(ns + "row")):
                if r_i >= 300:
                    rows_out.append("… (سطرهای بیشتر حذف شد)")
                    break
                cells = []
                for c in row.findall(ns + "c"):
                    t = c.get("t") or ""
                    v = c.find(ns + "v")
                    if t == "s":
                        try:
                            cells.append(shared[int(v.text) if v is not None else -1])
                        except Exception:
                            cells.append("")
                    elif t == "inlineStr":
                        cells.append("".join(x.text or "" for x in c.iter(ns + "t")))
                    else:
                        cells.append((v.text or "") if v is not None else "")
                    if len(cells) >= 40:
                        break
                line = " | ".join(x.strip() for x in cells).strip(" |")
                if line:
                    rows_out.append(line)
            if rows_out:
                out.append(f"برگه {idx}:\n" + "\n".join(rows_out))
                total_chars += sum(len(x) for x in rows_out)
                if total_chars > 40000:
                    out.append("… (برگه‌های بیشتر حذف شد)")
                    break
        return "\n\n".join(out)


def extract_office(name: str, data: bytes) -> str:
    """Extract readable text from docx/xlsx/pptx bytes; '' when unsupported."""
    ext = ext_of(name)
    try:
        if ext == ".docx":
            return _extract_docx(data)
        if ext == ".xlsx":
            return _extract_xlsx(data)
        if ext == ".pptx":
            return _extract_pptx(data)
    except Exception:
        return ""
    return ""


_PDF_STREAM_RE = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.S)
_PDF_STR_RE = re.compile(rb"\((?:\\.|[^\\()])*\)")


def _pdf_unescape(raw: bytes) -> str:
    s = raw[1:-1]
    s = re.sub(rb"\\([nrtbf()\\])", lambda m: {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"", b"f": b"",
                                               b"(": b"(", b")": b")", b"\\": b"\\"}[m.group(1)], s)
    s = re.sub(rb"\\[0-7]{1,3}", lambda m: bytes([int(m.group(0)[1:], 8) & 0xFF]), s)
    return s.decode("latin-1", "ignore")


def _extract_pdf(data: bytes) -> str:
    """Very small PDF text extractor (simple PDFs with FlateDecode streams)."""
    chunks: list[str] = []
    for m in _PDF_STREAM_RE.finditer(data[:8 * 1024 * 1024]):
        raw = m.group(1)
        try:
            dec = zlib.decompress(raw)
        except Exception:
            dec = raw
        if b"BT" not in dec or (b"Tj" not in dec and b"TJ" not in dec):
            continue
        # Only pull strings from text-showing operators.
        parts: list[str] = []
        for tm in re.finditer(rb"\[(.*?)\]\s*TJ|(\((?:\\.|[^\\()])*\))\s*Tj", dec, re.S):
            seg = tm.group(1) if tm.group(1) is not None else tm.group(2)
            if seg is None:
                continue
            for sm in _PDF_STR_RE.finditer(seg if tm.group(1) is not None else seg + b" "):
                parts.append(_pdf_unescape(sm.group(0)))
            if tm.group(1) is not None and re.search(rb"\)\s*-?\d", seg):
                pass
        text = "".join(parts)
        if len(text) >= 20:
            chunks.append(text)
        if sum(len(c) for c in chunks) > 20000:
            break
    out = "\n".join(chunks)
    # Latin-1 decoded PDFs are often binary gibberish; only accept mostly readable text.
    if not out:
        return ""
    good = sum(1 for ch in out if ch.isprintable() or ch in "\n\t")
    letters = sum(1 for ch in out if ch.isalpha())
    if good / max(1, len(out)) < 0.9 or letters < 15:
        return ""
    return out


def _zip_read_entry(zf: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> bytes:
    with zf.open(info, "r") as fh:
        return fh.read(limit + 1)


def _extract_zip(name: str, data: bytes) -> dict:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except Exception:
        return {"kind": "other", "mime": "application/octet-stream", "summary": "فایل زیپ معتبر نبود یا آسیب‌دیده است.",
                "text": "", "info": {}}
    infos = zf.infolist()
    total_files = sum(1 for i in infos if not i.is_dir())
    dirs = sum(1 for i in infos if i.is_dir())
    listing: list[str] = []
    sections: list[str] = []
    text_chars = 0
    notes: list[str] = []
    read_files = 0
    consumed = 0
    entries_shown = 0
    too_many = len(infos) > config.MAX_ZIP_ENTRIES
    for info in infos[: config.MAX_ZIP_ENTRIES]:
        nm = sanitize_name(info.filename, "file")
        if info.is_dir():
            if entries_shown < 60:
                listing.append(f"[پوشه] {info.filename}")
                entries_shown += 1
            continue
        if entries_shown < 60:
            listing.append(f"{info.filename} ({human_size(info.file_size)})")
            entries_shown += 1
        if info.flag_bits & 0x1:
            notes.append("برخی فایل‌ها رمزگذاری‌شده بودند و خوانده نشدند")
            continue
        if info.file_size > config.MAX_ZIP_ENTRY_BYTES:
            notes.append("برخی فایل‌های خیلی بزرگ نادیده گرفته شدند")
            continue
        if consumed + max(0, info.file_size) > config.MAX_ZIP_TOTAL_BYTES:
            notes.append("حجم باز شدهٔ زیپ زیاد بود؛ ادامهٔ فایل‌ها خوانده نشد")
            continue
        try:
            raw = _zip_read_entry(zf, info, config.MAX_ZIP_ENTRY_BYTES)
        except Exception:
            notes.append("برخی فایل‌های داخل زیپ قابل خواندن نبودند")
            continue
        if len(raw) > config.MAX_ZIP_ENTRY_BYTES:
            notes.append("برخی فایل‌های خیلی بزرگ نادیده گرفته شدند")
            continue
        consumed += len(raw)
        read_files += 1
        ext = ext_of(info.filename)
        text = ""
        label = ""
        if ext in OFFICE_EXTS and raw[:2] == b"PK":
            text = extract_office(info.filename, raw)
            label = "سند آفیس"
        elif ext == ".pdf" or raw.startswith(b"%PDF-"):
            text = _extract_pdf(raw)
            label = "PDF"
        elif _looks_textual(raw, ext) and info.filename.rsplit(".", 1)[-1].lower() != "zip":
            decoded = _decode_text(raw)
            if decoded is not None:
                text = decoded
                label = "متن"
        elif sniff_image_mime(raw):
            label = "تصویر"
        elif ext in ZIP_EXTS:
            label = "زیپ تودرتو (فقط نام فهرست شد)"
        else:
            label = "فایل"
        if text.strip():
            remain = config.MAX_EXTRACT_CHARS - text_chars
            if remain > 200:
                snippet = text.strip()[: remain - 120]
                sections.append(f"### {info.filename}\n{snippet}")
                text_chars += len(snippet)
            else:
                notes.append("متن برخی فایل‌ها به دلیل پر شدن ظرفیت خوانده نشد")
        elif label in ("تصویر", "فایل"):
            pass
        if text_chars >= config.MAX_EXTRACT_CHARS:
            notes.append("متن استخراج‌شده به سقف حجم رسید")
            break
    if too_many:
        notes.append(f"زیپ بیش از {fa_int(config.MAX_ZIP_ENTRIES)} مورد دارد؛ فقط بخشی بررسی شد")
    # Deduplicate notes while keeping order.
    seen = set()
    notes = [n for n in notes if not (n in seen or seen.add(n))]
    listing_text = "\n".join(listing)
    if total_files > entries_shown:
        listing_text += f"\n… و {fa_int(max(0, total_files - entries_shown))} فایل دیگر"
    parts = [f"[فهرست فایل‌های زیپ «{name}» — {fa_int(total_files)} فایل" + (f"، {fa_int(dirs)} پوشه" if dirs else "") + "]", listing_text]
    if notes:
        parts.append("[یادداشت] " + "؛ ".join(notes))
    if sections:
        parts.append("[متن فایل‌های قابل خواندن]\n" + "\n\n".join(sections))
    full_text = "\n\n".join(parts)
    summary = f"زیپ · {fa_int(total_files)} فایل" + (f" · {fa_int(dirs)} پوشه" if dirs else "")
    if notes:
        summary += " · با محدودیت خواندن"
    return {"kind": "zip", "mime": "application/zip", "summary": summary, "text": _clip(full_text),
            "info": {"files": total_files, "dirs": dirs, "listing": listing_text[:1500], "notes": notes}}


def process_upload(name: str, data: bytes) -> dict:
    """Classify an uploaded file and extract readable text (never raises for bad content)."""
    name = sanitize_name(name)
    size = len(data)
    if size > config.MAX_UPLOAD_BYTES:
        raise FileError("حجم فایل بیشتر از حد مجاز (۱۲ مگابایت) است.")
    ext = ext_of(name)
    img_mime = sniff_image_mime(data)
    result: dict
    if img_mime:
        w, h = image_size(data, img_mime) or (0, 0)
        dims = f"{fa_int(w)}×{fa_int(h)}" if w and h else "ابعاد نامشخص"
        label = {"image/png": "PNG", "image/jpeg": "JPG", "image/gif": "GIF", "image/webp": "WebP", "image/bmp": "BMP"}.get(img_mime, "تصویر")
        summary = f"تصویر {dims} ({label})"
        if w and h:
            summary += " — برای ویرایش، حالت «عکس» را انتخاب کن"
        result = {"kind": "image", "mime": img_mime, "summary": summary, "text": "", "info": {"width": w, "height": h}}
    elif data.startswith(b"%PDF-") or ext == ".pdf":
        text = _extract_pdf(data)
        if text.strip():
            summary = "PDF · متن ساده استخراج شد"
            txt = _clip("### " + name + "\n" + text.strip())
        else:
            summary = "PDF · متنی برای استخراج پیدا نشد (شاید اسکن‌شده یا با فونت خاص باشد)"
            txt = ""
        result = {"kind": "pdf", "mime": "application/pdf", "summary": summary, "text": txt, "info": {}}
    elif ext in OFFICE_EXTS and data[:2] == b"PK":
        text = extract_office(name, data)
        kind = {".docx": "document", ".xlsx": "sheet", ".pptx": "slides"}[ext]
        label = {".docx": "سند Word", ".xlsx": "اکسل", ".pptx": "پاورپوینت"}[ext]
        if text.strip():
            summary = f"{label} · {fa_int(len(text))} کاراکتر متن خوانده شد"
            txt = _clip("### " + name + "\n" + text.strip())
        else:
            summary = f"{label} · متن قابل خواندنی پیدا نشد"
            txt = ""
        result = {"kind": kind, "mime": _MIME_BY_EXT.get(ext, "application/octet-stream"), "summary": summary,
                  "text": txt, "info": {}}
    elif data[:4] in (b"PK\x03\x04", b"PK\x05\x06") or ext in ZIP_EXTS:
        result = _extract_zip(name, data)
    elif _looks_textual(data, ext):
        text = _decode_text(data) or ""
        result = {"kind": "text", "mime": "text/plain", "summary": f"فایل متنی · {fa_int(len(text))} کاراکتر",
                  "text": _clip("### " + name + "\n" + text.strip()), "info": {"chars": len(text)}}
    else:
        result = {"kind": "other", "mime": _MIME_BY_EXT.get(ext, "application/octet-stream"),
                  "summary": "فایل عمومی · نوع آن برای خواندن متن پشتیبانی نمی‌شود", "text": "", "info": {}}
    result["name"] = name
    result["size"] = size
    result["ext"] = stored_ext(name)
    return result
