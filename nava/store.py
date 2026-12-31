"""SQLite persistence for Nava: conversations, messages and settings."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import config

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    model TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    reasoning TEXT,
    model TEXT,
    created_at REAL NOT NULL,
    stats TEXT,
    attachments TEXT
);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, created_at);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    custom_name TEXT,
    kind TEXT NOT NULL DEFAULT 'device',
    browser TEXT NOT NULL DEFAULT '',
    ip TEXT NOT NULL DEFAULT '',
    ua TEXT NOT NULL DEFAULT '',
    approved INTEGER NOT NULL DEFAULT 0,
    blocked INTEGER NOT NULL DEFAULT 0,
    chat_allowed INTEGER NOT NULL DEFAULT 0,
    voice_allowed INTEGER NOT NULL DEFAULT 0,
    image_allowed INTEGER NOT NULL DEFAULT 0,
    music_allowed INTEGER NOT NULL DEFAULT 0,
    video_allowed INTEGER NOT NULL DEFAULT 0,
    files_allowed INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    last_seen REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_devices_last_seen ON devices(last_seen);
CREATE TABLE IF NOT EXISTS uploads (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'other',
    mime TEXT NOT NULL DEFAULT 'application/octet-stream',
    size INTEGER NOT NULL DEFAULT 0,
    file TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    mime TEXT NOT NULL,
    file TEXT NOT NULL,
    prompt TEXT NOT NULL DEFAULT '',
    meta TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_artifacts_msg ON artifacts(message_id);
CREATE INDEX IF NOT EXISTS idx_artifacts_conv ON artifacts(conversation_id, created_at);
"""

# Columns added after v1.2 (older databases get them via ALTER TABLE on startup).
_MIGRATIONS = {
    "messages": {"attachments": "TEXT"},
    "devices": {
        "image_allowed": "INTEGER NOT NULL DEFAULT 0",
        "music_allowed": "INTEGER NOT NULL DEFAULT 0",
        "video_allowed": "INTEGER NOT NULL DEFAULT 0",
        "files_allowed": "INTEGER NOT NULL DEFAULT 0",
    },
}

_BOOL_DEVICE_FIELDS = (
    "approved", "blocked", "chat_allowed", "voice_allowed",
    "image_allowed", "music_allowed", "video_allowed", "files_allowed",
)

# Extractable text of an upload kept in the model prompt is capped here.
_HISTORY_ATTACH_CHARS = 14000


def describe_ua(ua: str) -> tuple[str, str, str]:
    """Turn a browser User-Agent into (kind, browser, Persian display name)."""
    ua = str(ua or "")
    u = ua.lower()
    if "iphone" in u or "ipod" in u:
        kind, kind_fa = "phone", "گوشی آیفون"
    elif "ipad" in u:
        kind, kind_fa = "tablet", "آیپد"
    elif "android" in u and "mobile" in u:
        kind, kind_fa = "phone", "گوشی اندروید"
    elif "android" in u:
        kind, kind_fa = "tablet", "تبلت اندروید"
    elif "windows" in u:
        kind, kind_fa = "computer", "کامپیوتر ویندوز"
    elif "macintosh" in u or "mac os x" in u:
        kind, kind_fa = "computer", "مک"
    elif "linux" in u:
        kind, kind_fa = "computer", "لینوکس"
    else:
        kind, kind_fa = "device", "دستگاه"

    if "edg/" in u or "edga/" in u or "edgios/" in u:
        browser = "Edge"
    elif "samsungbrowser" in u:
        browser = "Samsung Internet"
    elif "firefox" in u or "fxios" in u:
        browser = "Firefox"
    elif "crios" in u or "chrome" in u or "chromium" in u:
        browser = "Chrome"
    elif "safari" in u:
        browser = "Safari"
    elif "python" in u or "curl" in u:
        browser = ""
    else:
        browser = ""

    name = f"{kind_fa} · {browser}" if browser else kind_fa
    return kind, browser, name


