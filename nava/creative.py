"""Offline creative studio for Parsa (stdlib only, CPU friendly, no model files).

- Vector illustration generator + editor (SVG)
- Procedural music composer / synthesizer (WAV)  -> musicgen.py
- Animated vector scene generator (SVG + CSS/SMIL animations) -> videogen.py

Everything is deterministic from the prompt/seed, so edits can regenerate or refine the
same artwork.  These are local generative tools, NOT diffusion/neural photo or video
models: they work offline on any CPU, need no download and no API key.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import math
import random
import re
from xml.sax.saxutils import escape as _xml_escape

from . import filetools


class CreativeError(Exception):
    """User-facing (Persian) error raised while generating media."""


_FA_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def fa_digits(n) -> str:
    return str(n).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def num_fa(n) -> str:
    return fa_digits(n)


def _esc(s) -> str:
    s = str(s if s is not None else "")
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)
    return _xml_escape(s, {'"': "&quot;", "'": "&apos;"})


def _norm(text: str) -> str:
    s = str(text or "").translate(_FA_DIGITS)
    s = s.replace("ي", "ی").replace("ك", "ک").replace("ۀ", "ه").replace("ة", "ه").replace("أ", "ا").replace("إ", "ا").replace("آ", "آ")
    s = s.replace("\u200c", "").replace("\u200f", "").replace("\u200e", "").replace("\u202a", "").replace("\u202b", "").replace("\u202c", "")
    s = s.lower().replace("–", "-").replace("—", "-").replace("‌", "")
    return re.sub(r"\s+", " ", s).strip()


def _has(t: str, words) -> bool:
    for w in words:
        w = w.lower()
        if w.isascii():
            if re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", t):
                return True
        elif w in t:
            return True
    return False


def _seed_for(prompt: str, seed=None) -> int:
    if seed is not None:
        try:
            return int(seed) & 0x7FFFFFFF
        except Exception:
            pass
    h = hashlib.sha256(_norm(prompt).encode("utf-8")).hexdigest()
    return int(h[:8], 16) & 0x7FFFFFFF


def _clamp(v, lo=0.0, hi=1.0):
    return lo if v < lo else hi if v > hi else v


def _rgb(hex_color: str):
    h = (hex_color or "#000000").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except Exception:
        return 0, 0, 0


def _hex(r, g, b) -> str:
    return "#%02x%02x%02x" % (int(_clamp(r, 0, 255)), int(_clamp(g, 0, 255)), int(_clamp(b, 0, 255)))


def _mix(c1: str, c2: str, t: float) -> str:
    r1, g1, b1 = _rgb(c1)
    r2, g2, b2 = _rgb(c2)
    t = _clamp(t)
    return _hex(r1 + (r2 - r1) * t, g1 + (g2 - g1) * t, b1 + (b2 - b1) * t)


def _lighten(c: str, t: float) -> str:
    return _mix(c, "#ffffff", t)


def _darken(c: str, t: float) -> str:
    return _mix(c, "#000000", t)


# ===========================================================================
# Palettes / brief parsing
# ===========================================================================
_PALETTES = {
    "day": {"sky": ("#2f7fe0", "#8fd3ff"), "cloud": "#ffffff", "sun": "#fff6c9", "glow": "#ffef9c",
            "far": "#7db4d8", "mid": "#4f8fa8", "near": "#2c6e63", "ground": "#3d7a52",
            "water": ("#59b6e8", "#1f6fa8"), "accent": "#ffd166", "star": "#ffffff", "text": "#ffffff",
            "win": "#ffe08a", "bld": "#27405e", "bld2": "#1a2b45", "sand": ("#f2c57c", "#c98b4a"),
            "snow": "#f8fbff", "leaf": "#2f8f5b"},
    "sunset": {"sky": ("#3a1c71", "#ff7e5f"), "cloud": "#ffd0b0", "sun": "#ffe9a8", "glow": "#ff9a5a",
               "far": "#7a3b78", "mid": "#4b2562", "near": "#241338", "ground": "#3a1f4d",
               "water": ("#ff9a76", "#3b2a7a"), "accent": "#ffcf6b", "star": "#ffe9d6", "text": "#ffffff",
               "win": "#ffd27a", "bld": "#2c1a4d", "bld2": "#1c1033", "sand": ("#f0a36b", "#a14f4f"),
               "snow": "#ffe6dd", "leaf": "#3b2650"},
    "dawn": {"sky": ("#2b3a8f", "#f7b6c2"), "cloud": "#ffe3ea", "sun": "#fff3d6", "glow": "#ffc2a8",
             "far": "#8a7fc4", "mid": "#5a559e", "near": "#2e2f63", "ground": "#3c3f76",
             "water": ("#c9c2f0", "#4a4f9e"), "accent": "#ffd6a5", "star": "#ffffff", "text": "#ffffff",
             "win": "#ffe0a8", "bld": "#2a2f60", "bld2": "#1a1d42", "sand": ("#f3c9a5", "#b07a86"),
             "snow": "#fff5f7", "leaf": "#2f4a6b"},
    "night": {"sky": ("#060b26", "#1b2a6b"), "cloud": "#3a4a86", "sun": "#eef2ff", "glow": "#9db4ff",
              "far": "#1d2b63", "mid": "#131f4d", "near": "#0a1233", "ground": "#0d1738",
              "water": ("#2a4aa0", "#070d2c"), "accent": "#ffd166", "star": "#ffffff", "text": "#ffffff",
              "win": "#ffd97a", "bld": "#0f1a40", "bld2": "#080f2a", "sand": ("#3e3f7a", "#161a45"),
              "snow": "#dfe8ff", "leaf": "#123a4a"},
    "space": {"sky": ("#03010f", "#1b0b3a"), "cloud": "#6d4bd8", "sun": "#f5e9ff", "glow": "#b388ff",
              "far": "#2a145e", "mid": "#180b3d", "near": "#0a0520", "ground": "#090418",
              "water": ("#3b1e86", "#090418"), "accent": "#67e8f9", "star": "#ffffff", "text": "#ffffff",
              "win": "#c4b5fd", "bld": "#1b0f4a", "bld2": "#0d0728", "sand": ("#3c246e", "#120a30"),
              "snow": "#e9e2ff", "leaf": "#2c1c63"},
    "neon": {"sky": ("#05010f", "#2a0b4a"), "cloud": "#7a3cff", "sun": "#ff7ad9", "glow": "#ff4fd8",
             "far": "#3a1470", "mid": "#220a4a", "near": "#0d0326", "ground": "#120630",
             "water": ("#ff4fd8", "#0a0224"), "accent": "#22f5ff", "star": "#dffcff", "text": "#ffffff",
             "win": "#22f5ff", "bld": "#160a3c", "bld2": "#0a0420", "sand": ("#4a1680", "#16062e"),
             "snow": "#e6f7ff", "leaf": "#0f5d6b"},
    "desert": {"sky": ("#f7b267", "#fde8c8"), "cloud": "#fff1dc", "sun": "#fff3c4", "glow": "#ffb35c",
               "far": "#e2a05f", "mid": "#c97a45", "near": "#9c5233", "ground": "#d69a58",
               "water": ("#f7c987", "#b0653e"), "accent": "#ffd166", "star": "#fff7e0", "text": "#ffffff",
               "win": "#ffe0a0", "bld": "#8a4a2e", "bld2": "#5e3020", "sand": ("#f5cc8d", "#b8743f"),
               "snow": "#fff4e6", "leaf": "#5b7a3a"},
    "forest": {"sky": ("#134e4a", "#7dd3c0"), "cloud": "#e6fff8", "sun": "#fef9c3", "glow": "#fde68a",
               "far": "#1f6f68", "mid": "#155e57", "near": "#0b3d2e", "ground": "#14532d",
               "water": ("#5eead4", "#0f766e"), "accent": "#fde68a", "star": "#f0fdfa", "text": "#ffffff",
               "win": "#ffe08a", "bld": "#134e4a", "bld2": "#0b3532", "sand": ("#8a9a5b", "#4d5e33"),
               "snow": "#ecfeff", "leaf": "#166534"},
}

_PALETTE_KEYS = ("sky", "cloud", "sun", "glow", "far", "mid", "near", "ground", "water", "accent",
                 "star", "text", "win", "bld", "bld2", "sand", "snow", "leaf")

_SCENES = {
    "space": ["فضا", "کهکشان", "کیهان", "سیاره", "مریخ", "زحل", "مشتری", "فضانورد", "سفینه", "موشک",
              "منظومه", "کائنات", "nebula", "galaxy", "planet", "space", "ستاره دنباله دار"],
    "sea": ["دریا", "اقیانوس", "ساحل", "موج", "قایق", "کشتی", "لنج", "بندر", "ماهی", "صدف", "جزیره",
            "مرجان", "دریای", "sea", "ocean", "beach", "boat", "sailboat"],
    "mountain": ["کوه", "کوهستان", "قله", "دماوند", "البرز", "ییلاق", "دره", "mountain", "peak"],
    "forest": ["جنگل", "بیشه", "تایگا", "کاج", "بلوط", "forest", "jungle"],
    "desert": ["کویر", "صحرا", "بیابان", "شتر", "واحه", "لوت", "تپه شنی", "desert", "dune"],
    "city": ["شهر", "ساختمان", "برج", "آسمانخراش", "خیابان", "شهری", "پل", "کارخانه", "city", "skyline",
             "building"],
    "garden": ["باغ", "گل", "گلها", "گلستان", "بهار", "شکوفه", "لاله", "سبزه", "چمن", "گلدان", "گلزار",
               "garden", "flower"],
    "abstract": ["انتزاعی", "ابستره", "هندسی", "پترن", "الگو", "اشکال", "خطوط", "مینیمال", "abstract",
                 "pattern", "geometric"],
}
_SCENE_PRIORITY = ["abstract", "space", "sea", "mountain", "forest", "desert", "city", "garden"]

_COLORS = [
    (["فیروزه ای", "فیروزه", "ترکواز", "turquoise"], "#22d3ee"),
    (["نیلی", "آبی", "ابی", "blue"], "#3b82f6"),
    (["سبز", "green"], "#22c55e"),
    (["زرد", "yellow"], "#facc15"),
    (["طلایی", "طلایی", "طلا", "زر", "gold"], "#f59e0b"),
    (["نارنجی", "orange"], "#fb923c"),
    (["قرمز", "سرخ", "red"], "#ef4444"),
    (["صورتی", "صورتی", "pink"], "#f472b6"),
    (["بنفش", "یاسی", "purple", "violet"], "#8b5cf6"),
    (["قهوه ای", "قهوه", "قهوهای", "brown"], "#92400e"),
    (["مشکی", "سیاه", "black"], "#0b1020"),
    (["سفید", "white"], "#f8fafc"),
    (["نقره ای", "نقره", "نقره ای", "silver"], "#cbd5e1"),
    (["کرم", "cream"], "#fde68a"),
]
_COLOR_NAMES = {v: k[0] for k, v in _COLORS}

_EXTRA_WORDS = {
    "birds": ["پرنده", "پرندگان", "پرنده ها", "کبوتر", "کلاغ", "عقاب", "مرغ دریایی", "مرغان", "bird"],
    "boat": ["قایق", "کشتی", "لنج", "قایق بادبانی", "sail", "yacht"],
    "balloon": ["بالن", "بادکنک", "balloon"],
    "cottage": ["کلبه", "خانه", "خانه چوبی", "ویلا", "خانه ای", "cottage", "cabin", "house"],
    "moon": ["ماه", "ماه کامل", "مهتاب", "moon"],
    "sun": ["خورشید", "آفتاب", "خورشید", "sun"],
    "stars": ["ستاره", "ستاره ها", "ستارگان", "ستاره باران", "stars"],
    "flowers": ["گل", "گلها", "شکوفه", "گلستان", "لاله", "flowers"],
    "fish": ["ماهی", "نهنگ", "دلفین", "fish", "whale", "dolphin"],
    "waterfall": ["آبشار", "waterfall"],
    "camel": ["شتر", "کاروان", "camel"],
}
_EXTRA_LABELS = {"birds": "پرنده", "boat": "قایق", "balloon": "بالن", "cottage": "کلبه", "moon": "ماه",
                 "sun": "خورشید", "stars": "ستاره", "flowers": "گل", "fish": "ماهی", "waterfall": "آبشار",
                 "camel": "شتر"}
_STYLE_WORDS = {
    "neon": ["نئون", "سایبرپانک", "سایبر", "لیزری", "neon", "cyberpunk"],
    "minimal": ["مینیمال", "ساده", "خلوت", "کم جزئیات", "مینیمالیستی", "minimal"],
    "geometric": ["هندسی", "کوبیسم", "مولتی پلی", "geometric", "cubism"],
    "cartoon": ["کارتونی", "بچگانه", "کودکانه", "فانتزی", "انیمه", "مانگا", "کیوت", "cartoon", "anime"],
    "painterly": ["آبرنگ", "نقاشی", "رنگ روغن", "امپرسیونیست", "هنری", "رویایی", "خال انگیز", "watercolor",
                  "painting"],
}
_STYLE_LABELS = {"": "برداری", "neon": "نئونی", "minimal": "مینیمال", "geometric": "هندسی",
                 "cartoon": "کارتونی", "painterly": "آبرنگی"}
_TIME_WORDS = [
    ("night", ["نیمه شب", "شب", "شبانه", "مهتابی", "مهتاب", "شبستان", "شب های", "شبها", "night"]),
    ("sunset", ["غروب", "آفتاب غروب", "طلوع سرخ", "ساعت طلایی", "sunset"]),
    ("dawn", ["طلوع", "صبح", "سپیده", "بامداد", "فجر", "dawn", "sunrise"]),
    ("day", ["روز", "ظهر", "آفتابی", "روشن", "day", "noon", "daylight"]),
]
_TIME_LABELS = {"night": "شبانه", "sunset": "غروب", "dawn": "طلوع", "day": "روشن روز"}
_SCENE_LABELS = {"space": "فضا", "sea": "دریا", "mountain": "کوهستان", "forest": "جنگل", "desert": "کویر",
                 "city": "شهر", "garden": "باغ", "abstract": "انتزاعی"}
_WEATHER_WORDS = {
    "rain": ["بارانی", "باران", "بارندگی", "رگبار", "نم نم", "طوفان", "rain"],
    "snow": ["برفی", "برف", "زمستان", "یخبندان", "snow"],
    "fog": ["مه الود", "مه آلود", "مهالود", "مهآلود", "مه گرفته", "مه غلیظ", "غبار", "بخار", "fog", "mist"],
    "clouds": ["ابری", "ابر", "ابرها", "ابرهای", "clouds"],
}
_WEATHER_LABELS = {"rain": "بارانی", "snow": "برفی", "fog": "مه‌آلود", "clouds": "ابری"}


def _detect(rmap, t, ordered=None):
    hits = []
    for key, words in rmap.items():
        if _has(t, words):
            hits.append(key)
    if ordered:
        for key in ordered:
            if key in hits:
                return key, hits
    return (hits[0] if hits else None), hits


def _parse_colors(t: str) -> list[str]:
    found = []
    for words, hx in _COLORS:
        for w in words:
            if _has(t, [w]):
                if hx not in found:
                    found.append(hx)
                break
    return found


def _parse_size(options: dict | None):
    size = (options or {}).get("size")
    if isinstance(size, (list, tuple)) and len(size) == 2:
        try:
            return max(256, min(1600, int(size[0]))), max(256, min(1600, int(size[1])))
        except Exception:
            pass
    return {"landscape": (1280, 720), "wide": (1280, 720), "portrait": (720, 1280), "story": (720, 1280)}.get(
        str(size or "square"), (1024, 1024))


def _normalize_palette(p: dict) -> dict:
    out = {}
    for k in _PALETTE_KEYS:
        v = p[k]
        out[k] = list(v) if isinstance(v, (list, tuple)) else v
    return out


def _apply_colors(pal: dict, colors: list[str]) -> None:
    """Tint the palette toward the requested colour(s)."""
    if not colors:
        return
    main = colors[0]
    second = colors[1] if len(colors) > 1 else _lighten(main, 0.35)
    pal["sky"] = [_mix(pal["sky"][0], main, 0.30), _mix(pal["sky"][1], second, 0.42)]
    pal["water"] = [_mix(pal["water"][0], main, 0.40), _mix(pal["water"][1], _darken(main, 0.35), 0.45)]
    pal["far"] = _mix(pal["far"], main, 0.25)
    pal["mid"] = _mix(pal["mid"], main, 0.22)
    pal["near"] = _mix(pal["near"], _darken(main, 0.25), 0.28)
    pal["ground"] = _mix(pal["ground"], main, 0.25)
    pal["accent"] = main if _is_dark(main) is False else second
    pal["glow"] = _mix(pal["glow"], second, 0.55)
    if pal.get("leaf"):
        pal["leaf"] = _mix(pal["leaf"], main, 0.35)


def _is_dark(c: str) -> bool:
    r, g, b = _rgb(c)
    return (0.299 * r + 0.587 * g + 0.114 * b) < 90


def parse_brief(prompt: str, options: dict | None = None) -> dict:
    """Turn a Persian/English free-form prompt into a deterministic scene brief."""
    options = options or {}
    t = _norm(prompt)
    seed = _seed_for(prompt, options.get("seed"))
    rng = random.Random(seed ^ 0x5EED)
    scene_scores = {}
    for key, words in _SCENES.items():
        n = sum(1 for w in words if _has(t, [w]))
        if n:
            scene_scores[key] = n
    if _has(t, ["آبشار", "waterfall"]):
        # waterfall is extra scenery: it belongs to mountains by default, and reinforces a forest prompt
        if scene_scores.get("forest"):
            scene_scores["forest"] += 1
        elif "mountain" not in scene_scores:
            scene_scores["mountain"] = 1
    if scene_scores:
        best = max(scene_scores.values())
        scene = next(k for k in _SCENE_PRIORITY if scene_scores.get(k) == best)
    else:
        scene = rng.choice(["mountain", "sea", "space", "garden", "forest", "mountain", "sea"])
    style = _detect({k: v for k, v in _STYLE_WORDS.items()}, t, ["neon", "painterly", "geometric", "cartoon", "minimal"])[0] or ""
    time_key = _detect(dict(_TIME_WORDS), t, ["night", "sunset", "dawn", "day"])[0]
    weather = []
    for k, words in _WEATHER_WORDS.items():
        if _has(t, words):
            weather.append(k)
    extras = set()
    t_no_fish = t.replace("ماهی", " ").replace("ماهواره", " ").replace("ماهیت", " ").replace("ماهانه", " ")
    for k, words in _EXTRA_WORDS.items():
        if k == "moon" and not _has(t_no_fish, words):
            continue
        if _has(t, words):
            extras.add(k)
    if scene == "space":
        extras.add("stars")
    if scene == "garden":
        extras.discard("flowers")
    if "rain" in weather or "snow" in weather:
        weather = [w for w in weather if w != "clouds"]
    colors = _parse_colors(t)
    if scene == "space":
        time_key = "night"
        style = style or "neon" if _has(t, ["نئون", "درخشان", "رنگی"]) else style
    if style == "neon":
        base = "neon"
    elif scene == "space":
        base = "space"
    elif scene == "desert":
        base = "desert" if time_key in (None, "day") else "sunset"
    elif scene == "forest" and time_key in (None, "day", "dawn"):
        base = "forest"
    elif time_key:
        base = time_key
    else:
        default_time = {"city": "night", "sea": "sunset", "desert": "sunset", "space": "night"}.get(scene) \
            or rng.choice(["day", "sunset", "dawn"])
        time_key = {"city": "night", "sea": "sunset", "desert": "sunset", "space": "night"}.get(scene, default_time)
        base = "space" if scene == "space" else default_time
    pal = _normalize_palette(_PALETTES[base])
    if scene == "desert":
        pal["near"] = _mix(pal["near"], pal["sand"][1], 0.55)
        pal["ground"] = pal["sand"][1]
    if scene == "forest" and base == "forest":
        pal["far"] = "#2f8f7a"
    if scene == "city":
        pal["near"] = _darken(pal["bld2"], 0.15)
    if scene == "space":
        pal["near"] = "#0a0520"
    _apply_colors(pal, colors)
    density = "normal"
    if _has(t, ["شلوغ", "پرجزئیات", "خیلی", "بسیار", "انبوه"]):
        density = "high"
    if style == "minimal" or _has(t, ["خلوت", "کم جزئیات", "ساده"]):
        density = "low"
    w, h = _parse_size(options)
    if str(options.get("orientation") or "") == "landscape" and w == h:
        w, h = (1024, 700) if scene != "city" else (1024, 720)
    spec = {
        "prompt": " ".join(str(prompt or "").split())[:400],
        "seed": seed,
        "scene": scene,
        "style": style,
        "time": time_key,
        "weather": weather,
        "extras": sorted(extras),
        "colors": colors,
        "palette": pal,
        "density": density,
        "size": [w, h],
        "post": _blank_post(),
    }
    return spec


def _blank_post() -> dict:
    return {"filters": [], "flip_h": False, "flip_v": False, "round": False, "circle": False,
            "border": False, "captions": [], "weather": []}


_FILTER_LABELS = {
    "bw": "سیاه‌وسفید", "sepia": "سپیا و قدیمی", "vivid": "پررنگ‌تر", "muted": "کم‌رنگ‌تر",
    "bright": "روشن‌تر", "dark": "تاریک‌تر", "contrast": "کنتراست بیشتر", "blur": "محو و رؤیایی",
    "cool": "تون سرد", "warm": "تون گرم", "invert": "نگاتیو", "grain": "نویز فیلمی",
    "vignette": "وینیت", "neon": "درخشش نئونی",
}
_FILTER_WORDS = [
    ("bw", ["سیاه و سفید", "سیاه سفید", "سیاهوسفید", "تک رنگ", "تکرنگ", "مونوکروم", "bw", "black and white", "grayscale"]),
    ("sepia", ["سپیا", "قدیمی", "آنتیک", "عکس قدیمی", "sepia", "vintage"]),
    ("bright", ["روشن تر", "روشنتر", "روشن کن", "روشنش کن", "پرنور", "نور بیشتر", "bright"]),
    ("dark", ["تاریک تر", "تاریکتر", "تاریک کن", "تیره تر", "تیرهتر", "کم نور", "dark"]),
    ("contrast", ["کنتراست", "واضح تر", "واضحتر", "شارپ", "تیز تر", "تیزتر", "contrast", "sharp"]),
    ("blur", ["محو", "تار", "بلور", "سافت", "blur", "soft"]),
    ("vivid", ["رنگی تر", "رنگیتر", "پررنگ", "پر رنگ", "اشباع", "رنگ بیشتر", "رنگارنگ", "vivid", "saturated"]),
    ("muted", ["کم رنگ", "کمرنگ", "بیرنگ", "بی رنگ", "کم اشباع", "muted"]),
    ("cool", ["سرد", "آبی تر", "آبیتر", "ابی تر", "cool"]),
    ("warm", ["گرم", "نارنجی تر", "نارنجیتر", "warm"]),
    ("invert", ["نگاتیو", "معکوس", "invert", "negative"]),
    ("grain", ["نویز", "دانه", "فیلمی", "grain", "noise"]),
    ("vignette", ["وینیت", "حاشیه تیره", "گوشه های تیره", "گوشههای تیره", "vignette"]),
    ("neon", ["نئون", "نئونی", "درخشان", "نور نئون", "neon"]),
]
_REMOVE_WORDS = ["حذف", "بردار", "پاک کن", "پاکش کن", "نمیخوام", "نمی خواهم", "نباشه", "نباشد", "بدون", "remove", "delete"]
_COLOR_CLEAR = ["رنگ اصلی", "رنگ عوض", "رنگش عوض", "رنگ را عوض", "رنگش را عوض", "رنگ ها را عوض"]
_REGENERATE_WORDS = ["از نو", "دوباره بساز", "دوباره بکش", "کاملا جدید", "کامل جدید", "تصادفی", "جدید بساز",
                     "regenerate", "new seed"]


def _extract_captions(t: str) -> tuple[list[str], bool]:
    caps: list[str] = []
    clear = False
    raw = str(t or "")
    for m in re.finditer(r"[«\"“]([^«»\"“”]{1,140})[»\"”]", raw):
        c = " ".join(m.group(1).split()).strip(" .,،؛:!?")
        if c and not _parse_colors(c) and len(c) <= 120:
            if c not in caps:
                caps.append(c)
    # Text after writing keywords (without quotes): «بنویس شب بخیر»
    m = re.search(r"(?:بنویس|بنویسش|بزن|متن|کپشن|تیتر|عنوان)\s*[:：]?\s*(.+)$", raw)
    if m and not _extract_captions_quoted_only(raw):
        tail = m.group(1).strip(" .,،؛:!?\"«»“”'")
        tail = re.split(r"\s+و\s+(?:بعد|رنگ|شب|روز|پرنده|باران|برف|قاب|گرد|سیاه|سپیا)", tail)[0].strip()
        if tail and len(tail) <= 80 and not caps and not _has(tail, ["حذف", "پاک"]):
            caps.append(tail)
    if _has(t, ["متن را پاک", "متن را حذف", "نوشته را پاک", "نوشته را حذف", "کپشن را پاک", "کپشن را حذف",
                "تیتر را پاک", "تیتر را حذف", "بدون متن"]):
        clear = True
        caps = []
    return caps, clear


def _extract_captions_quoted_only(t: str) -> bool:
    return bool(re.search(r"[«\"“][^«»\"“”]{1,140}[»\"”]", t))


def parse_edit_instruction(text: str) -> dict:
    """Interpret a Persian/English image-edit instruction as structured changes."""
    raw = str(text or "").strip()
    t = _norm(raw)
    d = {
        "scene": None, "time": None, "style": None, "colors": None, "clear_colors": False,
        "add_extras": set(), "rm_extras": set(), "add_weather": set(), "rm_weather": set(),
        "add_filters": [], "rm_filters": [], "flip_h": False, "flip_v": False, "rot180": False,
        "round": False, "circle": False, "border": False, "square": False,
        "captions": [], "captions_clear": False, "regenerate": False, "raw": raw,
    }
    removing_all = _has(t, ["همه را حذف", "همه رو حذف", "همه چیز را حذف", "همه چی رو حذف", "خالی کن", "ساده کن"])
    if removing_all:
        for k in _EXTRA_WORDS:
            if _has(t, _EXTRA_WORDS[k]):
                d["rm_extras"].add(k)
        for k, words in _WEATHER_WORDS.items():
            if _has(t, words):
                d["rm_weather"].add(k)
    for k, words in _EXTRA_WORDS.items():
        if not _has(t, words):
            continue
        if k == "moon" and _has(t, ["مهتاب"]) is False and _has(t, ["شب"]):
            pass
        if not removing_all:
            if _has(t, _REMOVE_WORDS):
                d["rm_extras"].add(k)
            else:
                d["add_extras"].add(k)
    for k, words in _WEATHER_WORDS.items():
        if not _has(t, words):
            continue
        if removing_all:
            continue
        if _has(t, _REMOVE_WORDS) or _has(t, ["آفتابی کن", "صاف کن", "بند بیار", "قطع کن"]):
            d["rm_weather"].add(k)
        else:
            d["add_weather"].add(k)
    for key, words in _TIME_WORDS:
        if _has(t, words):
            d["time"] = key
            break
    if _has(t, ["روشن روز", "روز کن", "روز بشه", "صبح بشه"]):
        d["time"] = "day"
    for key, words in _STYLE_WORDS.items():
        if _has(t, words):
            # «مینیمال» alone is a style request, «هندسی» too.
            d["style"] = key
            break
    for key, words in _SCENES.items():
        if _has(t, words) and _has(t, ["تبدیل", "کن به", "بشه", "صحنه", "پس زمینه", "پسزمینه", "جایگزین"]):
            d["scene"] = key
            break
    if _has(t, _COLOR_CLEAR) and _has(t, _REMOVE_WORDS + ["عوض"]):
        d["clear_colors"] = True
    else:
        t_col = t
        if _has(t, ["سیاه و سفید", "سیاه سفید", "سیاهوسفید", "تک رنگ", "تکرنگ", "bw", "black and white", "grayscale"]):
            # "black and white" is a filter request, not a request for black + white palette colours
            for ph in ("سیاه و سفید", "سیاه سفید", "سیاهوسفید", "تک رنگ", "تکرنگ"):
                t_col = t_col.replace(ph, " ")
        cols = _parse_colors(t_col)
        if cols:
            d["colors"] = cols
    removing = _has(t, _REMOVE_WORDS)
    for fkey, words in _FILTER_WORDS:
        if _has(t, words):
            if removing:
                d["rm_filters"].append(fkey)
            else:
                d["add_filters"].append(fkey)
    if _has(t, ["رنگی کن", "رنگی بشه", "رنگی اش کن", "تمام رنگی", "رنگی"]):
        if "bw" not in d["add_filters"] and "sepia" not in d["add_filters"]:
            d["rm_filters"].extend(["bw", "sepia", "muted"])
            if "vivid" not in d["add_filters"]:
                d["add_filters"].append("vivid")
    if _has(t, ["سیاه و سفید", "سیاه سفید", "تک رنگ"]):
        d["rm_filters"] = [f for f in d["rm_filters"] if f != "bw"]
    if _has(t, ["آینه", "قرینه", "برعکس افقی", "برعکس کن", "فلپ", "flip", "mirror"]):
        d["flip_h"] = True
    if _has(t, ["وارونه", "سروته", "سر و ته", "برعکس عمودی"]):
        d["flip_v"] = True
    if _has(t, ["چرخش ۱۸۰", "چرخش 180", "برگردون", "180 درجه", "یک دور بچرخان"]):
        d["rot180"] = not d["flip_h"] and not d["flip_v"]
        if d["rot180"]:
            d["flip_h"] = True
            d["flip_v"] = True
    if _has(t, ["دایره ای", "دایرهای", "بیضی", "گرد کامل", "گرد کن", "circle", "oval"]):
        d["circle"] = True
    border_ment = _has(t, ["قاب", "کادر", "حاشیه", "border", "frame"])
    d["border_set"] = bool(border_ment)
    d["border"] = bool(border_ment and not removing)
    if _has(t, ["گرد گوشه", "گوشه های گرد", "گوشههای گرد", "گوشه گرد", "کادر گرد", "گوشه هاش گرد", "گوشههاش گرد",
                "گوشه هاشو گرد", "گوشههاشو گرد", "گوشه ها را گرد", "گوشهها را گرد"]):
        d["round"] = True
        d["circle"] = False
    if _has(t, ["مربعی", "مربع کن", "کادر مربع", "square"]):
        d["square"] = True
    caps, clear_caps = _extract_captions(raw)
    d["captions"] = caps
    d["captions_clear"] = clear_caps
    if _has(t, _REGENERATE_WORDS) or _has(t, ["دوباره", "از اول"]):
        d["regenerate"] = True
    return d


def spec_changes(delta: dict) -> list[str]:
    """Persian list describing the non-caption changes in an edit instruction."""
    labels: list[str] = []
    if delta.get("scene") and delta["scene"] in _SCENE_LABELS:
        labels.append(f"صحنهٔ {_SCENE_LABELS[delta['scene']]}")
    if delta.get("time") in _TIME_LABELS:
        labels.append(_TIME_LABELS[delta["time"]])
    for k in sorted(delta.get("rm_weather") or []):
        labels.append(f"بدون {_WEATHER_LABELS.get(k, k)}")
    for k in sorted(delta.get("add_weather") or []):
        labels.append(_WEATHER_LABELS.get(k, k))
    for k in sorted(delta.get("rm_extras") or []):
        labels.append(f"حذف {_EXTRA_LABELS.get(k, k)}")
    for k in sorted(delta.get("add_extras") or []):
        labels.append(f"افزودن {_EXTRA_LABELS.get(k, k)}")
    if delta.get("style"):
        labels.append(f"سبک {_STYLE_LABELS.get(delta['style'], delta['style'])}")
    if delta.get("clear_colors"):
        labels.append("رنگ پیش‌فرض")
    for c in delta.get("colors") or []:
        labels.append("رنگ " + _COLOR_NAMES.get(c, c))
    for f in delta.get("add_filters") or []:
        if f in _FILTER_LABELS:
            labels.append(_FILTER_LABELS[f])
    for f in delta.get("rm_filters") or []:
        if f in ("bw", "sepia", "muted") and f not in (delta.get("add_filters") or []):
            labels.append(f"حذف {_FILTER_LABELS[f]}")
    if delta.get("flip_h") and not delta.get("rot180"):
        labels.append("قرینهٔ افقی")
    if delta.get("flip_v") and not delta.get("rot180"):
        labels.append("وارونه")
    if delta.get("rot180"):
        labels.append("چرخش ۱۸۰ درجه")
    if delta.get("circle"):
        labels.append("برش دایره‌ای")
    elif delta.get("round"):
        labels.append("گوشه‌های گرد")
    if delta.get("border_set"):
        labels.append("قاب" if delta.get("border") else "بدون قاب")
    if delta.get("regenerate"):
        labels.append("طرح تازه")
    return labels


# ===========================================================================
# SVG drawing helpers (all coordinates are relative to the canvas W x H)
# ===========================================================================
def _stars_svg(rng, W, H, n, color, ymax=None, big=6.0, opacity=0.95):
    ymax = ymax or H
    out = [f'<g fill="{color}">']
    for _ in range(n):
        x = rng.uniform(0, W)
        y = rng.uniform(0, ymax)
        r = rng.choice([0.55, 0.75, 0.95, 1.2, 1.6, 2.1]) * (big / 6.0)
        op = rng.uniform(0.3, opacity)
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.2f}" opacity="{op:.2f}"/>')
    for _ in range(max(1, n // 16)):
        x = rng.uniform(W * 0.05, W * 0.95)
        y = rng.uniform(H * 0.03, ymax * 0.82)
        s = rng.uniform(5, 10) * (big / 6.0)
        out.append(
            f'<path d="M {x:.1f} {y - s:.1f} Q {x:.1f} {y:.1f} {x + s:.1f} {y:.1f} Q {x:.1f} {y:.1f} '
            f'{x:.1f} {y + s:.1f} Q {x:.1f} {y:.1f} {x - s:.1f} {y:.1f} Q {x:.1f} {y:.1f} {x:.1f} {y - s:.1f} Z" '
            f'opacity="{rng.uniform(0.65, 0.95):.2f}"/>')
    out.append('</g>')
    return "".join(out)


def _cloud_svg(x, y, s, fill, op=0.9):
    return (f'<g fill="{fill}" opacity="{op:.2f}">'
            f'<ellipse cx="{x:.1f}" cy="{y:.1f}" rx="{s * 1.6:.1f}" ry="{s * 0.52:.1f}"/>'
            f'<circle cx="{x - s * 0.6:.1f}" cy="{y - s * 0.3:.1f}" r="{s * 0.62:.1f}"/>'
            f'<circle cx="{x + s * 0.15:.1f}" cy="{y - s * 0.5:.1f}" r="{s * 0.78:.1f}"/>'
            f'<circle cx="{x + s * 0.85:.1f}" cy="{y - s * 0.22:.1f}" r="{s * 0.5:.1f}"/></g>')


def _clouds_svg(rng, W, H, P, count, ymin=0.06, ymax=0.38, fill=None, op=0.85):
    out = []
    for _ in range(count):
        x = rng.uniform(-W * 0.05, W * 1.05)
        y = H * rng.uniform(ymin, ymax)
        s = W * rng.uniform(0.045, 0.10)
        out.append(_cloud_svg(x, y, s, fill or P["cloud"], rng.uniform(op * 0.55, op)))
    return "".join(out)


def _birds_svg(rng, W, H, color, count=5, ymin=0.14, ymax=0.42, margin=0.05, size=None):
    out = [f'<g fill="none" stroke="{color}" stroke-linecap="round" stroke-linejoin="round">']
    base = size or max(10.0, W * 0.016)
    for _ in range(count):
        x = rng.uniform(W * margin, W * (1 - margin * 1.6))
        y = rng.uniform(H * ymin, H * ymax)
        s = base * rng.uniform(0.65, 1.25)
        sw = max(1.4, s * 0.17)
        out.append(f'<path d="M {x - s:.1f} {y:.1f} Q {x - s * 0.45:.1f} {y - s * 0.62:.1f} {x:.1f} {y - s * 0.08:.1f} '
                   f'Q {x + s * 0.45:.1f} {y - s * 0.62:.1f} {x + s:.1f} {y:.1f}" stroke-width="{sw:.2f}" '
                   f'opacity="{rng.uniform(0.55, 0.9):.2f}"/>')
    out.append('</g>')
    return "".join(out)


def _smooth_path(points, close_to_y=None, W=0, margin=40):
    """Smooth quadratic curve through midpoints of the given (x, y) points."""
    if len(points) < 2:
        return ""
    d = f"M {points[0][0]:.1f} {points[0][1]:.1f}"
    for i in range(1, len(points) - 1):
        mx = (points[i][0] + points[i + 1][0]) / 2
        my = (points[i][1] + points[i + 1][1]) / 2
        d += f" Q {points[i][0]:.1f} {points[i][1]:.1f} {mx:.1f} {my:.1f}"
    d += f" L {points[-1][0]:.1f} {points[-1][1]:.1f}"
    if close_to_y is not None:
        d += f" L {points[-1][0]:.1f} {close_to_y:.1f} L {points[0][0]:.1f} {close_to_y:.1f} Z"
    return d


def _hills_svg(rng, W, H, y_base, amp, n, fill, close_y=None, opacity=1.0, bottom=None):
    bottom = H if bottom is None else bottom
    pts = []
    for i in range(n + 1):
        x = -40 + (W + 80) * i / n
        y = y_base - amp * (0.25 + 0.75 * abs(math.sin(i * 1.37 + rng.uniform(0, 2.2))))
        pts.append((x, y))
    d = _smooth_path(pts, close_to_y=bottom)
    return f'<path d="{d}" fill="{fill}" opacity="{opacity:.2f}"/>'


def _mountains_svg(rng, W, H, base_y, amp, peaks, fill, snow=None, bottom=None, margin=60):
    bottom = H if bottom is None else bottom
    step = (W + 2 * margin) / (peaks * 2)
    pts = [(-margin - step, base_y)]
    peak_points = []
    for i in range(peaks * 2 + 1):
        x = -margin + step * i
        if i % 2 == 1:
            y = base_y - amp * rng.uniform(0.55, 1.0)
            peak_points.append((x, y, step))
        else:
            y = base_y - amp * rng.uniform(0.05, 0.28)
        pts.append((x, y))
    d = "M " + " L ".join(f"{x:.1f} {y:.1f}" for x, y in pts) + f" L {pts[-1][0]:.1f} {bottom:.1f} L {pts[0][0]:.1f} {bottom:.1f} Z"
    out = [f'<path d="{d}" fill="{fill}"/>']
    if snow:
        for (px, py, st) in peak_points:
            if rng.random() < 0.8:
                cap_h = amp * rng.uniform(0.12, 0.2)
                half = st * rng.uniform(0.28, 0.4)
                sd = (f"M {px:.1f} {py:.1f} L {px + half:.1f} {py + cap_h:.1f} "
                      f"L {px + half * 0.35:.1f} {py + cap_h * 0.66:.1f} L {px:.1f} {py + cap_h * 1.08:.1f} "
                      f"L {px - half * 0.4:.1f} {py + cap_h * 0.6:.1f} L {px - half:.1f} {py + cap_h:.1f} Z")
                out.append(f'<path d="{sd}" fill="{snow}" opacity="{rng.uniform(0.72, 0.95):.2f}"/>')
    return "".join(out)


def _pine_svg(x, base, h, color, snow=None, rng=None):
    w = h * 0.42
    parts = [f'<rect x="{x - h * 0.035:.1f}" y="{base - h * 0.22:.1f}" width="{h * 0.07:.1f}" height="{h * 0.24:.1f}" fill="{_darken(color, 0.35)}"/>']
    for i, (top, bw) in enumerate([(0.0, 0.5), (0.24, 0.62), (0.5, 0.74)]):
        ty = base - h + h * top
        by = base - h * (0.66 - top * 0.9)
        bw2 = w * bw
        parts.append(f'<path d="M {x:.1f} {ty:.1f} L {x + bw2:.1f} {by:.1f} L {x - bw2:.1f} {by:.1f} Z" fill="{color}"/>')
        if snow and i == 0:
            parts.append(f'<path d="M {x:.1f} {ty:.1f} L {x + bw2 * 0.42:.1f} {ty + (by - ty) * 0.5:.1f} '
                         f'L {x:.1f} {ty + (by - ty) * 0.36:.1f} L {x - bw2 * 0.42:.1f} {ty + (by - ty) * 0.5:.1f} Z" '
                         f'fill="{snow}" opacity="0.85"/>')
    return "".join(parts)


def _round_tree_svg(x, base, h, trunk, leaf, accent, rng):
    parts = [f'<path d="M {x - h * 0.045:.1f} {base:.1f} L {x - h * 0.025:.1f} {base - h * 0.55:.1f} '
             f'L {x + h * 0.035:.1f} {base - h * 0.55:.1f} L {x + h * 0.055:.1f} {base:.1f} Z" fill="{trunk}"/>']
    for _ in range(5):
        cx = x + rng.uniform(-h * 0.3, h * 0.3)
        cy = base - h * rng.uniform(0.62, 0.9)
        r = h * rng.uniform(0.2, 0.3)
        parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="{leaf}"/>')
    for _ in range(3):
        parts.append(f'<circle cx="{x + rng.uniform(-h * 0.26, h * 0.26):.1f}" cy="{base - h * rng.uniform(0.72, 0.96):.1f}" '
                     f'r="{h * rng.uniform(0.05, 0.09):.1f}" fill="{accent}" opacity="0.55"/>')
    return "".join(parts)


def _palm_svg(x, base, h, color, rng, lean=1):
    topx = x + lean * h * 0.22
    topy = base - h
    parts = [f'<path d="M {x - h * 0.045:.1f} {base:.1f} Q {x - h * 0.02:.1f} {base - h * 0.55:.1f} {topx:.1f} {topy:.1f} '
             f'Q {x + h * 0.03:.1f} {base - h * 0.55:.1f} {x + h * 0.05:.1f} {base:.1f} Z" fill="{_darken(color, 0.25)}"/>']
    for ang in (-160, -130, -95, -60, -25, 5):
        a = math.radians(ang)
        ex = topx + math.cos(a) * h * 0.62
        ey = topy + math.sin(a) * h * 0.42 + h * 0.12
        cx = topx + math.cos(a) * h * 0.30
        cy = topy + math.sin(a) * h * 0.34 - h * 0.1
        parts.append(f'<path d="M {topx:.1f} {topy:.1f} Q {cx:.1f} {cy:.1f} {ex:.1f} {ey:.1f} '
                     f'Q {cx:.1f} {cy + h * 0.08:.1f} {topx:.1f} {topy + h * 0.03:.1f} Z" fill="{color}"/>')
    parts.append(f'<circle cx="{topx - h * 0.03:.1f}" cy="{topy + h * 0.04:.1f}" r="{h * 0.035:.1f}" fill="{_darken(color, 0.45)}"/>')
    parts.append(f'<circle cx="{topx + h * 0.04:.1f}" cy="{topy + h * 0.06:.1f}" r="{h * 0.032:.1f}" fill="{_darken(color, 0.45)}"/>')
    return "".join(parts)


def _flower_svg(rng, x, base, h, petal, center, stem):
    out = [f'<path d="M {x:.1f} {base:.1f} Q {x + rng.uniform(-h * 0.2, h * 0.2):.1f} {base - h * 0.5:.1f} {x:.1f} {base - h:.1f}" '
           f'stroke="{stem}" stroke-width="{max(1.5, h * 0.055):.1f}" fill="none" stroke-linecap="round"/>']
    cy = base - h
    pr = h * 0.22
    for k in range(5):
        a = math.radians(k * 72 + rng.uniform(0, 30))
        out.append(f'<ellipse cx="{x + math.cos(a) * pr * 0.85:.1f}" cy="{cy + math.sin(a) * pr * 0.85:.1f}" '
                   f'rx="{pr * 0.62:.1f}" ry="{pr * 0.42:.1f}" fill="{petal}" transform="rotate({k * 72 + 18} {x + math.cos(a) * pr * 0.85:.1f} {cy + math.sin(a) * pr * 0.85:.1f})"/>')
    out.append(f'<circle cx="{x:.1f}" cy="{cy:.1f}" r="{pr * 0.5:.1f}" fill="{center}"/>')
    return "".join(out)


def _boat_svg(x, y, s, hull, sail, accent, refl=None):
    out = []
    if refl:
        out.append(f'<ellipse cx="{x:.1f}" cy="{y + s * 0.95:.1f}" rx="{s * 1.9:.1f}" ry="{s * 0.22:.1f}" fill="{refl}" opacity="0.25"/>')
    out.append(f'<path d="M {x - s * 2.3:.1f} {y:.1f} L {x + s * 2.3:.1f} {y:.1f} L {x + s * 1.55:.1f} {y + s * 0.62:.1f} '
               f'L {x - s * 1.55:.1f} {y + s * 0.62:.1f} Z" fill="{hull}"/>')
    out.append(f'<rect x="{x - s * 0.05:.1f}" y="{y - s * 2.0:.1f}" width="{max(2.0, s * 0.09):.1f}" height="{s * 2.0:.1f}" fill="{hull}"/>')
    out.append(f'<path d="M {x + s * 0.14:.1f} {y - s * 1.92:.1f} L {x + s * 1.6:.1f} {y - s * 0.22:.1f} L {x + s * 0.14:.1f} {y - s * 0.22:.1f} Z" fill="{sail}"/>')
    out.append(f'<path d="M {x - s * 0.16:.1f} {y - s * 1.7:.1f} L {x - s * 1.3:.1f} {y - s * 0.26:.1f} L {x - s * 0.16:.1f} {y - s * 0.26:.1f} Z" fill="{accent}" opacity="0.9"/>')
    return "".join(out)


def _balloon_svg(x, y, s, c1, c2, accent):
    return (f'<g><path d="M {x:.1f} {y - s * 1.2:.1f} C {x + s * 1.05:.1f} {y - s * 1.2:.1f} {x + s * 1.05:.1f} {y + s * 0.2:.1f} '
            f'{x:.1f} {y + s * 0.55:.1f} C {x - s * 1.05:.1f} {y + s * 0.2:.1f} {x - s * 1.05:.1f} {y - s * 1.2:.1f} {x:.1f} {y - s * 1.2:.1f} Z" fill="{c1}"/>'
            f'<path d="M {x:.1f} {y - s * 1.2:.1f} C {x + s * 0.5:.1f} {y - s * 1.1:.1f} {x + s * 0.5:.1f} {y + s * 0.3:.1f} {x:.1f} {y + s * 0.55:.1f} '
            f'C {x - s * 0.5:.1f} {y + s * 0.3:.1f} {x - s * 0.5:.1f} {y - s * 1.1:.1f} {x:.1f} {y - s * 1.2:.1f} Z" fill="{c2}" opacity="0.85"/>'
            f'<path d="M {x - s * 0.25:.1f} {y + s * 0.62:.1f} L {x + s * 0.25:.1f} {y + s * 0.62:.1f} L {x + s * 0.16:.1f} {y + s * 0.9:.1f} '
            f'L {x - s * 0.16:.1f} {y + s * 0.9:.1f} Z" fill="{accent}"/></g>')


def _cottage_svg(x, base, s, body, roof, accent, win):
    return (f'<g><rect x="{x - s:.1f}" y="{base - s * 1.05:.1f}" width="{s * 2:.1f}" height="{s * 1.05:.1f}" fill="{body}"/>'
            f'<path d="M {x - s * 1.25:.1f} {base - s * 1.0:.1f} L {x:.1f} {base - s * 2.0:.1f} L {x + s * 1.25:.1f} {base - s * 1.0:.1f} Z" fill="{roof}"/>'
            f'<rect x="{x + s * 0.35:.1f}" y="{base - s * 1.75:.1f}" width="{s * 0.24:.1f}" height="{s * 0.55:.1f}" fill="{roof}"/>'
            f'<rect x="{x - s * 0.2:.1f}" y="{base - s * 0.62:.1f}" width="{s * 0.4:.1f}" height="{s * 0.62:.1f}" fill="{_darken(roof, 0.3)}"/>'
            f'<rect x="{x - s * 0.72:.1f}" y="{base - s * 0.78:.1f}" width="{s * 0.32:.1f}" height="{s * 0.3:.1f}" fill="{win}"/>'
            f'<rect x="{x + s * 0.42:.1f}" y="{base - s * 0.78:.1f}" width="{s * 0.32:.1f}" height="{s * 0.3:.1f}" fill="{win}"/>'
            f'<circle cx="{x:.1f}" cy="{base - s * 0.9:.1f}" r="{s * 2.4:.1f}" fill="{accent}" opacity="0.22" filter="url(#fBlur)"/></g>')


def _camel_svg(x, base, s, color):
    return (f'<g fill="{color}"><ellipse cx="{x:.1f}" cy="{base - s * 0.82:.1f}" rx="{s * 0.85:.1f}" ry="{s * 0.34:.1f}"/>'
            f'<circle cx="{x - s * 0.32:.1f}" cy="{base - s * 1.16:.1f}" r="{s * 0.3:.1f}"/>'
            f'<circle cx="{x + s * 0.28:.1f}" cy="{base - s * 1.14:.1f}" r="{s * 0.27:.1f}"/>'
            f'<path d="M {x + s * 0.68:.1f} {base - s * 0.9:.1f} Q {x + s * 1.15:.1f} {base - s * 1.08:.1f} {x + s * 1.12:.1f} {base - s * 1.42:.1f} '
            f'L {x + s * 1.38:.1f} {base - s * 1.32:.1f} L {x + s * 1.12:.1f} {base - s * 1.22:.1f} Q {x + s * 1.04:.1f} {base - s * 0.95:.1f} '
            f'{x + s * 0.8:.1f} {base - s * 0.68:.1f} Z"/>'
            + "".join(f'<rect x="{x + dx * s - s * 0.05:.1f}" y="{base - s * 0.62:.1f}" width="{s * 0.11:.1f}" height="{s * 0.62:.1f}"/>'
                      for dx in (-0.6, -0.32, 0.34, 0.6)) + '</g>')


def _rocket_svg(x, y, s, body, accent, flame, angle=-25):
    return (f'<g transform="translate({x:.1f} {y:.1f}) rotate({angle})">'
            f'<path d="M 0 {-s * 1.5:.1f} C {s * 0.55:.1f} {-s * 0.7:.1f} {s * 0.5:.1f} {s * 0.4:.1f} {s * 0.35:.1f} {s * 0.85:.1f} '
            f'L {-s * 0.35:.1f} {s * 0.85:.1f} C {-s * 0.5:.1f} {s * 0.4:.1f} {-s * 0.55:.1f} {-s * 0.7:.1f} 0 {-s * 1.5:.1f} Z" fill="{body}"/>'
            f'<path d="M 0 {-s * 1.5:.1f} C {s * 0.3:.1f} {-s * 0.95:.1f} {s * 0.32:.1f} {-s * 0.55:.1f} {s * 0.26:.1f} {-s * 0.45:.1f} '
            f'L {-s * 0.26:.1f} {-s * 0.45:.1f} C {-s * 0.32:.1f} {-s * 0.55:.1f} {-s * 0.3:.1f} {-s * 0.95:.1f} 0 {-s * 1.5:.1f} Z" fill="{accent}"/>'
            f'<circle cx="0" cy="{-s * 0.18:.1f}" r="{s * 0.2:.1f}" fill="#bfe9ff" stroke="{body}" stroke-width="{s * 0.06:.1f}"/>'
            f'<path d="M {-s * 0.35:.1f} {s * 0.42:.1f} L {-s * 0.78:.1f} {s * 1.0:.1f} L {-s * 0.3:.1f} {s * 0.82:.1f} Z" fill="{accent}"/>'
            f'<path d="M {s * 0.35:.1f} {s * 0.42:.1f} L {s * 0.78:.1f} {s * 1.0:.1f} L {s * 0.3:.1f} {s * 0.82:.1f} Z" fill="{accent}"/>'
            f'<path d="M {-s * 0.22:.1f} {s * 0.86:.1f} Q 0 {s * 1.75:.1f} {s * 0.22:.1f} {s * 0.86:.1f} Z" fill="{flame}"/>'
            f'<path d="M {-s * 0.1:.1f} {s * 0.86:.1f} Q 0 {s * 1.35:.1f} {s * 0.1:.1f} {s * 0.86:.1f} Z" fill="#fff3b0"/></g>')


def _rain_svg(rng, W, H, color, count, opacity=0.5, angle=-0.28, length=26):
    out = [f'<g stroke="{color}" stroke-linecap="round">']
    for _ in range(count):
        x = rng.uniform(-W * 0.1, W * 1.1)
        y = rng.uniform(-H * 0.05, H)
        ln = length * rng.uniform(0.6, 1.4)
        out.append(f'<line x1="{x:.1f}" y1="{y:.1f}" x2="{x + ln * angle:.1f}" y2="{y + ln:.1f}" '
                   f'stroke-width="{rng.uniform(0.9, 1.8):.2f}" opacity="{rng.uniform(opacity * 0.5, opacity):.2f}"/>')
    out.append('</g>')
    return "".join(out)


def _snow_svg(rng, W, H, color, count, opacity=0.9):
    out = [f'<g fill="{color}">']
    for _ in range(count):
        x = rng.uniform(0, W)
        y = rng.uniform(0, H)
        r = rng.uniform(1.2, 4.2)
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.2f}" opacity="{rng.uniform(opacity * 0.4, opacity):.2f}"/>')
    out.append('</g>')
    return "".join(out)


def _fog_svg(rng, W, H, P, count=5):
    out = []
    for _ in range(count):
        y = H * rng.uniform(0.35, 0.9)
        rx = W * rng.uniform(0.35, 0.7)
        ry = H * rng.uniform(0.035, 0.075)
        out.append(f'<ellipse cx="{rng.uniform(0.1, 0.9) * W:.1f}" cy="{y:.1f}" rx="{rx:.1f}" ry="{ry:.1f}" '
                   f'fill="{P["cloud"]}" opacity="{rng.uniform(0.10, 0.24):.2f}" filter="url(#fBlur)"/>')
    return "".join(out)


def _fireflies_svg(rng, W, H, color, count):
    out = []
    for _ in range(count):
        x = rng.uniform(W * 0.05, W * 0.95)
        y = rng.uniform(H * 0.55, H * 0.92)
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{rng.uniform(2.2, 4.4):.1f}" fill="{color}" opacity="{rng.uniform(0.5, 0.95):.2f}" filter="url(#fBlur6)"/>')
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="1.3" fill="#fffbe6" opacity="0.9"/>')
    return "".join(out)


def _celestial_svg(rng, time_key, W, H, P, horizon_y, glow=True):
    out = []
    if time_key == "night":
        x = W * rng.uniform(0.66, 0.82)
        y = H * rng.uniform(0.13, 0.22)
        r = W * 0.062
        if glow:
            out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r * 4.2:.1f}" fill="url(#gGlow)" opacity="0.55"/>')
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" fill="#f6f1dc"/>')
        for _ in range(4):
            a = rng.uniform(0, math.tau)
            d = rng.uniform(0, r * 0.55)
            out.append(f'<circle cx="{x + math.cos(a) * d:.1f}" cy="{y + math.sin(a) * d:.1f}" r="{rng.uniform(2.5, r * 0.22):.1f}" fill="#d9d2b8" opacity="0.7"/>')
    else:
        if time_key in ("sunset", "dawn"):
            low = True
            x = W * rng.uniform(0.28, 0.72)
            y = horizon_y - H * rng.uniform(0.015, 0.06)
            r = W * 0.085
        else:
            low = False
            x = W * rng.uniform(0.68, 0.84)
            y = H * rng.uniform(0.12, 0.2)
            r = W * 0.06
        if glow:
            out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r * (5.0 if low else 4.2):.1f}" fill="url(#gGlow)" opacity="{0.85 if low else 0.6}"/>')
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" fill="{P["sun"]}"/>')
        if not low:
            for k in range(12):
                a = k * math.tau / 12
                out.append(f'<line x1="{x + math.cos(a) * r * 1.35:.1f}" y1="{y + math.sin(a) * r * 1.35:.1f}" '
                           f'x2="{x + math.cos(a) * r * 1.7:.1f}" y2="{y + math.sin(a) * r * 1.7:.1f}" '
                           f'stroke="{P["sun"]}" stroke-width="{max(2.0, W * 0.004):.1f}" stroke-linecap="round" opacity="0.55"/>')
    return "".join(out)


def _scene_abstract(rng, spec, W, H, P):
    style = spec["style"]
    t = spec["time"]
    layers = [f'<rect x="-30" y="-30" width="{W + 60}" height="{H + 60}" fill="url(#gSky)"/>']
    if style == "neon":
        # Glowing rings and diagonal laser lines on a dark background
        layers.append(f'<rect x="0" y="{H * 0.68:.1f}" width="{W}" height="{H * 0.32:.1f}" fill="{_darken(P["sky"][0], 0.35)}"/>')
        for i in range(8):
            y = H * (0.68 + i * 0.04)
            layers.append(f'<line x1="0" y1="{y:.1f}" x2="{W}" y2="{y:.1f}" stroke="{P["accent"]}" stroke-width="1" opacity="{0.08 + i * 0.03:.2f}"/>')
        n = {"low": 3, "normal": 5, "high": 8}.get(spec["density"], 5)
        for i in range(n):
            cx = rng.uniform(W * 0.15, W * 0.85)
            cy = rng.uniform(H * 0.15, H * 0.85)
            r = rng.uniform(W * 0.08, W * 0.26)
            col = P["accent"] if i % 2 == 0 else P["glow"]
            layers.append(f'<g filter="url(#fBlur6)" opacity="0.95"><circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="none" stroke="{col}" stroke-width="{max(3, W * 0.006):.1f}"/></g>')
            layers.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="none" stroke="{_lighten(col, 0.35)}" stroke-width="{max(1.4, W * 0.002):.1f}"/>')
        for _ in range(n + 2):
            x1, y1 = rng.uniform(0, W), rng.uniform(H * 0.1, H)
            ln = rng.uniform(W * 0.12, W * 0.45)
            ang = math.radians(rng.uniform(-38, 38))
            col = rng.choice([P["accent"], P["glow"], P["sun"]])
            layers.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x1 + math.cos(ang) * ln:.1f}" y2="{y1 + math.sin(ang) * ln:.1f}" '
                          f'stroke="{col}" stroke-width="{rng.uniform(2, 5):.1f}" opacity="0.7" stroke-linecap="round"/>')
        layers.append(_stars_svg(rng, W, H, 40, P["star"], ymax=H * 0.5))
    elif style == "painterly":
        cols = [P["accent"], P["glow"], P["sun"], P["far"], P["mid"], P["water"][0], _lighten(P["sky"][1], 0.3)]
        for i in range(9):
            cx, cy = rng.uniform(0, W), rng.uniform(0, H)
            rx, ry = rng.uniform(W * 0.14, W * 0.42), rng.uniform(H * 0.10, H * 0.34)
            rot = rng.uniform(0, 180)
            layers.append(f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{rx:.1f}" ry="{ry:.1f}" fill="{rng.choice(cols)}" '
                          f'opacity="{rng.uniform(0.18, 0.42):.2f}" transform="rotate({rot:.0f} {cx:.1f} {cy:.1f})" filter="url(#fBlur)"/>')
        for _ in range(5):
            x1, y1 = rng.uniform(0, W), rng.uniform(0, H)
            ln = rng.uniform(W * 0.2, W * 0.6)
            ang = math.radians(rng.uniform(-25, 25))
            layers.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x1 + math.cos(ang) * ln:.1f}" y2="{y1 + math.sin(ang) * ln:.1f}" '
                          f'stroke="{_lighten(rng.choice(cols), 0.3)}" stroke-width="{rng.uniform(10, 28):.1f}" opacity="0.14" stroke-linecap="round"/>')
        layers.append(_stars_svg(rng, W, H, 25, P["star"], ymax=H * 0.6))
    elif style == "minimal":
        layers.append(f'<circle cx="{W * 0.68:.1f}" cy="{H * 0.32:.1f}" r="{W * 0.16:.1f}" fill="{P["accent"]}" opacity="0.95"/>')
        layers.append(f'<circle cx="{W * 0.68:.1f}" cy="{H * 0.32:.1f}" r="{W * 0.24:.1f}" fill="none" stroke="{P["accent"]}" stroke-width="{max(1.5, W * 0.002):.1f}" opacity="0.5"/>')
        layers.append(f'<path d="M 0 {H * 0.72:.1f} Q {W * 0.35:.1f} {H * 0.56:.1f} {W * 0.62:.1f} {H * 0.7:.1f} T {W} {H * 0.64:.1f} L {W} {H} L 0 {H} Z" fill="{P["near"]}"/>')
        layers.append(f'<path d="M 0 {H * 0.82:.1f} Q {W * 0.45:.1f} {H * 0.7:.1f} {W} {H * 0.84:.1f} L {W} {H} L 0 {H} Z" fill="{P["mid"]}"/>')
        layers.append(f'<line x1="{W * 0.1:.1f}" y1="{H * 0.18:.1f}" x2="{W * 0.34:.1f}" y2="{H * 0.18:.1f}" stroke="{P["text"]}" stroke-width="{max(2, W * 0.004):.1f}" opacity="0.6"/>')
        layers.append(_birds_svg(rng, W, H, P["near"], count=3, ymin=0.2, ymax=0.32))
    else:
        n = {"low": 4, "normal": 8, "high": 13}.get(spec["density"], 8)
        cols = [P["accent"], P["glow"], P["sun"], P["far"], P["mid"], P["water"][0], P["near"], _lighten(P["sky"][1], 0.35)]
        for i in range(n):
            kind = rng.choice(["circle", "ring", "tri", "pill", "arc", "blob", "dots"])
            cx, cy = rng.uniform(W * 0.05, W * 0.95), rng.uniform(H * 0.05, H * 0.95)
            col = rng.choice(cols)
            op = rng.uniform(0.35, 0.9)
            if kind == "circle":
                layers.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{rng.uniform(W * 0.06, W * 0.3):.1f}" fill="{col}" opacity="{op:.2f}"/>')
            elif kind == "ring":
                layers.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{rng.uniform(W * 0.08, W * 0.28):.1f}" fill="none" stroke="{col}" stroke-width="{rng.uniform(W * 0.006, W * 0.03):.1f}" opacity="{op:.2f}"/>')
            elif kind == "tri":
                s = rng.uniform(W * 0.1, W * 0.3)
                a0 = rng.uniform(0, math.tau)
                p = [(cx + math.cos(a0 + k * math.tau / 3) * s, cy + math.sin(a0 + k * math.tau / 3) * s) for k in range(3)]
                layers.append(f'<path d="M {p[0][0]:.1f} {p[0][1]:.1f} L {p[1][0]:.1f} {p[1][1]:.1f} L {p[2][0]:.1f} {p[2][1]:.1f} Z" fill="{col}" opacity="{op:.2f}"/>')
            elif kind == "pill":
                w, h = rng.uniform(W * 0.12, W * 0.45), rng.uniform(H * 0.025, H * 0.07)
                rot = rng.uniform(-40, 40)
                layers.append(f'<rect x="{cx - w / 2:.1f}" y="{cy - h / 2:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{h / 2:.1f}" fill="{col}" opacity="{op:.2f}" transform="rotate({rot:.1f} {cx:.1f} {cy:.1f})"/>')
            elif kind == "arc":
                r = rng.uniform(W * 0.12, W * 0.34)
                a1 = rng.uniform(0, 360)
                layers.append(f'<path d="M {cx - r:.1f} {cy:.1f} A {r:.1f} {r:.1f} 0 0 1 {cx + r:.1f} {cy:.1f}" fill="none" stroke="{col}" stroke-width="{rng.uniform(W * 0.008, W * 0.025):.1f}" opacity="{op:.2f}" transform="rotate({a1:.0f} {cx:.1f} {cy:.1f})"/>')
            elif kind == "blob":
                d = (f"M {cx:.1f} {cy - W * 0.1:.1f} C {cx + W * 0.16:.1f} {cy - W * 0.12:.1f} {cx + W * 0.18:.1f} {cy + W * 0.08:.1f} {cx + W * 0.03:.1f} {cy + W * 0.12:.1f} "
                     f"C {cx - W * 0.14:.1f} {cy + W * 0.16:.1f} {cx - W * 0.18:.1f} {cy - W * 0.04:.1f} {cx - W * 0.03:.1f} {cy - W * 0.1:.1f} Z")
                layers.append(f'<path d="{d}" fill="{col}" opacity="{op * 0.8:.2f}"/>')
            else:
                for k in range(5):
                    layers.append(f'<circle cx="{cx + k * W * 0.028:.1f}" cy="{cy + rng.uniform(-6, 6):.1f}" r="{W * 0.012:.1f}" fill="{col}" opacity="{op:.2f}"/>')
        if spec["style"] == "geometric" or _has(_norm(spec["prompt"]), ["هندسی", "خطوط", "شبکه"]):
            step = W / 12
            for k in range(1, 12):
                layers.append(f'<line x1="{k * step:.1f}" y1="0" x2="{k * step:.1f}" y2="{H}" stroke="{P["text"]}" stroke-width="1" opacity="0.10"/>')
            for k in range(1, int(12 * H / W) + 1):
                layers.append(f'<line x1="0" y1="{k * step:.1f}" x2="{W}" y2="{k * step:.1f}" stroke="{P["text"]}" stroke-width="1" opacity="0.10"/>')
    return layers


def _scene_mountain(rng, spec, W, H, P):
    horizon = H * 0.64
    layers = [f'<rect x="-30" y="-30" width="{W + 60}" height="{H + 60}" fill="url(#gSky)"/>']
    if spec["time"] == "night" or "stars" in spec["extras"]:
        layers.append(_stars_svg(rng, W, H, 70 if spec["time"] == "night" else 22, P["star"], ymax=horizon * 0.85))
    layers.append(_celestial_svg(rng, spec["time"], W, H, P, horizon))
    if spec["style"] != "minimal":
        layers.append(_clouds_svg(rng, W, H, P, {"low": 2, "normal": 4, "high": 7}.get(spec["density"], 4) + (2 if "clouds" in spec["weather"] else 0)))
    far_fill = _mix(P["far"], P["sky"][1], 0.35)
    layers.append(_mountains_svg(rng, W, H, horizon + 4, H * 0.30, 4, far_fill, snow=_lighten(P["snow"], 0.1) if spec["time"] in ("day", "dawn") or "snow" in spec["weather"] else None))
    if "waterfall" in spec["extras"]:
        wx = W * rng.uniform(0.4, 0.6)
        layers.append(f'<path d="M {wx:.1f} {horizon - H * 0.18:.1f} Q {wx + 8:.1f} {horizon + 0:.1f} {wx - 4:.1f} {horizon + H * 0.03:.1f} '
                      f'L {wx + 16:.1f} {horizon + H * 0.03:.1f} Q {wx + 22:.1f} {horizon - H * 0.1:.1f} {wx + 10:.1f} {horizon - H * 0.18:.1f} Z" fill="#e6f6ff" opacity="0.85"/>')
        layers.append(f'<ellipse cx="{wx + 6:.1f}" cy="{horizon + H * 0.035:.1f}" rx="{W * 0.045:.1f}" ry="{H * 0.012:.1f}" fill="#ffffff" opacity="0.6" filter="url(#fBlur6)"/>')
    layers.append(_mountains_svg(rng, W, H, horizon + H * 0.08, H * 0.23, 3, P["mid"]))
    layers.append(_hills_svg(rng, W, H, horizon + H * 0.21, H * 0.07, 5, P["near"], bottom=H))
    # foreground hill
    layers.append(_hills_svg(rng, W, H, horizon + H * 0.30, H * 0.05, 4, _darken(P["near"], 0.22), bottom=H))
    snow_on = "snow" in spec["weather"] or spec["time"] == "day"
    trees = {"low": 4, "normal": 8, "high": 14}.get(spec["density"], 8)
    for i in range(trees):
        x = W * (0.04 + 0.92 * (i + rng.uniform(0.1, 0.9)) / trees)
        base = H * rng.uniform(0.94, 1.02)
        h = H * rng.uniform(0.11, 0.21)
        layers.append(_pine_svg(x, base, h, _darken(P["near"], 0.3) if i % 3 else P["near"], snow=P["snow"] if snow_on and rng.random() < 0.6 else None))
    if "cottage" in spec["extras"]:
        cx = W * rng.uniform(0.28, 0.68)
        layers.append(_cottage_svg(cx, H * 0.93, H * 0.062, _darken(P["mid"], 0.05), _darken(P["accent"], 0.45), P["win"], P["win"]))
    if "birds" in spec["extras"] or spec["style"] == "cartoon":
        layers.append(_birds_svg(rng, W, H, _darken(P["near"], 0.3), count=5 if "birds" in spec["extras"] else 3))
    if "balloon" in spec["extras"]:
        layers.append(_balloon_svg(W * rng.uniform(0.2, 0.4), H * rng.uniform(0.28, 0.4), W * 0.045, P["accent"], P["sun"], _darken(P["near"], 0.3)))
    if "moon" in spec["extras"] and spec["time"] != "night":
        layers.append(_celestial_svg(rng, "night", W, H, P, horizon))
    if spec["time"] == "dawn" or spec["time"] == "day":
        layers.append(_birds_svg(rng, W, H, _darken(P["far"], 0.25), count=3, ymin=0.18, ymax=0.3, size=W * 0.01))
    return layers


def _scene_sea(rng, spec, W, H, P):
    horizon = H * 0.56
    layers = [f'<rect x="-30" y="-30" width="{W + 60}" height="{H + 60}" fill="url(#gSky)"/>']
    if spec["time"] == "night" or "stars" in spec["extras"]:
        layers.append(_stars_svg(rng, W, H, 70 if spec["time"] == "night" else 20, P["star"], ymax=horizon * 0.9))
    layers.append(_celestial_svg(rng, spec["time"], W, H, P, horizon))
    layers.append(_clouds_svg(rng, W, H, P, {"low": 2, "normal": 4, "high": 7}.get(spec["density"], 4) + (2 if "clouds" in spec["weather"] else 0), ymax=0.42))
    # distant island with palms
    ix, iw = W * rng.uniform(0.08, 0.26), W * rng.uniform(0.16, 0.24)
    layers.append(f'<path d="M {ix - iw:.1f} {horizon + 1:.1f} Q {ix:.1f} {horizon - H * 0.075:.1f} {ix + iw:.1f} {horizon + 1:.1f} Z" fill="{_mix(P["near"], P["sky"][1], 0.25)}"/>')
    if spec["style"] != "minimal":
        layers.append(_palm_svg(ix - iw * 0.25, horizon - H * 0.005, H * 0.075, _mix(P["near"], P["leaf"], 0.4), rng, lean=-1))
        layers.append(_palm_svg(ix + iw * 0.15, horizon - H * 0.005, H * 0.06, _mix(P["near"], P["leaf"], 0.4), rng, lean=1))
    # water
    layers.append(f'<rect x="-20" y="{horizon:.1f}" width="{W + 40}" height="{H - horizon + 20:.1f}" fill="url(#gWater)"/>')
    # horizon light band + reflection
    layers.append(f'<rect x="0" y="{horizon - 1:.1f}" width="{W}" height="{max(2, H * 0.004):.1f}" fill="{_lighten(P["sun"], 0.2)}" opacity="0.55"/>')
    sun_x = W * 0.5
    try:
        sun_x = W * (0.28 + 0.44 * rng.random())
    except Exception:
        pass
    if spec["time"] in ("sunset", "dawn", "day"):
        for k in range(12):
            yy = horizon + (H - horizon) * (k / 11.0) ** 1.5
            ww = W * (0.05 + 0.14 * k / 11.0) * rng.uniform(0.6, 1.2)
            layers.append(f'<ellipse cx="{sun_x + rng.uniform(-W * 0.03, W * 0.03):.1f}" cy="{yy:.1f}" rx="{ww:.1f}" ry="{max(1.6, H * 0.004):.1f}" fill="{P["glow"]}" opacity="{0.5 - 0.25 * k / 11.0:.2f}"/>')
    else:
        for k in range(9):
            yy = horizon + (H - horizon) * (k / 8.0) ** 1.4
            ww = W * (0.025 + 0.05 * k / 8.0)
            layers.append(f'<ellipse cx="{sun_x + rng.uniform(-W * 0.04, W * 0.04):.1f}" cy="{yy:.1f}" rx="{ww:.1f}" ry="{max(1.5, H * 0.003):.1f}" fill="{P["sun"]}" opacity="0.22"/>')
    rows = {"low": 5, "normal": 8, "high": 12}.get(spec["density"], 8)
    for r in range(rows):
        t = (r + 1) / rows
        yy = horizon + (H - horizon) * (t ** 1.35) * 0.9
        amp = H * (0.006 + 0.022 * t)
        seg = W / (6 + 3 * t)
        xs = -seg
        d = f"M {xs:.1f} {yy:.1f}"
        x = xs
        while x < W + seg:
            h = amp * rng.uniform(0.5, 1.3)
            d += f" q {seg / 2:.1f} {-h:.1f} {seg:.1f} 0"
            x += seg
        col = _mix(P["water"][0], P["water"][1], min(1.0, t * 1.05 + rng.uniform(-0.08, 0.08)))
        layers.append(f'<path d="{d} L {W + seg:.1f} {H + 10:.1f} L {-seg:.1f} {H + 10:.1f} Z" fill="{col}" opacity="{0.30 + 0.5 * t:.2f}"/>')
        if r % 2 == 0:
            layers.append(f'<path d="{d}" fill="none" stroke="{_lighten(col, 0.5)}" stroke-width="{max(1.0, 1.2 + 1.8 * t):.1f}" opacity="{0.22 + 0.25 * t:.2f}" stroke-linecap="round"/>')
    if "fish" in spec["extras"] or spec["style"] == "cartoon":
        for k in range(2 if "fish" in spec["extras"] else 1):
            fx = W * rng.uniform(0.2, 0.8)
            fy = H * rng.uniform(0.72, 0.86)
            s = W * 0.045
            layers.append(f'<g><path d="M {fx - s:.1f} {fy:.1f} Q {fx:.1f} {fy - s * 0.75:.1f} {fx + s:.1f} {fy:.1f} Q {fx:.1f} {fy + s * 0.35:.1f} {fx - s:.1f} {fy:.1f} Z" fill="{_mix(P["accent"], P["sun"], 0.3)}"/>'
                          f'<path d="M {fx - s:.1f} {fy:.1f} L {fx - s * 1.55:.1f} {fy - s * 0.55:.1f} L {fx - s * 1.45:.1f} {fy + s * 0.4:.1f} Z" fill="{P["accent"]}"/></g>')
            layers.append(f'<ellipse cx="{fx:.1f}" cy="{fy + s * 0.35:.1f}" rx="{s * 1.2:.1f}" ry="{s * 0.18:.1f}" fill="{_lighten(P["water"][0], 0.5)}" opacity="0.35"/>')
    if "boat" in spec["extras"]:
        bx = W * rng.uniform(0.45, 0.72)
        by = horizon + (H - horizon) * 0.34
        layers.append(_boat_svg(bx, by, W * 0.042, _darken(P["near"], 0.25), _lighten(P["cloud"], 0.15), P["accent"], refl=_lighten(P["water"][0], 0.4)))
    if "birds" in spec["extras"] or spec["style"] == "cartoon" or rng.random() < 0.7:
        layers.append(_birds_svg(rng, W, H, _mix(P["near"], P["sky"][0], 0.3), count=5 if "birds" in spec["extras"] else 3, ymin=0.12, ymax=0.36))
    if "balloon" in spec["extras"]:
        layers.append(_balloon_svg(W * rng.uniform(0.15, 0.35), H * rng.uniform(0.2, 0.32), W * 0.04, P["accent"], P["sun"], _darken(P["near"], 0.3)))
    return layers


def _scene_forest(rng, spec, W, H, P):
    horizon = H * 0.6
    layers = [f'<rect x="-30" y="-30" width="{W + 60}" height="{H + 60}" fill="url(#gSky)"/>']
    if spec["time"] == "night":
        layers.append(_stars_svg(rng, W, H, 50, P["star"], ymax=horizon))
    layers.append(_celestial_svg(rng, spec["time"], W, H, P, horizon))
    if spec["time"] in ("day", "dawn", "sunset") and spec["style"] != "minimal":
        for k in range(4):
            x = W * (0.55 + k * 0.08)
            layers.append(f'<path d="M {x:.1f} 0 L {x + W * 0.14:.1f} 0 L {x - W * 0.18:.1f} {H * 0.8:.1f} L {x - W * 0.42:.1f} {H * 0.8:.1f} Z" fill="{P["sun"]}" opacity="0.07"/>')
    layers.append(_clouds_svg(rng, W, H, P, {"low": 1, "normal": 3, "high": 5}.get(spec["density"], 3) + (2 if "clouds" in spec["weather"] else 0), ymax=0.36))
    layers.append(_hills_svg(rng, W, H, horizon + H * 0.02, H * 0.10, 5, _mix(P["far"], P["sky"][1], 0.35), bottom=H))
    # back tree row
    row = {"low": 6, "normal": 11, "high": 17}.get(spec["density"], 11)
    for i in range(row):
        x = W * (0.02 + 0.96 * (i + rng.uniform(0.15, 0.85)) / row)
        layers.append(_pine_svg(x, H * rng.uniform(0.72, 0.79), H * rng.uniform(0.16, 0.24), _mix(P["mid"], P["sky"][1], 0.22), rng=rng))
    layers.append(_hills_svg(rng, W, H, horizon + H * 0.19, H * 0.07, 5, P["mid"], bottom=H))
    # light path / clearing
    layers.append(f'<path d="M {W * 0.47:.1f} {horizon + H * 0.1:.1f} Q {W * 0.44:.1f} {H * 0.82:.1f} {W * 0.3:.1f} {H:.1f} L {W * 0.7:.1f} {H:.1f} Q {W * 0.58:.1f} {H * 0.8:.1f} {W * 0.55:.1f} {horizon + H * 0.1:.1f} Z" fill="{_mix(P["sun"], P["ground"], 0.45)}" opacity="0.55"/>')
    # near trees on both sides
    sides = [(-0.03, 0.36), (0.12, 0.28), (0.92, 0.34), (1.03, 0.42)] if spec["style"] != "minimal" else [(-0.02, 0.36), (1.02, 0.38)]
    for sx, sh in sides:
        x = W * (sx + rng.uniform(-0.04, 0.04))
        base = H * rng.uniform(0.97, 1.03)
        h = H * sh * rng.uniform(0.85, 1.1)
        if spec["style"] == "cartoon" or sx in (0.12, 0.92):
            layers.append(_round_tree_svg(x, base, h, _darken(P["near"], 0.45), _darken(P["near"], 0.12), P["accent"], rng))
        else:
            layers.append(_pine_svg(x, base, h, _darken(P["near"], 0.25), snow=P["snow"] if "snow" in spec["weather"] else None, rng=rng))
    if "cottage" in spec["extras"]:
        layers.append(_cottage_svg(W * 0.68, H * 0.9, H * 0.058, _darken(P["mid"], 0.1), _darken(P["accent"], 0.4), P["win"], P["win"]))
    layers.append(_hills_svg(rng, W, H, H * 0.955, H * 0.035, 6, _darken(P["near"], 0.28), bottom=H))
    fl = {"low": 3, "normal": 8, "high": 14}.get(spec["density"], 8) + (4 if "flowers" in spec["extras"] else 0)
    petals = [P["accent"], _lighten(P["accent"], 0.3), "#ffffff", "#ffd6e7", P["glow"]]
    for i in range(fl):
        x = W * rng.uniform(0.08, 0.92)
        base = H * rng.uniform(0.9, 1.0)
        layers.append(_flower_svg(rng, x, base, H * rng.uniform(0.035, 0.06), rng.choice(petals), P["sun"], _darken(P["leaf"], 0.15)))
    if spec["time"] == "night":
        layers.append(_fireflies_svg(rng, W, H, P["glow"], 14))
    if "birds" in spec["extras"] or spec["style"] == "cartoon":
        layers.append(_birds_svg(rng, W, H, P["sun"], count=4, ymin=0.15, ymax=0.32))
    if "balloon" in spec["extras"]:
        layers.append(_balloon_svg(W * rng.uniform(0.25, 0.45), H * 0.26, W * 0.04, P["accent"], P["sun"], _darken(P["near"], 0.3)))
    if "waterfall" in spec["extras"]:
        wx = W * rng.uniform(0.32, 0.45)
        wy0, wy1 = H * 0.5, H * 0.88
        layers.append(f'<path d="M {wx:.1f} {wy0:.1f} Q {wx - W * 0.012:.1f} {wy0 + (wy1 - wy0) * 0.5:.1f} {wx - W * 0.022:.1f} {wy1:.1f} '
                      f'L {wx + W * 0.045:.1f} {wy1:.1f} Q {wx + W * 0.04:.1f} {wy0 + (wy1 - wy0) * 0.5:.1f} {wx + W * 0.03:.1f} {wy0:.1f} Z" '
                      f'fill="url(#gFall)" opacity="0.92"/>')
        for k in range(3):
            fx = wx + W * (0.004 + k * 0.011)
            layers.append(f'<path d="M {fx:.1f} {wy0 + H * 0.01:.1f} Q {fx - W * 0.004:.1f} {wy0 + (wy1 - wy0) * 0.5:.1f} {fx - W * 0.007:.1f} {wy1 - H * 0.01:.1f}" '
                          f'stroke="#ffffff" stroke-width="{max(1.6, W * 0.0028):.1f}" fill="none" opacity="0.55" stroke-linecap="round"/>')
        layers.append(f'<ellipse cx="{wx + W * 0.012:.1f}" cy="{wy1:.1f}" rx="{W * 0.06:.1f}" ry="{H * 0.022:.1f}" fill="#ffffff" opacity="0.65" filter="url(#fBlur6)"/>')
        layers.append(f'<ellipse cx="{wx + W * 0.012:.1f}" cy="{wy1 + H * 0.006:.1f}" rx="{W * 0.042:.1f}" ry="{H * 0.012:.1f}" fill="#dff4ff" opacity="0.85"/>')
    return layers


def _scene_desert(rng, spec, W, H, P):
    horizon = H * 0.58
    layers = [f'<rect x="-30" y="-30" width="{W + 60}" height="{H + 60}" fill="url(#gSky)"/>']
    if spec["time"] == "night" or "stars" in spec["extras"]:
        layers.append(_stars_svg(rng, W, H, 70 if spec["time"] == "night" else 26, P["star"], ymax=horizon))
    layers.append(_celestial_svg(rng, spec["time"], W, H, P, horizon))
    layers.append(_clouds_svg(rng, W, H, P, {"low": 1, "normal": 3, "high": 5}.get(spec["density"], 3) + (2 if "clouds" in spec["weather"] else 0), ymax=0.32, op=0.6))
    s1, s2 = P["sand"]
    layers.append(_hills_svg(rng, W, H, horizon + H * 0.04, H * 0.10, 4, _mix(s1, P["far"], 0.45), bottom=H))
    layers.append(_hills_svg(rng, W, H, horizon + H * 0.15, H * 0.09, 3, _mix(s1, s2, 0.25), bottom=H))
    # dune crest highlights
    layers.append(f'<path d="M 0 {horizon + H * 0.16:.1f} Q {W * 0.3:.1f} {horizon + H * 0.07:.1f} {W * 0.55:.1f} {horizon + H * 0.14:.1f} T {W} {horizon + H * 0.12:.1f}" fill="none" stroke="{_lighten(s1, 0.35)}" stroke-width="{max(2, W * 0.004):.1f}" opacity="0.45"/>')
    layers.append(_hills_svg(rng, W, H, horizon + H * 0.30, H * 0.075, 3, s1, bottom=H))
    layers.append(_hills_svg(rng, W, H, H * 0.95, H * 0.05, 3, s2, bottom=H))
    if "واحه" in _norm(spec.get("prompt", "")) or "نخل" in _norm(spec.get("prompt", "")):
        ox, oy = W * rng.uniform(0.62, 0.78), horizon + H * 0.2
        layers.append(f'<ellipse cx="{ox:.1f}" cy="{oy:.1f}" rx="{W * 0.11:.1f}" ry="{H * 0.025:.1f}" fill="{P["water"][0]}" opacity="0.85"/>')
        layers.append(f'<ellipse cx="{ox:.1f}" cy="{oy:.1f}" rx="{W * 0.08:.1f}" ry="{H * 0.014:.1f}" fill="{_lighten(P["water"][0], 0.5)}" opacity="0.6"/>')
        layers.append(_palm_svg(ox - W * 0.06, oy, H * 0.19, P["leaf"], rng, lean=-1))
        layers.append(_palm_svg(ox + W * 0.045, oy, H * 0.16, _darken(P["leaf"], 0.1), rng, lean=1))
    if "camel" in spec["extras"]:
        base_y = H * rng.uniform(0.84, 0.88)
        for k in range(3):
            layers.append(_camel_svg(W * (0.52 - k * 0.125), base_y - k * H * 0.012, H * 0.058, _darken(s2, 0.45)))
    if "cottage" in spec["extras"]:
        layers.append(_cottage_svg(W * 0.22, H * 0.86, H * 0.045, _mix(s2, P["bld"], 0.4), _darken(s2, 0.25), P["win"], P["win"]))
    if "birds" in spec["extras"]:
        layers.append(_birds_svg(rng, W, H, _darken(s2, 0.3), count=4, ymin=0.2, ymax=0.36))
    if "balloon" in spec["extras"]:
        layers.append(_balloon_svg(W * rng.uniform(0.6, 0.8), H * 0.28, W * 0.04, P["accent"], P["sun"], _darken(s2, 0.3)))
    return layers


def _scene_city(rng, spec, W, H, P):
    ground = H * 0.8
    night_like = spec["time"] in ("night", "sunset", "dawn")
    layers = [f'<rect x="-30" y="-30" width="{W + 60}" height="{H + 60}" fill="url(#gSky)"/>']
    if night_like or "stars" in spec["extras"]:
        layers.append(_stars_svg(rng, W, H, 55 if spec["time"] == "night" else 20, P["star"], ymax=H * 0.5))
    layers.append(_celestial_svg(rng, spec["time"], W, H, P, ground))
    layers.append(_clouds_svg(rng, W, H, P, {"low": 2, "normal": 4, "high": 6}.get(spec["density"], 4), ymax=0.34))

    def skyline(n, min_h, max_h, fill, win_col, win_prob, base_y):
        out = []
        step = (W + 80) / n
        for i in range(n):
            bw = step * rng.uniform(0.66, 0.96)
            x = -40 + i * step + (step - bw) / 2
            bh = H * rng.uniform(min_h, max_h)
            top = base_y - bh
            r = 0.0
            if rng.random() < 0.3:
                r = min(bw * 0.12, 16)
                out.append(f'<rect x="{x:.1f}" y="{top:.1f}" width="{bw:.1f}" height="{bh + 4:.1f}" rx="{r:.1f}" fill="{fill}"/>')
            else:
                out.append(f'<rect x="{x:.1f}" y="{top:.1f}" width="{bw:.1f}" height="{bh + 4:.1f}" fill="{fill}"/>')
            if rng.random() < 0.35:
                out.append(f'<line x1="{x + bw * 0.5:.1f}" y1="{top:.1f}" x2="{x + bw * 0.5:.1f}" y2="{top - H * rng.uniform(0.02, 0.06):.1f}" stroke="{fill}" stroke-width="{max(2, W * 0.003):.1f}"/>')
            if win_prob > 0:
                cols = max(1, int(bw / (W * 0.03)))
                rows = max(1, int(bh / (H * 0.052)))
                cw = bw * 0.58 / cols
                ch = H * 0.022
                sx = x + bw * 0.21
                sy = top + H * 0.028
                for rr in range(min(rows, 14)):
                    for cc in range(min(cols, 7)):
                        if rng.random() < win_prob:
                            out.append(f'<rect x="{sx + cc * (bw * 0.82 / max(1, cols)):.1f}" y="{sy + rr * H * 0.05:.1f}" width="{cw:.1f}" height="{ch:.1f}" fill="{win_col}" opacity="{rng.uniform(0.55, 0.95):.2f}"/>')
        return "".join(out)

    far_fill = _mix(P["bld"], P["sky"][1], 0.35)
    layers.append(skyline(max(7, min(12, W // 110)), 0.16, 0.34, far_fill, _mix(P["win"], far_fill, 0.5), 0.12 if night_like else 0, ground - H * 0.02))
    layers.append(skyline(max(6, min(11, W // 100)), 0.24, 0.5, P["bld2"], P["win"], 0.38 if night_like else 0.12, ground))
    layers.append(f'<rect x="-20" y="{ground:.1f}" width="{W + 40}" height="{H - ground + 20:.1f}" fill="{_darken(P["near"], 0.15)}"/>')
    # street lights reflection
    for k in range(7):
        x = W * (0.08 + k * 0.14 + rng.uniform(-0.02, 0.02))
        layers.append(f'<rect x="{x - W * 0.004:.1f}" y="{ground:.1f}" width="{W * 0.008:.1f}" height="{H * rng.uniform(0.06, 0.14):.1f}" fill="{P["win"]}" opacity="0.18"/>')
        layers.append(f'<circle cx="{x:.1f}" cy="{ground:.1f}" r="{W * 0.012:.1f}" fill="{P["win"]}" opacity="0.5" filter="url(#fBlur6)"/>')
    if night_like:
        for k in range(8):
            x = W * rng.uniform(0.05, 0.95)
            layers.append(f'<ellipse cx="{x:.1f}" cy="{H * rng.uniform(0.85, 0.97):.1f}" rx="{W * rng.uniform(0.04, 0.1):.1f}" ry="{H * rng.uniform(0.006, 0.012):.1f}" fill="{P["win"]}" opacity="0.22"/>')
    if "birds" in spec["extras"] or spec["time"] == "day":
        layers.append(_birds_svg(rng, W, H, _mix(P["bld2"], P["sky"][1], 0.25), count=4, ymin=0.12, ymax=0.3))
    if "balloon" in spec["extras"]:
        layers.append(_balloon_svg(W * rng.uniform(0.2, 0.35), H * 0.24, W * 0.038, P["accent"], P["sun"], _darken(P["near"], 0.3)))
    return layers


def _scene_space(rng, spec, W, H, P):
    layers = [f'<rect x="-30" y="-30" width="{W + 60}" height="{H + 60}" fill="url(#gSky)"/>']
    # nebula blobs
    for _ in range(6):
        cx, cy = rng.uniform(0, W), rng.uniform(0, H)
        rx, ry = rng.uniform(W * 0.15, W * 0.4), rng.uniform(H * 0.1, H * 0.3)
        col = rng.choice([P["cloud"], P["glow"], P["accent"], "#7c3aed", "#db2777"])
        layers.append(f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{rx:.1f}" ry="{ry:.1f}" fill="{col}" opacity="{rng.uniform(0.10, 0.24):.2f}" filter="url(#fBlur)" transform="rotate({rng.uniform(-40, 40):.0f} {cx:.1f} {cy:.1f})"/>')
    layers.append(_stars_svg(rng, W, H, {"low": 70, "normal": 130, "high": 200}.get(spec["density"], 130), P["star"], big=7))
    # big planet
    px, py = W * rng.uniform(0.6, 0.78), H * rng.uniform(0.32, 0.46)
    pr = W * rng.uniform(0.15, 0.22)
    layers.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{pr * 1.7:.1f}" fill="url(#gGlow)" opacity="0.35"/>')
    ring = f'<ellipse cx="{px:.1f}" cy="{py:.1f}" rx="{pr * 1.75:.1f}" ry="{pr * 0.42:.1f}" fill="none" stroke="{_mix(P["accent"], P["sun"], 0.4)}" stroke-width="{pr * 0.13:.1f}" opacity="0.75" transform="rotate(-18 {px:.1f} {py:.1f})"/>'
    layers.append(f'<g transform="rotate(-18 {px:.1f} {py:.1f})"><path d="M {px - pr * 1.75:.1f} {py:.1f} A {pr * 1.75:.1f} {pr * 0.42:.1f} 0 0 1 {px + pr * 1.75:.1f} {py:.1f}" fill="none" stroke="{_mix(P["accent"], P["sun"], 0.4)}" stroke-width="{pr * 0.13:.1f}" opacity="0.55"/></g>')
    layers.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{pr:.1f}" fill="url(#gPlanet)"/>')
    for k in range(4):
        yy = py - pr * 0.5 + k * pr * 0.35
        layers.append(f'<ellipse cx="{px:.1f}" cy="{yy:.1f}" rx="{pr * rng.uniform(0.75, 0.95):.1f}" ry="{pr * rng.uniform(0.05, 0.1):.1f}" fill="{_lighten(P["accent"], 0.35)}" opacity="0.22"/>')
    layers.append(f'<circle cx="{px - pr * 0.3:.1f}" cy="{py - pr * 0.3:.1f}" r="{pr * 0.55:.1f}" fill="#ffffff" opacity="0.10"/>')
    layers.append(ring)
    # small moon(s)
    mx, my = W * rng.uniform(0.14, 0.3), H * rng.uniform(0.16, 0.28)
    mr = W * rng.uniform(0.035, 0.06)
    layers.append(f'<circle cx="{mx:.1f}" cy="{my:.1f}" r="{mr * 2.4:.1f}" fill="url(#gGlow)" opacity="0.35"/>')
    layers.append(f'<circle cx="{mx:.1f}" cy="{my:.1f}" r="{mr:.1f}" fill="url(#gPlanet)" opacity="0.9"/>')
    for _ in range(4):
        a, d = rng.uniform(0, math.tau), rng.uniform(0, mr * 0.55)
        layers.append(f'<circle cx="{mx + math.cos(a) * d:.1f}" cy="{my + math.sin(a) * d:.1f}" r="{mr * rng.uniform(0.08, 0.2):.1f}" fill="{_darken(P["accent"], 0.35)}" opacity="0.5"/>')
    if "ماه" in spec["extras"] or "moon" in spec["extras"]:
        layers.append(_celestial_svg(rng, "night", W, H, P, H * 0.6))
    # shooting star
    sx, sy = W * rng.uniform(0.1, 0.35), H * rng.uniform(0.1, 0.25)
    layers.append(f'<line x1="{sx:.1f}" y1="{sy:.1f}" x2="{sx + W * 0.16:.1f}" y2="{sy + H * 0.07:.1f}" stroke="{P["star"]}" stroke-width="{max(2, W * 0.003):.1f}" stroke-linecap="round" opacity="0.8"/>')
    layers.append(f'<circle cx="{sx:.1f}" cy="{sy:.1f}" r="{W * 0.008:.1f}" fill="#ffffff"/>')
    # constellation
    pts = [(W * rng.uniform(0.08, 0.42), H * rng.uniform(0.55, 0.8)) for _ in range(5)]
    layers.append('<polyline points="' + " ".join(f"{x:.1f},{y:.1f}" for x, y in pts) + f'" fill="none" stroke="{P["star"]}" stroke-width="1.5" opacity="0.35"/>')
    for x, y in pts:
        layers.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{W * 0.006:.1f}" fill="#ffffff"/>')
    if _has(_norm(spec.get("prompt", "")), ["موشک", "سفینه", "فضانورد", "rocket"]):
        layers.append(_rocket_svg(W * rng.uniform(0.28, 0.4), H * rng.uniform(0.6, 0.72), W * 0.03, "#e8edf7", P["accent"], P["glow"]))
    return layers


def _scene_garden(rng, spec, W, H, P):
    horizon = H * 0.56
    layers = [f'<rect x="-30" y="-30" width="{W + 60}" height="{H + 60}" fill="url(#gSky)"/>']
    if spec["time"] == "night":
        layers.append(_stars_svg(rng, W, H, 60, P["star"], ymax=horizon))
    layers.append(_celestial_svg(rng, spec["time"], W, H, P, horizon))
    layers.append(_clouds_svg(rng, W, H, P, {"low": 2, "normal": 4, "high": 7}.get(spec["density"], 4) + (2 if "clouds" in spec["weather"] else 0), ymax=0.36))
    layers.append(_hills_svg(rng, W, H, horizon + H * 0.03, H * 0.09, 5, _mix(P["far"], P["leaf"], 0.3), bottom=H))
    # bushes row (overlapping circles)
    for i in range({"low": 6, "normal": 12, "high": 18}.get(spec["density"], 12)):
        x = W * (i + rng.uniform(0.2, 0.8)) / 12
        y = H * rng.uniform(0.62, 0.7)
        r = W * rng.uniform(0.045, 0.085)
        layers.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" fill="{_mix(P["mid"], P["leaf"], rng.uniform(0.3, 0.8))}"/>')
    layers.append(_hills_svg(rng, W, H, horizon + H * 0.2, H * 0.06, 4, _mix(P["near"], P["leaf"], 0.45), bottom=H))
    # big trees
    tree_side = [0.14, 0.86] if spec["style"] != "minimal" else [0.15, 0.85]
    for sx in tree_side:
        layers.append(_round_tree_svg(W * sx + rng.uniform(-W * 0.03, W * 0.03), H * rng.uniform(0.9, 0.95), H * rng.uniform(0.34, 0.44),
                                      _darken(P["leaf"], 0.45), _darken(P["leaf"], 0.12), P["accent"], rng))
    layers.append(_hills_svg(rng, W, H, H * 0.93, H * 0.04, 4, _mix(P["near"], P["leaf"], 0.35), bottom=H))
    fl = {"low": 8, "normal": 18, "high": 30}.get(spec["density"], 18)
    petals = [P["accent"], _lighten(P["accent"], 0.3), "#ffffff", "#ffd6e7", "#ff8fab", "#c4b5fd", P["glow"]]
    for i in range(fl):
        x = W * rng.uniform(0.03, 0.97)
        base = H * rng.uniform(0.86, 1.01)
        layers.append(_flower_svg(rng, x, base, H * rng.uniform(0.05, 0.1) * (0.75 + 0.5 * (base / H - 0.85) / 0.16),
                                  rng.choice(petals), P["sun"], _darken(P["leaf"], 0.2)))
    if spec["style"] == "cartoon" or "birds" in spec["extras"] or rng.random() < 0.5:
        layers.append(_birds_svg(rng, W, H, _darken(P["far"], 0.25), count=4, ymin=0.14, ymax=0.32))
    if "cottage" in spec["extras"]:
        layers.append(_cottage_svg(W * 0.5, H * 0.86, H * 0.06, _lighten(P["mid"], 0.5), _darken(P["accent"], 0.35), P["win"], P["win"]))
    if "balloon" in spec["extras"]:
        layers.append(_balloon_svg(W * rng.uniform(0.3, 0.7), H * 0.22, W * 0.038, P["accent"], P["sun"], _darken(P["near"], 0.3)))
    if spec["time"] == "night":
        layers.append(_fireflies_svg(rng, W, H, P["glow"], 12))
    return layers


_SCENE_FUNCS = {"abstract": _scene_abstract, "mountain": _scene_mountain, "sea": _scene_sea, "forest": _scene_forest,
                "desert": _scene_desert, "city": _scene_city, "space": _scene_space, "garden": _scene_garden}


# ===========================================================================
# SVG composition
# ===========================================================================
_FILTER_ORDER = ["bw", "sepia", "muted", "vivid", "cool", "warm", "bright", "dark", "contrast", "invert",
                 "blur", "neon"]


def _post_primitives(post: dict, W: int) -> str:
    fl = [f for f in _FILTER_ORDER if f in (post.get("filters") or [])]
    parts = []
    for f in fl:
        if f == "bw":
            parts.append('<feColorMatrix type="saturate" values="0"/>')
        elif f == "sepia":
            parts.append('<feColorMatrix type="matrix" values="0.393 0.769 0.189 0 0  0.349 0.686 0.168 0 0  0.272 0.534 0.131 0 0  0 0 0 1 0"/>')
        elif f == "muted":
            parts.append('<feColorMatrix type="saturate" values="0.58"/>')
        elif f == "vivid":
            parts.append('<feColorMatrix type="saturate" values="1.55"/>')
        elif f == "cool":
            parts.append('<feColorMatrix type="matrix" values="0.97 0 0 0 0  0 1.01 0 0 0.02  0 0 1.14 0 0.06  0 0 0 1 0"/>')
        elif f == "warm":
            parts.append('<feColorMatrix type="matrix" values="1.12 0 0 0 0.04  0 1.02 0 0 0  0 0 0.86 0 0  0 0 0 1 0"/>')
        elif f == "bright":
            parts.append('<feComponentTransfer><feFuncR type="linear" slope="1.2"/><feFuncG type="linear" slope="1.2"/><feFuncB type="linear" slope="1.2"/></feComponentTransfer>')
        elif f == "dark":
            parts.append('<feComponentTransfer><feFuncR type="linear" slope="0.8"/><feFuncG type="linear" slope="0.8"/><feFuncB type="linear" slope="0.8"/></feComponentTransfer>')
        elif f == "contrast":
            parts.append('<feComponentTransfer><feFuncR type="linear" slope="1.3" intercept="-0.12"/><feFuncG type="linear" slope="1.3" intercept="-0.12"/><feFuncB type="linear" slope="1.3" intercept="-0.12"/></feComponentTransfer>')
        elif f == "invert":
            parts.append('<feComponentTransfer><feFuncR type="table" tableValues="1 0"/><feFuncG type="table" tableValues="1 0"/><feFuncB type="table" tableValues="1 0"/></feComponentTransfer>')
        elif f == "blur":
            parts.append(f'<feGaussianBlur stdDeviation="{max(2.0, W * 0.0032):.2f}"/>')
        elif f == "neon":
            sd = max(2.5, W * 0.004)
            parts.append(f'<feGaussianBlur stdDeviation="{sd:.2f}" result="nGlow"/><feMerge><feMergeNode in="nGlow"/><feMergeNode in="nGlow"/><feMergeNode in="SourceGraphic"/></feMerge>')
    return "".join(parts)


def _base_defs(spec: dict, W: int, H: int) -> str:
    P = spec["palette"]
    accent_dark = _darken(_mix(P["accent"], "#6d28d9", 0.45), 0.5)
    parts = [
        f'<linearGradient id="gSky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{P["sky"][0]}"/><stop offset="1" stop-color="{P["sky"][1]}"/></linearGradient>',
        f'<radialGradient id="gGlow"><stop offset="0" stop-color="{P["glow"]}" stop-opacity="0.85"/><stop offset="0.45" stop-color="{P["glow"]}" stop-opacity="0.32"/><stop offset="1" stop-color="{P["glow"]}" stop-opacity="0"/></radialGradient>',
        f'<linearGradient id="gWater" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{P["water"][0]}"/><stop offset="1" stop-color="{P["water"][1]}"/></linearGradient>',
        '<linearGradient id="gFall" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffffff"/><stop offset="0.5" stop-color="#d9f2ff"/><stop offset="1" stop-color="#9fdcf5"/></linearGradient>',
        f'<radialGradient id="gPlanet" cx="0.35" cy="0.3" r="0.9"><stop offset="0" stop-color="{_lighten(P["accent"], 0.4)}"/><stop offset="0.55" stop-color="{P["accent"]}"/><stop offset="1" stop-color="{accent_dark}"/></radialGradient>',
        '<radialGradient id="gVig" cx="0.5" cy="0.5" r="0.78"><stop offset="0.55" stop-color="#000000" stop-opacity="0"/><stop offset="1" stop-color="#000000" stop-opacity="0.42"/></radialGradient>',
        f'<filter id="fBlur" x="-40%" y="-40%" width="180%" height="180%"><feGaussianBlur stdDeviation="{max(8.0, W * 0.016):.1f}"/></filter>',
        '<filter id="fBlur6" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="6"/></filter>',
        '<filter id="fGrain" x="0" y="0" width="100%" height="100%"><feTurbulence type="fractalNoise" baseFrequency="0.85" numOctaves="2" seed="7" stitchTiles="stitch"/><feColorMatrix type="saturate" values="0"/></filter>',
        f'<filter id="fPainterly" x="-8%" y="-8%" width="116%" height="116%"><feTurbulence type="fractalNoise" baseFrequency="0.014" numOctaves="3" seed="{int(spec.get("seed", 1)) % 97 + 1}" result="turb"/><feDisplacementMap in="SourceGraphic" in2="turb" scale="{max(10.0, W * 0.016):.1f}" xChannelSelector="R" yChannelSelector="G"/></filter>',
    ]
    return "<defs>" + "".join(parts) + "</defs>"


def _wrap_text_lines(text: str, max_chars: int, max_lines: int = 3) -> list[str]:
    text = " ".join(str(text or "").split())
    if not text:
        return []
    words = text.split(" ")
    lines, cur = [], ""
    for w in words:
        while len(w) > max_chars:
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(w[:max_chars])
            w = w[max_chars:]
        cand = (cur + " " + w).strip()
        if len(cand) <= max_chars:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines[:max_lines]


def _captions_svg(captions, W: int, H: int, P: dict, has_border: bool = False) -> str:
    caps = [" ".join(str(c).split()) for c in (captions or []) if str(c or "").strip()]
    if not caps:
        return ""
    font = max(22, int(W * 0.038))
    lh = int(font * 1.55)
    max_chars = max(10, int((W * 0.80) / (font * 0.60)))
    blocks = []
    for c in caps[:3]:
        lines = _wrap_text_lines(c, max_chars, 3)
        if lines:
            blocks.append(lines)
    if not blocks:
        return ""
    total_lines = sum(len(b) for b in blocks)
    out = []
    y = H - (H * 0.09 if not has_border else H * 0.115) - (total_lines - 1) * lh
    for b in blocks:
        widest = max(len(x) for x in b) * font * 0.60
        bw = widest + font * 1.5
        bh = len(b) * lh + font * 0.55
        bx = (W - bw) / 2
        by = y - font * 1.05
        out.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="{min(28, bh * 0.3):.1f}" fill="#050816" opacity="0.58"/>')
        out.append(f'<rect x="{bx:.1f}" y="{by + bh - max(3, font * 0.1):.1f}" width="{bw:.1f}" height="{max(3, font * 0.1):.1f}" rx="2" fill="{P["accent"]}" opacity="0.9"/>')
        for ln in b:
            out.append(f'<text x="{W / 2:.1f}" y="{y:.1f}" text-anchor="middle" direction="rtl" font-family="Tahoma, \'Segoe UI\', \'Vazirmatn\', sans-serif" '
                       f'font-size="{font}" font-weight="bold" fill="#ffffff">{_esc(ln)}</text>')
            y += lh
    return "".join(out)


def _weather_overlay_svg(weather, rng, W: int, H: int, P: dict, opacity_scale: float = 1.0) -> str:
    out = []
    if "fog" in weather:
        out.append(_fog_svg(rng, W, H, P, 4))
    if "rain" in weather:
        out.append(_rain_svg(rng, W, H, "#dbeafe", {"low": 30, "normal": 70, "high": 110}.get("normal", 70) if W < 900 else 90,
                             opacity=0.45 * opacity_scale))
    if "snow" in weather:
        out.append(_snow_svg(rng, W, H, P.get("snow", "#ffffff"), 60 if W < 900 else 90, opacity=0.9 * opacity_scale))
    return "".join(out)


def _compose_art(inner_svg: str, spec: dict, W: int, H: int, defs_extra: str = "") -> str:
    """Wrap the artwork layers with post filters, flips, crop, border, vignette and captions."""
    P = spec["palette"]
    post = spec.get("post") or _blank_post()
    prim = _post_primitives(post, W)
    defs = _base_defs(spec, W, H) + defs_extra
    if prim:
        defs += f'<filter id="postFx" x="-10%" y="-10%" width="120%" height="120%" color-interpolation-filters="sRGB">{prim}</filter>'
    clip_attr = ""
    if post.get("circle") or post.get("round"):
        if post.get("circle"):
            side = min(W, H)
            ox, oy = (W - side) / 2, (H - side) / 2
            clip_shape = f'<circle cx="{W / 2:.1f}" cy="{H / 2:.1f}" r="{side / 2:.1f}"/>'
            vb = f"{ox:.1f} {oy:.1f} {side:.1f} {side:.1f}"
        else:
            r = min(W, H) * 0.085
            clip_shape = f'<rect x="0" y="0" width="{W}" height="{H}" rx="{r:.1f}"/>'
            vb = f"0 0 {W} {H}"
        defs += f'<clipPath id="artClip">{clip_shape}</clipPath>'
        view = vb
    else:
        view = f"0 0 {W} {H}"
    # transforms: flips around the canvas centre
    trs = []
    if post.get("flip_h"):
        trs.append(f"translate({W},0) scale(-1,1)")
    if post.get("flip_v"):
        trs.append(f"translate(0,{H}) scale(1,-1)")
    tr_attr = f' transform="{" ".join(trs)}"' if trs else ""
    flt_attr = ' filter="url(#postFx)"' if prim else ""
    border_svg = ""
    if post.get("border"):
        bw = max(10, int(min(W, H) * 0.028))
        if post.get("circle"):
            side = min(W, H)
            rr = side / 2 - bw / 2
            border_svg = (f'<circle cx="{W / 2:.1f}" cy="{H / 2:.1f}" r="{rr:.1f}" fill="none" stroke="#f8fafc" '
                          f'stroke-width="{bw:.1f}" opacity="0.96"/>'
                          f'<circle cx="{W / 2:.1f}" cy="{H / 2:.1f}" r="{rr - bw * 0.9:.1f}" fill="none" '
                          f'stroke="{P["accent"]}" stroke-width="{max(2, bw * 0.28):.1f}" opacity="0.8"/>')
        else:
            border_svg = (f'<rect x="{bw / 2:.1f}" y="{bw / 2:.1f}" width="{W - bw:.1f}" height="{H - bw:.1f}" fill="none" '
                          f'stroke="#f8fafc" stroke-width="{bw:.1f}" opacity="0.92"/>'
                          f'<rect x="{bw * 1.5:.1f}" y="{bw * 1.5:.1f}" width="{W - bw * 3:.1f}" height="{H - bw * 3:.1f}" fill="none" '
                          f'stroke="{P["accent"]}" stroke-width="{max(2, bw * 0.28):.1f}" opacity="0.75"/>')
    overlays = []
    overlays.append(f'<rect x="0" y="0" width="{W}" height="{H}" fill="url(#gVig)"/>')
    overlays.append(f'<rect x="0" y="0" width="{W}" height="{H}" filter="url(#fGrain)" opacity="{0.085 if spec.get("style") == "painterly" else 0.04}"/>')
    overlays.append(border_svg)
    overlays.append(_captions_svg(post.get("captions"), W, H, P, bool(post.get("border"))))
    clip_open = '<g clip-path="url(#artClip)">' if (post.get("circle") or post.get("round")) else "<g>"
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view}" width="{W}" height="{H}" '
           f'preserveAspectRatio="xMidYMid meet">{defs}'
           f'{clip_open}<g{tr_attr}><g{flt_attr}>{inner_svg}</g></g></g>'
           f'{"".join(overlays)}</svg>')
    return svg


def _render_vector_svg(spec: dict) -> str:
    W, H = spec["size"]
    P = spec["palette"]
    scene = spec.get("scene") if spec.get("scene") in _SCENE_FUNCS else "mountain"
    seed = int(spec.get("seed", 1))
    scene_salt = int(hashlib.md5(scene.encode("utf-8")).hexdigest()[:8], 16)
    rng = random.Random((seed ^ scene_salt ^ 0xA11CE) & 0x7FFFFFFF)
    fn = _SCENE_FUNCS[scene]
    layers = fn(rng, spec, W, H, P)
    weather = list(spec.get("weather") or [])
    if weather:
        layers.append(_weather_overlay_svg(weather, rng, W, H, P))
    inner = "".join(layers)
    defs_extra = ""
    if spec.get("style") == "painterly" and scene != "abstract":
        inner = f'<rect x="-40" y="-40" width="{W + 80}" height="{H + 80}" fill="{P["sky"][1]}"/><g filter="url(#fPainterly)">{inner}</g>'
    return _compose_art(inner, spec, W, H, defs_extra)


def _raster_svg(raster: dict, post: dict, spec_like: dict) -> str:
    """Build an edited SVG around an uploaded raster image (filters, crop, overlays, captions)."""
    data = raster.get("data") or b""
    mime = raster.get("mime") or filetools.sniff_image_mime(data) or "image/png"
    w0, h0 = raster.get("width") or 0, raster.get("height") or 0
    if not (w0 and h0):
        w0, h0 = filetools.image_size(data, mime) or (1024, 1024)
    W, H = int(w0), int(h0)
    if max(W, H) > 1600:
        scale = 1600.0 / max(W, H)
        W, H = int(W * scale), int(H * scale)
    data_uri = f"data:{mime};base64," + base64.b64encode(data).decode("ascii")
    P = spec_like["palette"]
    rng = random.Random(int(spec_like.get("seed", 1)) ^ 0x5A77)
    prim = _post_primitives(post, W)
    defs = _base_defs(spec_like, W, H)
    if prim:
        defs += f'<filter id="postFx" x="-10%" y="-10%" width="120%" height="120%" color-interpolation-filters="sRGB">{prim}</filter>'
    view = f"0 0 {W} {H}"
    clip_attr = ""
    if post.get("circle"):
        side = min(W, H)
        ox, oy = (W - side) / 2, (H - side) / 2
        defs += f'<clipPath id="artClip"><circle cx="{W / 2:.1f}" cy="{H / 2:.1f}" r="{side / 2:.1f}"/></clipPath>'
        clip_attr = ' clip-path="url(#artClip)"'
        view = f"{ox:.1f} {oy:.1f} {side:.1f} {side:.1f}"
    elif post.get("round"):
        r = min(W, H) * 0.085
        defs += f'<clipPath id="artClip"><rect x="0" y="0" width="{W}" height="{H}" rx="{r:.1f}"/></clipPath>'
        clip_attr = ' clip-path="url(#artClip)"'
    trs = []
    if post.get("flip_h"):
        trs.append(f"translate({W},0) scale(-1,1)")
    if post.get("flip_v"):
        trs.append(f"translate(0,{H}) scale(1,-1)")
    tr_attr = f' transform="{" ".join(trs)}"' if trs else ""
    flt_attr = ' filter="url(#postFx)"' if prim else ""
    overlay = _weather_overlay_svg(list(post.get("weather") or []), rng, W, H, P)
    border_svg = ""
    if post.get("border"):
        bw = max(10, int(min(W, H) * 0.028))
        if post.get("circle"):
            side = min(W, H)
            rr = side / 2 - bw / 2
            border_svg = (f'<circle cx="{W / 2:.1f}" cy="{H / 2:.1f}" r="{rr:.1f}" fill="none" stroke="#f8fafc" '
                          f'stroke-width="{bw:.1f}" opacity="0.96"/>'
                          f'<circle cx="{W / 2:.1f}" cy="{H / 2:.1f}" r="{rr - bw * 0.9:.1f}" fill="none" '
                          f'stroke="{P["accent"]}" stroke-width="{max(2, bw * 0.28):.1f}" opacity="0.8"/>')
        else:
            border_svg = (f'<rect x="{bw / 2:.1f}" y="{bw / 2:.1f}" width="{W - bw:.1f}" height="{H - bw:.1f}" fill="none" '
                          f'stroke="#f8fafc" stroke-width="{bw:.1f}" opacity="0.92"/>'
                          f'<rect x="{bw * 1.5:.1f}" y="{bw * 1.5:.1f}" width="{W - bw * 3:.1f}" height="{H - bw * 3:.1f}" fill="none" '
                          f'stroke="{P["accent"]}" stroke-width="{max(2, bw * 0.28):.1f}" opacity="0.75"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view}" width="{W}" height="{H}" '
            f'preserveAspectRatio="xMidYMid meet">{defs}'
            f'<g{clip_attr}><g{tr_attr}><g{flt_attr}><image x="0" y="0" width="{W}" height="{H}" href="{data_uri}" preserveAspectRatio="xMidYMid slice"/></g>'
            f'{overlay}</g></g>'
            f'<rect x="0" y="0" width="{W}" height="{H}" fill="url(#gVig)"/>'
            f'<rect x="0" y="0" width="{W}" height="{H}" filter="url(#fGrain)" opacity="0.045"/>'
            f'{border_svg}{_captions_svg(post.get("captions"), W, H, P, bool(post.get("border")))}</svg>')


# ===========================================================================
# Post-processing / edit helpers
# ===========================================================================
def _merge_post(start: dict | None, delta: dict, is_raster: bool) -> tuple[dict, list[str]]:
    post = _blank_post()
    for k in ("flip_h", "flip_v", "round", "circle", "border"):
        post[k] = bool((start or {}).get(k))
    post["filters"] = [f for f in ((start or {}).get("filters") or []) if f in _FILTER_ORDER]
    post["captions"] = [" ".join(str(c).split()) for c in ((start or {}).get("captions") or []) if str(c).strip()]
    post["weather"] = [w for w in ((start or {}).get("weather") or []) if w in ("rain", "snow", "fog")]
    labels: list[str] = []
    filters = list(post["filters"])
    opposites = {"bright": "dark", "dark": "bright", "cool": "warm", "warm": "cool", "vivid": "muted", "muted": "vivid"}
    for f in delta.get("add_filters") or []:
        if f == "bw":
            filters = [x for x in filters if x not in ("sepia", "muted", "vivid")]
        if f in ("vivid", "muted", "sepia"):
            filters = [x for x in filters if x != "bw"]
        if f in opposites:
            filters = [x for x in filters if x != opposites[f]]
        if f in _FILTER_ORDER and f not in filters:
            filters.append(f)
            labels.append(_FILTER_LABELS.get(f, f))
    for f in delta.get("rm_filters") or []:
        if f in filters:
            filters = [x for x in filters if x != f]
            labels.append("حذف " + _FILTER_LABELS.get(f, f))
    post["filters"] = [f for f in _FILTER_ORDER if f in filters]
    if delta.get("flip_h"):
        post["flip_h"] = not post["flip_h"]
        if not delta.get("rot180"):
            labels.append("قرینهٔ افقی")
    if delta.get("flip_v"):
        post["flip_v"] = not post["flip_v"]
        if not delta.get("rot180"):
            labels.append("وارونه")
    if delta.get("rot180"):
        labels.append("چرخش ۱۸۰ درجه")
    if delta.get("circle"):
        post["circle"] = True
        labels.append("برش دایره‌ای")
    elif delta.get("round"):
        post["circle"] = False
        if not post["round"]:
            labels.append("گوشه‌های گرد")
        post["round"] = True
    if delta.get("square"):
        post["circle"] = False
        post["round"] = False
    if delta.get("border_set"):
        newb = bool(delta.get("border"))
        if newb != post["border"]:
            post["border"] = newb
            labels.append("قاب" if newb else "حذف قاب")
    if delta.get("captions_clear"):
        if post["captions"]:
            labels.append("حذف متن")
        post["captions"] = []
    for c in delta.get("captions") or []:
        if c not in post["captions"]:
            post["captions"].append(c)
            labels.append(f"نوشتن «{c}»")
    if is_raster:
        for w in delta.get("rm_weather") or []:
            if w in post["weather"]:
                post["weather"] = [x for x in post["weather"] if x != w]
                labels.append(f"حذف {_WEATHER_LABELS.get(w, w)}")
        for w in delta.get("add_weather") or []:
            if w in ("rain", "snow", "fog") and w not in post["weather"]:
                post["weather"].append(w)
                labels.append(_WEATHER_LABELS.get(w, w))
    return post, labels


def _base_for(scene: str, time_key: str, style: str) -> str:
    if style == "neon":
        return "neon"
    if scene == "space":
        return "space"
    if scene == "desert":
        return "desert" if time_key in (None, "day") else "sunset"
    if scene == "forest" and time_key in (None, "day", "dawn"):
        return "forest"
    if time_key:
        return time_key
    return "day"


def _palette_for(scene: str, time_key: str, style: str, colors: list[str]) -> dict:
    pal = _normalize_palette(_PALETTES[_base_for(scene, time_key, style)])
    if scene == "desert":
        pal["near"] = _mix(pal["near"], pal["sand"][1], 0.55)
        pal["ground"] = pal["sand"][1]
    if scene == "forest" and _base_for(scene, time_key, style) == "forest":
        pal["far"] = "#2f8f7a"
    if scene == "city":
        pal["near"] = _darken(pal["bld2"], 0.15)
    if scene == "space":
        pal["near"] = "#0a0520"
    _apply_colors(pal, colors)
    return pal


def _describe_spec(spec: dict) -> str:
    scene = _SCENE_LABELS.get(spec.get("scene"), "طبیعت")
    bits = [scene]
    if spec.get("time") in _TIME_LABELS:
        bits.append(_TIME_LABELS[spec["time"]])
    for w in spec.get("weather") or []:
        bits.append(_WEATHER_LABELS.get(w, w))
    bits.append("سبک " + _STYLE_LABELS.get(spec.get("style") or "", "برداری"))
    return " · ".join(bits)


def _image_message(kind: str, summary: str, prompt: str, is_edit: bool) -> str:
    if is_edit:
        return (f"عکس را ویرایش کردم ({summary}).\n\n{('تغییرات: ' + prompt + chr(10) + chr(10)) if prompt else ''}"
                "اگر تغییر دیگری می‌خواهی، دوباره دکمهٔ «ویرایش» را بزن یا در حالت «عکس» بنویس چه چیزی عوض شود؛ "
                "مثلاً «شبش کن، پرنده اضافه کن و بنویس شب بخیر» یا «سیاه و سفید کن و قاب بگذار».")
    return (f"عکس «{summary}» را ساختم.\n\n"
            "برای تغییرش، روی دکمهٔ «ویرایش» همین عکس بزن یا در حالت «عکس» یک عکس پیوست کن و بنویس چه تغییری می‌خواهی؛ "
            "مثلاً «غروبش کن و قایق اضافه کن» یا «سیاه و سفید با متن “خاطره”».\n"
            "توجه: این یک تصویرساز برداری آفلاین است (نه مدل هوش مصنوعی عکس‌ساز مانند ChatGPT)؛ به همین دلیل خروجی هنری و برداری است.")


def generate_image(prompt: str, options: dict | None = None) -> dict:
    options = options or {}
    prompt = " ".join(str(prompt or "").split())
    if not prompt:
        raise CreativeError("برای ساختن عکس، اول توصیفش را بنویس.")
    spec = parse_brief(prompt, options)
    svg = _render_vector_svg(spec)
    W, H = spec["size"]
    summary = f"تصویر برداری · {_describe_spec(spec)} · {fa_digits(W)}×{fa_digits(H)}"
    return {
        "type": "image", "mime": "image/svg+xml", "ext": "svg", "data": svg, "prompt": prompt,
        "title": prompt[:80], "summary": summary,
        "message": _image_message("image", summary, "", False),
        "meta": {"spec": spec, "width": W, "height": H, "seed": spec["seed"]},
    }


def _raster_spec_like(mime: str, seed: int, prompt: str) -> dict:
    spec = parse_brief(prompt or "image", {"seed": seed})
    spec["size"] = [1024, 1024]
    spec["post"] = _blank_post()
    return spec


def _raster_semantic_filters(delta: dict, labels: list[str]) -> list[str]:
    """Map scene-ish edit requests (night, neon...) of a raster photo onto filters/overlays."""
    adds: list[str] = []
    tk = delta.get("time")
    if tk == "night":
        adds += ["dark", "cool"]
        labels.append("حال‌وهوای شبانه")
    elif tk == "sunset":
        adds += ["warm", "vivid"]
        labels.append("حال‌وهوای غروب")
    elif tk == "dawn":
        adds += ["bright", "cool"]
        labels.append("حال‌وهوای طلوع")
    elif tk == "day":
        adds += ["bright", "warm"]
        labels.append("حال‌وهوای روز")
    if delta.get("style") == "neon":
        adds += ["neon", "vivid"]
        labels.append("درخشش نئونی")
    elif delta.get("style") == "minimal":
        adds.append("muted")
        labels.append("حالت مینیمال (کم‌رنگ‌تر)")
    elif delta.get("style") == "geometric":
        labels.append("حس هندسی")
    elif delta.get("style") in ("cartoon", "painterly"):
        adds.append("vivid")
        labels.append("رنگ‌آمیزی هنری")
    for c in delta.get("colors") or []:
        r, g, b = _rgb(c)
        if b > r + 20:
            adds.append("cool")
        elif r > b + 20:
            adds.append("warm")
        labels.append("ته‌رنگ " + _COLOR_NAMES.get(c, c))
    if delta.get("clear_colors"):
        labels.append("ته‌رنگ پیش‌فرض")
    out = []
    for f in adds:
        if f in _FILTER_ORDER and f not in out:
            out.append(f)
    return out


def edit_image(prompt: str, source: dict, options: dict | None = None) -> dict:
    options = options or {}
    prompt = " ".join(str(prompt or "").split())
    if not prompt:
        raise CreativeError("بنویس چه تغییری روی عکس می‌خواهی؛ مثلاً «شبش کن و باران اضافه کن».")
    delta = parse_edit_instruction(prompt)
    stype = (source or {}).get("type")
    if stype == "artifact":
        base_spec = (source or {}).get("spec")
        if not isinstance(base_spec, dict) or not base_spec.get("scene"):
            raise CreativeError("این عکس برای ویرایش قابل استفاده نیست؛ یک عکس تازه بساز یا عکس دلخواهت را پیوست کن.")
        spec = copy.deepcopy(base_spec)
        spec.setdefault("post", _blank_post())
        old = spec["post"]
        for k in ("flip_h", "flip_v", "round", "circle", "border"):
            old.setdefault(k, False)
        old.setdefault("filters", [])
        old.setdefault("captions", [])
        old.setdefault("weather", [])
        labels: list[str] = []
        structural = False
        if delta.get("scene") and delta["scene"] in _SCENE_FUNCS:
            if delta["scene"] != spec["scene"]:
                spec["scene"] = delta["scene"]
                labels.append(f"صحنهٔ {_SCENE_LABELS.get(delta['scene'], delta['scene'])}")
                structural = True
        if delta.get("time") and delta["time"] != spec.get("time"):
            spec["time"] = delta["time"]
            labels.append(_TIME_LABELS.get(delta["time"], delta["time"]))
            structural = True
        if delta.get("style") is not None and delta.get("style") != spec.get("style"):
            spec["style"] = delta["style"]
            labels.append("سبک " + _STYLE_LABELS.get(delta["style"], delta["style"] or "برداری"))
            structural = True
        new_extras = set(spec.get("extras") or [])
        for k in delta.get("rm_extras") or []:
            if k in new_extras:
                new_extras.discard(k)
                labels.append(f"حذف {_EXTRA_LABELS.get(k, k)}")
                structural = True
        for k in delta.get("add_extras") or []:
            if k not in new_extras:
                new_extras.add(k)
                labels.append(f"افزودن {_EXTRA_LABELS.get(k, k)}")
                structural = True
        if spec.get("scene") == "space":
            new_extras.add("stars")
        spec["extras"] = sorted(new_extras)
        new_weather = [w for w in (spec.get("weather") or []) if w not in (delta.get("rm_weather") or [])]
        for w in delta.get("rm_weather") or []:
            if w in (spec.get("weather") or []):
                labels.append(f"بدون {_WEATHER_LABELS.get(w, w)}")
                structural = True
        for w in delta.get("add_weather") or []:
            if w not in new_weather and w not in ("clouds",):
                new_weather.append(w)
                labels.append(_WEATHER_LABELS.get(w, w))
                structural = True
            elif w == "clouds" and "clouds" not in new_weather:
                new_weather.append("clouds")
                labels.append("ابری")
                structural = True
        if delta.get("clear_colors"):
            if spec.get("colors"):
                labels.append("رنگ پیش‌فرض")
                structural = True
            spec["colors"] = []
        elif delta.get("colors"):
            cols = list(delta["colors"])
            if cols != (spec.get("colors") or []):
                spec["colors"] = cols
                for c in cols:
                    labels.append("رنگ " + _COLOR_NAMES.get(c, c))
                structural = True
        post_new, post_labels = _merge_post(old, delta, False)
        labels.extend(post_labels)
        spec["post"] = post_new
        if delta.get("regenerate"):
            spec["seed"] = _seed_for(prompt + "#" + str(spec.get("seed", 0)), None) ^ int(spec.get("seed", 0))
            labels.append("طرح تازه")
            structural = True
        if structural:
            spec["weather"] = new_weather
            spec["palette"] = _palette_for(spec["scene"], spec.get("time"), spec.get("style") or "", spec.get("colors") or [])
        fallback = False
        if not labels:
            fallback = True
            fl = [f for f in _FILTER_ORDER if f in set(spec["post"]["filters"]) | {"vivid", "contrast"}]
            fl = [f for f in _FILTER_ORDER if f in fl]
            spec["post"]["filters"] = fl
            labels = ["بهبود رنگ و وضوح"]
        svg = _render_vector_svg(spec)
        W, H = spec["size"]
        summary = f"تصویر برداری ویرایش‌شده · {_describe_spec(spec)} · {fa_digits(W)}×{fa_digits(H)}"
        changes = "، ".join(labels)
        if fallback:
            msg = ("تغییر مشخصی در دستور پیدا نکردم؛ برای همین رنگ و وضوح عکس را کمی بهتر کردم. "
                   "برای تغییر واقعی بنویس چه چیزی عوض شود؛ مثلاً «شبش کن و پرنده اضافه کن» یا «سیاه و سفید کن و بنویس خاطره».\n\n"
                   f"جزئیات: {summary}")
        else:
            msg = (f"عکس را ویرایش کردم؛ تغییرات: {changes}.\n\n"
                   f"جزئیات: {summary}\n\n"
                   "برای تغییر بعدی دوباره در حالت «عکس» بنویس چه شود؛ مثلاً «قاب بگذار»، «باران اضافه کن» یا «متنش را عوض کن».")
        return {
            "type": "image", "mime": "image/svg+xml", "ext": "svg", "data": svg, "prompt": prompt,
            "title": "ویرایش: " + prompt[:70], "summary": summary, "message": msg,
            "meta": {"spec": spec, "width": W, "height": H, "seed": spec["seed"], "edited": True, "changes": labels},
        }
    if stype == "upload":
        data = (source or {}).get("data") or b""
        name = (source or {}).get("name") or "عکس"
        mime = (source or {}).get("mime") or filetools.sniff_image_mime(data)
        if not data or not mime or not mime.startswith("image/"):
            raise CreativeError("برای ویرایش، یک فایل عکس معتبر (PNG، JPG، WebP، GIF یا BMP) پیوست کن.")
        dims = filetools.image_size(data, mime) or (1024, 1024)
        raster = {"data": data, "mime": mime, "width": dims[0], "height": dims[1], "name": name}
        post = _blank_post()
        start = (source or {}).get("post")
        if isinstance(start, dict):
            for k in ("flip_h", "flip_v", "round", "circle", "border"):
                post[k] = bool(start.get(k))
            post["filters"] = [f for f in (start.get("filters") or []) if f in _FILTER_ORDER]
            post["captions"] = [" ".join(str(c).split()) for c in (start.get("captions") or []) if str(c).strip()]
            post["weather"] = [w for w in (start.get("weather") or []) if w in ("rain", "snow", "fog")]
        # Scene-like requests (night/neon/tint...) become filter requests on a raster photo;
        # explicit filter, flip, crop, border and caption instructions go through _merge_post once.
        labels = []
        sem_filters = _raster_semantic_filters(delta, labels)
        combined = copy.deepcopy(delta)
        combined["add_filters"] = list(dict.fromkeys(sem_filters + list(delta.get("add_filters") or [])))
        post_tmp, post_labels = _merge_post(post, combined, True)
        for lb in post_labels:
            if lb not in labels:
                labels.append(lb)
        if not labels:
            fb, fb_labels = _merge_post(post_tmp, {"add_filters": ["vivid", "contrast"]}, True)
            post_tmp = fb
            labels.append("بهبود رنگ و وضوح")
        seed = _seed_for(prompt + name, options.get("seed"))
        spec_like = _raster_spec_like(mime, seed, prompt)
        if spec_like.get("style") == "neon":
            spec_like["palette"] = _normalize_palette(_PALETTES["neon"])
        svg = _raster_svg(raster, post_tmp, spec_like)
        W, H = raster["width"], raster["height"]
        summary = f"عکس پیوست ویرایش‌شده · {fa_digits(W)}×{fa_digits(H)}"
        changes = "، ".join(labels)
        msg = (f"عکس پیوست را ویرایش کردم؛ تغییرات: {changes}.\n\n"
               f"جزئیات: {summary}\n"
               "این ویرایش با فیلترها، قاب‌بندی و افکت‌های برداری روی عکس خودت انجام شده (خروجی SVG با کیفیت اصلی عکس). "
               "برای تغییر بعدی باز هم در حالت «عکس» بنویس؛ مثلاً «روشن‌ترش کن و متن بگذار».")
        return {
            "type": "image", "mime": "image/svg+xml", "ext": "svg", "data": svg, "prompt": prompt,
            "title": "ویرایش: " + prompt[:70], "summary": summary, "message": msg,
            "meta": {"raster": {"upload_id": (source or {}).get("upload_id"), "name": name, "mime": mime,
                                "width": W, "height": H},
                     "post": post_tmp, "width": W, "height": H, "seed": seed, "edited": True, "changes": labels},
        }
    raise CreativeError("منبع عکس برای ویرایش مشخص نیست.")


def generate_music(prompt: str, options: dict | None = None) -> dict:
    from . import musicgen
    return musicgen.generate_music(prompt, options or {})


def generate_video(prompt: str, options: dict | None = None) -> dict:
    from . import videogen
    return videogen.generate_video(prompt, options or {})