def _now() -> float:
    return time.time()


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def make_title(text: str, limit: int = 46) -> str:
    """Build a short, clean conversation title from the first user message."""
    t = " ".join((text or "").split())
    # Strip the most common markdown markers so titles look tidy.
    for ch in ("#", "*", "`", "_", ">", "|"):
        t = t.replace(ch, "")
    t = t.strip()
    if not t:
        return "گفتگوی جدید"
    if len(t) > limit:
        t = t[: limit - 1].rstrip() + "…"
    return t


class Store:
    def __init__(self, db_path=None):
        self.db_path = str(db_path or config.DB_PATH)
        self._lock = threading.RLock()
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        with self._connect() as con:
            con.executescript(_SCHEMA)
            self._migrate(con)

    @staticmethod
    def _migrate(con: sqlite3.Connection) -> None:
        for table, cols in _MIGRATIONS.items():
            have = {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}
            for col, decl in cols.items():
                if col not in have:
                    try:
                        con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
                    except sqlite3.OperationalError:
                        pass  # added concurrently by another connection
        con.commit()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=20)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("PRAGMA journal_mode = WAL")
        return con

    # ------------------------------------------------------------------ backups
    def backup(self, tag: str = "backup", keep: int = 8) -> str:
        """Consistent snapshot of the database (taken before destructive actions)."""
        bdir = config.DATA_DIR / "backups"
        bdir.mkdir(parents=True, exist_ok=True)
        dest = bdir / f"nava-{time.strftime('%Y%m%d-%H%M%S')}-{tag}.db"
        with self._lock:
            src = self._connect()
            try:
                dst = sqlite3.connect(str(dest))
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            finally:
                src.close()
        files = sorted(bdir.glob("nava-*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[keep:]:
            try:
                old.unlink()
            except Exception:
                pass
        return str(dest)

    # ------------------------------------------------------------------ settings
    def get_settings(self) -> dict:
        stored: dict[str, Any] = {}
        with self._connect() as con:
            for row in con.execute("SELECT key, value FROM settings"):
                try:
                    stored[row["key"]] = json.loads(row["value"])
                except Exception:
                    pass
        merged = dict(config.DEFAULT_SETTINGS)
        for key, value in stored.items():
            if key in merged:
                merged[key] = value
        merged["model"] = self._sanitize_model(merged.get("model"))
        return merged

    def update_settings(self, patch: dict) -> dict:
        current = self.get_settings()
        for key, value in (patch or {}).items():
            if key not in config.DEFAULT_SETTINGS:
                continue
            if key in config.SETTINGS_LIMITS:
                lo, hi = config.SETTINGS_LIMITS[key]
                try:
                    value = int(value) if key in ("font_size", "max_tokens") else float(value)
                except (TypeError, ValueError):
                    continue
                value = max(lo, min(hi, value))
            elif key == "theme":
                value = value if value in ("dark", "light") else current["theme"]
            elif key in ("thinking", "lan_enabled"):
                value = bool(value)
            elif key == "model":
                value = self._sanitize_model(value)
            elif key == "system_prompt":
                value = str(value if value is not None else "")[:6000]
            current[key] = value
        with self._lock, self._connect() as con:
            for key, value in current.items():
                con.execute(
                    "INSERT INTO settings(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, json.dumps(value, ensure_ascii=False)),
                )
            con.commit()
        return current

    @staticmethod
    def _sanitize_model(value: Any) -> str:
        value = str(value or "")
        return value if value in config.MODELS else config.DEFAULT_MODEL

    # ------------------------------------------------------------------ devices
    @staticmethod
    def _device_dict(row) -> dict | None:
        if not row:
            return None
        d = dict(row)
        for k in _BOOL_DEVICE_FIELDS:
            d[k] = bool(d.get(k, 0))
        auto = (d.get("name") or "").strip() or "دستگاه"
        custom = (d.get("custom_name") or "").strip()
        d["auto_name"] = auto
        d["name"] = custom or auto
        d.pop("custom_name", None)
        return d

    def list_devices(self) -> list[dict]:
        with self._connect() as con:
            rows = con.execute("SELECT * FROM devices ORDER BY last_seen DESC").fetchall()
        return [d for d in (self._device_dict(r) for r in rows) if d]

    def get_device(self, dev_id: str) -> dict | None:
        with self._connect() as con:
            row = con.execute("SELECT * FROM devices WHERE id = ?", (dev_id,)).fetchone()
        return self._device_dict(row)

    def find_device(self, ip: str, ua: str) -> dict | None:
        with self._connect() as con:
            row = con.execute(
                "SELECT * FROM devices WHERE ip = ? AND ua = ? ORDER BY last_seen DESC LIMIT 1",
                (ip or "", ua or ""),
            ).fetchone()
        return self._device_dict(row)

    def create_device(self, ip: str, ua: str) -> dict:
        now = _now()
        dev_id = _new_id("dev")
        kind, browser, auto = describe_ua(ua)
        with self._lock, self._connect() as con:
            con.execute(
                "INSERT INTO devices(id, name, custom_name, kind, browser, ip, ua, approved, blocked, "
                "chat_allowed, voice_allowed, image_allowed, music_allowed, video_allowed, files_allowed, "
                "created_at, last_seen) VALUES(?,?,?,?,?,?,?,0,0,0,0,0,0,0,0,?,?)",
                (dev_id, auto, None, kind, browser, ip or "", (ua or "")[:320], now, now),
            )
            con.commit()
        return self.get_device(dev_id) or {
            "id": dev_id, "name": auto, "auto_name": auto, "kind": kind, "browser": browser,
            "ip": ip or "", "ua": (ua or "")[:320], "approved": False, "blocked": False,
            "chat_allowed": False, "voice_allowed": False, "image_allowed": False,
            "music_allowed": False, "video_allowed": False, "files_allowed": False,
            "created_at": now, "last_seen": now,
        }

    def touch_device(self, dev_id: str, ip: str | None = None) -> None:
        with self._lock, self._connect() as con:
            if ip:
                con.execute("UPDATE devices SET last_seen = ?, ip = ? WHERE id = ?", (_now(), ip, dev_id))
            else:
                con.execute("UPDATE devices SET last_seen = ? WHERE id = ?", (_now(), dev_id))
            con.commit()

    def update_device(self, dev_id: str, fields: dict) -> dict | None:
        allowed = set(_BOOL_DEVICE_FIELDS) | {"custom_name"}
        sets, vals = [], []
        for k, v in (fields or {}).items():
            if k not in allowed:
                continue
            if k in _BOOL_DEVICE_FIELDS:
                v = 1 if v else 0
            sets.append(f"{k} = ?")
            vals.append(v)
        if not sets:
            return self.get_device(dev_id)
        vals.append(dev_id)
        with self._lock, self._connect() as con:
            cur = con.execute(f"UPDATE devices SET {', '.join(sets)} WHERE id = ?", vals)
            con.commit()
            if cur.rowcount == 0:
                return None
        return self.get_device(dev_id)

    @staticmethod
    def _as_bool(value) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return value != 0
        return str(value if value is not None else "").strip().lower() in ("1", "true", "on", "yes")

    @staticmethod
    def _no_caps() -> dict:
        return {"chat_allowed": 0, "voice_allowed": 0, "image_allowed": 0,
                "music_allowed": 0, "video_allowed": 0, "files_allowed": 0}

    def apply_device_action(self, dev_id: str, action: str, value=None, name=None) -> dict | None:
        d = self.get_device(dev_id)
        if not d:
            return None
        action = str(action or "")
        if action == "approve":
            # Approving grants chat only; voice and all creative/file tools start off.
            return self.update_device(dev_id, {"approved": 1, "blocked": 0, **self._no_caps(), "chat_allowed": 1})
        if action == "block":
            return self.update_device(dev_id, {"approved": 0, "blocked": 1, **self._no_caps()})
        if action == "set_chat":
            if self._as_bool(value):
                return self.update_device(dev_id, {"approved": 1, "blocked": 0, "chat_allowed": 1})
            # Turning chat off also turns off voice and every other capability.
            return self.update_device(dev_id, self._no_caps())
        if action in config.CAP_ACTIONS and action != "set_chat":
            field = config.CAP_ACTIONS[action]
            if self._as_bool(value):
                if not (d["approved"] and d["chat_allowed"]):
                    raise ValueError("chat_required")
                return self.update_device(dev_id, {field: 1})
            return self.update_device(dev_id, {field: 0})
        if action == "rename":
            nm = " ".join(str(name or "").split())[:40]
            # A name equal to the automatic one simply resets the custom name.
            return self.update_device(dev_id, {"custom_name": None if (not nm or nm == d["auto_name"]) else nm})
        raise ValueError("unknown_action")

    def delete_device(self, dev_id: str) -> bool:
        with self._lock, self._connect() as con:
            cur = con.execute("DELETE FROM devices WHERE id = ?", (dev_id,))
            con.commit()
            return cur.rowcount > 0

    def cleanup_devices(self, pending_days: float = 7.0, max_total: int = 120) -> None:
        """Drop stale unapproved devices and keep the device table bounded."""
        now = _now()
        with self._lock, self._connect() as con:
            con.execute(
                "DELETE FROM devices WHERE approved = 0 AND blocked = 0 AND last_seen < ?",
                (now - pending_days * 86400.0,),
            )
            rows = con.execute(
                "SELECT id FROM devices ORDER BY (approved = 1) DESC, last_seen DESC LIMIT -1 OFFSET ?",
                (max_total,),
            ).fetchall()
            for r in rows:
                con.execute("DELETE FROM devices WHERE id = ?", (r["id"],))
            con.commit()

    # ------------------------------------------------------------- conversations
    def list_conversations(self) -> list[dict]:
        with self._connect() as con:
            rows = con.execute(
                """
                SELECT c.id, c.title, c.model, c.created_at, c.updated_at,
                       (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count,
                       (SELECT m.content FROM messages m WHERE m.conversation_id = c.id
                         ORDER BY m.created_at DESC, m.rowid DESC LIMIT 1) AS preview
                FROM conversations c
                ORDER BY c.updated_at DESC
                """
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["preview"] = " ".join((d.get("preview") or "").split())[:90]
            out.append(d)
        return out

    def create_conversation(self, title: str = "گفتگوی جدید", model: str | None = None) -> dict:
        now = _now()
        cid = _new_id("conv")
        with self._lock, self._connect() as con:
            con.execute(
                "INSERT INTO conversations(id, title, model, created_at, updated_at) VALUES(?,?,?,?,?)",
                (cid, title or "گفتگوی جدید", model, now, now),
            )
            con.commit()
        return {"id": cid, "title": title or "گفتگوی جدید", "model": model,
                "created_at": now, "updated_at": now, "message_count": 0}

    def get_conversation(self, cid: str) -> dict | None:
        with self._connect() as con:
            row = con.execute("SELECT * FROM conversations WHERE id = ?", (cid,)).fetchone()
            if not row:
                return None
            conv = dict(row)
            msgs = con.execute(
                "SELECT * FROM messages WHERE conversation_id = ? ORDER BY created_at ASC, rowid ASC",
                (cid,),
            ).fetchall()
            art_rows = con.execute(
                "SELECT * FROM artifacts WHERE conversation_id = ? ORDER BY created_at ASC, rowid ASC",
                (cid,),
            ).fetchall()
        by_msg: dict[str, list[dict]] = {}
        for a in art_rows:
            ad = self._artifact_dict(a)
            by_msg.setdefault(ad["message_id"], []).append(ad)
        out_msgs = []
        for m in msgs:
            d = dict(m)
            try:
                d["stats"] = json.loads(d["stats"]) if d.get("stats") else None
            except Exception:
                d["stats"] = None
            try:
                d["attachments"] = json.loads(d.get("attachments")) if d.get("attachments") else []
            except Exception:
                d["attachments"] = []
            if not isinstance(d["attachments"], list):
                d["attachments"] = []
            d["artifacts"] = [self._artifact_public(a) for a in by_msg.get(d["id"], [])]
            out_msgs.append(d)
        conv["messages"] = out_msgs
        conv["message_count"] = len(out_msgs)
        return conv

    def rename_conversation(self, cid: str, title: str) -> dict | None:
        title = " ".join((title or "").split())[:80] or "گفتگوی جدید"
        with self._lock, self._connect() as con:
            cur = con.execute(
                "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                (title, _now(), cid),
            )
            con.commit()
            if cur.rowcount == 0:
                return None
        return {"id": cid, "title": title}

    def touch_conversation(self, cid: str, model: str | None = None) -> None:
        with self._lock, self._connect() as con:
            if model:
                con.execute(
                    "UPDATE conversations SET updated_at = ?, model = ? WHERE id = ?",
                    (_now(), model, cid),
                )
            else:
                con.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (_now(), cid))
            con.commit()

    @staticmethod
    def _media_unlink(files) -> None:
        for f in files or []:
            try:
                p = config.MEDIA_DIR / Path(str(f or "")).name
                if str(f or "") and p.is_file():
                    p.unlink()
            except Exception:
                pass

    def delete_conversation(self, cid: str) -> bool:
        with self._lock, self._connect() as con:
            files = [r["file"] for r in con.execute(
                "SELECT file FROM artifacts WHERE conversation_id = ?", (cid,)).fetchall()]
            cur = con.execute("DELETE FROM conversations WHERE id = ?", (cid,))
            con.commit()
            ok = cur.rowcount > 0
        self._media_unlink(files)
        return ok

    def delete_all_conversations(self) -> None:
        with self._lock, self._connect() as con:
            files = [r["file"] for r in con.execute("SELECT file FROM artifacts").fetchall()]
            con.execute("DELETE FROM artifacts")
            con.execute("DELETE FROM messages")
            con.execute("DELETE FROM conversations")
            con.commit()
        self._media_unlink(files)

    # ------------------------------------------------------------------- messages
    def add_message(self, cid: str, role: str, content: str, reasoning: str | None = None,
                    model: str | None = None, stats: dict | None = None, mid: str | None = None,
                    attachments: list[dict] | None = None) -> dict:
        mid = mid or _new_id("msg")
        now = _now()
        attach = list(attachments or [])
        with self._lock, self._connect() as con:
            con.execute(
                "INSERT INTO messages(id, conversation_id, role, content, reasoning, model, created_at, stats, attachments) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (mid, cid, role, content or "", reasoning, model, now,
                 json.dumps(stats, ensure_ascii=False) if stats else None,
                 json.dumps(attach, ensure_ascii=False) if attach else None),
            )
            con.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, cid))
            con.commit()
        return {"id": mid, "conversation_id": cid, "role": role, "content": content or "",
                "reasoning": reasoning, "model": model, "created_at": now, "stats": stats,
                "attachments": attach, "artifacts": []}

    def delete_message(self, cid: str, mid: str) -> bool:
        with self._lock, self._connect() as con:
            files = [r["file"] for r in con.execute(
                "SELECT file FROM artifacts WHERE message_id = ?", (mid,)).fetchall()]
            cur = con.execute("DELETE FROM messages WHERE id = ? AND conversation_id = ?", (mid, cid))
            con.commit()
            ok = cur.rowcount > 0
        self._media_unlink(files)
        return ok

    def pop_last_assistant(self, cid: str) -> dict | None:
        """Remove and return the most recent assistant message (used by regenerate)."""
        with self._lock, self._connect() as con:
            row = con.execute(
                "SELECT * FROM messages WHERE conversation_id = ? AND role = 'assistant' "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (cid,),
            ).fetchone()
            if not row:
                return None
            last = con.execute(
                "SELECT id, role FROM messages WHERE conversation_id = ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (cid,),
            ).fetchone()
            if not last or last["id"] != row["id"]:
                return None
            files = [r["file"] for r in con.execute(
                "SELECT file FROM artifacts WHERE message_id = ?", (row["id"],)).fetchall()]
            con.execute("DELETE FROM messages WHERE id = ?", (row["id"],))
            con.commit()
        self._media_unlink(files)
        return dict(row)

    def history_for_model(self, cid: str) -> list[dict]:
        """Chat history in OpenAI format. Reasoning text is deliberately not sent back.

        Extracted text of attached files/zips is embedded next to its user message so the
        local model can answer questions about it (also in later turns of the same chat).
        """
        conv = self.get_conversation(cid)
        if not conv:
            return []
        # Collect attachment texts newest-first within a global character budget.
        attach_cache: dict[str, str] = {}
        budget = _HISTORY_ATTACH_CHARS
        blocks: dict[str, str] = {}
        for m in reversed(conv["messages"]):
            if m.get("role") != "user" or not m.get("attachments"):
                continue
            parts = []
            for a in m["attachments"]:
                uid = str((a or {}).get("id") or "")
                if not uid:
                    continue
                if uid not in attach_cache:
                    up = self.get_upload(uid)
                    attach_cache[uid] = (up or {}).get("text") or ""
                text = attach_cache[uid].strip()
                name = a.get("name") or "فایل"
                if not text:
                    # No extractable text (e.g. a photo): still tell the model something was attached.
                    if a.get("kind") == "image":
                        note = (f"[پیوست تصویری: {name} — {a.get('summary') or 'تصویر'}. "
                                "تو مدل متنی هستی و محتوای تصویر را نمی‌بینی؛ فقط برای ویرایش در حالت «عکس» استفاده می‌شود.]")
                    else:
                        note = f"[پیوست: {name} — {a.get('summary') or 'بدون متن قابل استخراج'}]"
                    parts.append(note)
                    continue
                if budget <= 0:
                    continue
                chunk = text[: min(len(text), budget)]
                budget -= len(chunk)
                parts.append(f"--- محتوای پیوست: {name} ---\n{chunk}\n--- پایان پیوست ---")
            if parts:
                blocks[m["id"]] = "\n\n".join(parts)
        out = []
        for m in conv["messages"]:
            if m["role"] in ("user", "assistant") and (m.get("content") or "").strip():
                content = m["content"]
                extra = blocks.get(m["id"])
                if extra:
                    content = f"{content}\n\n{extra}"
                out.append({"role": m["role"], "content": content})
        return out

    def conversation_has_attachments(self, cid: str) -> bool:
        with self._connect() as con:
            row = con.execute(
                "SELECT 1 FROM messages WHERE conversation_id = ? AND attachments IS NOT NULL "
                "AND attachments != '' AND attachments != '[]' LIMIT 1",
                (cid,),
            ).fetchone()
        return bool(row)

    # -------------------------------------------------------------------- uploads
    @staticmethod
    def _upload_dict(row) -> dict | None:
        return dict(row) if row else None

    def add_upload(self, uid: str, name: str, kind: str, mime: str, size: int, file: str,
                   text: str, summary: str) -> dict:
        now = _now()
        with self._lock, self._connect() as con:
            con.execute(
                "INSERT INTO uploads(id, name, kind, mime, size, file, text, summary, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (uid, name, kind, mime, int(size), file, text or "", summary or "", now),
            )
            con.commit()
        return {"id": uid, "name": name, "kind": kind, "mime": mime, "size": int(size),
                "file": file, "text": text or "", "summary": summary or "", "created_at": now}

    def get_upload(self, uid: str) -> dict | None:
        with self._connect() as con:
            row = con.execute("SELECT * FROM uploads WHERE id = ?", (uid,)).fetchone()
        return self._upload_dict(row)

    def cleanup_uploads(self, keep_days: float = 14.0, keep_count: int = 240) -> None:
        """Remove old uploads (rows + stored files) so the data folder stays small."""
        now = _now()
        doomed: list[dict] = []
        with self._lock, self._connect() as con:
            # Uploads still referenced by an edited image artifact are kept so it can be re-edited.
            protected: set[str] = set()
            try:
                for r in con.execute("SELECT meta FROM artifacts WHERE meta LIKE '%upload_id%'").fetchall():
                    try:
                        m = json.loads(r["meta"] or "{}")
                        uid = ((m.get("raster") or {}) if isinstance(m, dict) else {}).get("upload_id")
                        if uid:
                            protected.add(str(uid))
                    except Exception:
                        pass
            except Exception:
                pass
            old = con.execute(
                "SELECT id, file FROM uploads WHERE created_at < ?",
                (now - keep_days * 86400.0,),
            ).fetchall()
            doomed.extend(dict(r) for r in old if r["id"] not in protected)
            rows = con.execute(
                "SELECT id, file FROM uploads ORDER BY created_at DESC",
            ).fetchall()
            extra = [dict(r) for r in rows[int(keep_count):] if r["id"] not in protected]
            doomed.extend(extra)
            if doomed:
                ids = list({d["id"] for d in doomed})
                con.execute(
                    f"DELETE FROM uploads WHERE id IN ({','.join('?' * len(ids))})", ids,
                )
                con.commit()
        for d in doomed:
            try:
                p = config.UPLOADS_DIR / str(d.get("file") or "")
                if p.is_file():
                    p.unlink()
            except Exception:
                pass

    # ------------------------------------------------------------------ artifacts
    @staticmethod
    def _artifact_dict(row) -> dict | None:
        if not row:
            return None
        d = dict(row)
        try:
            d["meta"] = json.loads(d.get("meta")) if d.get("meta") else {}
        except Exception:
            d["meta"] = {}
        if not isinstance(d["meta"], dict):
            d["meta"] = {}
        return d

    @staticmethod
    def _artifact_public(a: dict) -> dict:
        meta = a.get("meta") or {}
        kind = a.get("kind") or "image"
        mime = a.get("mime") or ""
        ext = {"image/svg+xml": "svg", "image/svg": "svg", "audio/wav": "wav", "audio/x-wav": "wav"}.get(mime, "bin")
        stem = {"image": "parsa-image", "music": "parsa-music", "video": "parsa-video"}.get(kind, "parsa")
        return {
            "id": a["id"],
            "kind": kind,
            "mime": mime,
            "url": f"/api/media/{a['id']}",
            "prompt": a.get("prompt") or "",
            "title": " ".join(str(a.get("prompt") or "").split())[:80],
            "download": f"{stem}-{str(a['id'])[-4:]}.{ext}",
            "meta": meta,
            "created_at": a.get("created_at"),
            "message_id": a.get("message_id"),
            "conversation_id": a.get("conversation_id"),
        }

    def add_artifact(self, aid: str, conversation_id: str, message_id: str, kind: str, mime: str,
                     file: str, prompt: str, meta: dict | None = None) -> dict:
        now = _now()
        with self._lock, self._connect() as con:
            con.execute(
                "INSERT INTO artifacts(id, conversation_id, message_id, kind, mime, file, prompt, meta, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (aid, conversation_id, message_id, kind, mime, file, prompt or "",
                 json.dumps(meta or {}, ensure_ascii=False), now),
            )
            con.commit()
            row = con.execute("SELECT * FROM artifacts WHERE id = ?", (aid,)).fetchone()
        return self._artifact_dict(row) or {}

    def get_artifact(self, aid: str) -> dict | None:
        with self._connect() as con:
            row = con.execute("SELECT * FROM artifacts WHERE id = ?", (aid,)).fetchone()
        return self._artifact_dict(row)

    def get_artifact_public(self, aid: str) -> dict | None:
        a = self.get_artifact(aid)
        return self._artifact_public(a) if a else None

    def artifact_public(self, a: dict) -> dict:
        return self._artifact_public(a)

    def last_image_artifact(self, cid: str) -> dict | None:
        with self._connect() as con:
            row = con.execute(
                "SELECT * FROM artifacts WHERE conversation_id = ? AND kind = 'image' "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (cid,),
            ).fetchone()
        return self._artifact_dict(row)

    def conversation_count(self) -> int:
        with self._connect() as con:
            return int(con.execute("SELECT COUNT(*) FROM conversations").fetchone()[0])
