"""HTTP server for Nava: static UI + JSON API + SSE streaming chat."""
from __future__ import annotations

import json
import mimetypes
import re
import threading
import time
import traceback
import urllib.parse
import uuid
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config, creative, filetools
from .engine import Engine, EngineError
from .store import Store, make_title

_MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".txt": "text/plain; charset=utf-8",
}


def est_tokens(text: str | None) -> int:
    """Rough token estimate (deliberately a little conservative for Persian text)."""
    return int(len(text or "") / 2.4) + 4


def build_prompt(history: list[dict], system_prompt: str, budget_tokens: int) -> list[dict]:
    """System prompt + as much recent history as fits into the token budget."""
    msgs: list[dict] = []
    used = 0
    if (system_prompt or "").strip():
        sys_msg = {"role": "system", "content": system_prompt.strip()}
        msgs.append(sys_msg)
        used += est_tokens(sys_msg["content"]) + 8

    chosen: list[dict] = []
    for m in reversed(history):
        content = m.get("content") or ""
        cost = est_tokens(content) + 8
        if chosen and used + cost > budget_tokens:
            break
        if not chosen and used + cost > budget_tokens:
            room_chars = max(160, int((budget_tokens - used - 12) * 2.4))
            content = content[:room_chars]
            cost = est_tokens(content) + 8
        chosen.append({"role": m["role"], "content": content})
        used += cost
    chosen.reverse()
    return msgs + chosen


def conv_summary(conv: dict) -> dict:
    out = {k: v for k, v in conv.items() if k != "messages"}
    out["message_count"] = conv.get("message_count", len(conv.get("messages", [])))
    return out


def access_info(device: dict | None, remote: bool, lan_enabled: bool) -> dict:
    """Capabilities of the caller: the host PC always has full access; LAN devices need grants.

    Every non-chat capability is a subset of chat: turning chat off (or blocking / not
    approving the device) revokes images, music, video, files and voice as well.
    """
    if not remote:
        return {
            "is_local": True,
            "status": "local",
            "lan_enabled": bool(lan_enabled),
            "can_chat": True,
            "can_voice": True,
            "can_image": True,
            "can_music": True,
            "can_video": True,
            "can_files": True,
            "device_id": None,
            "device_name": "این کامپیوتر",
            "device_ip": "127.0.0.1",
        }
    approved = bool(device and device.get("approved"))
    blocked = bool(device and device.get("blocked")) and not approved
    chat_allowed = approved and bool(device and device.get("chat_allowed"))
    caps = {}
    for cap in ("voice", "image", "music", "video", "files"):
        caps["can_" + cap] = bool(chat_allowed and device and device.get(cap + "_allowed"))
    if not lan_enabled:
        status = "lan_disabled"
    elif blocked:
        status = "blocked"
    elif not approved:
        status = "pending"
    elif not chat_allowed:
        status = "no_access"
    else:
        status = "allowed"
    out = {
        "is_local": False,
        "status": status,
        "lan_enabled": bool(lan_enabled),
        "can_chat": bool(chat_allowed),
        "device_id": (device or {}).get("id"),
        "device_name": (device or {}).get("name"),
        "device_ip": (device or {}).get("ip"),
    }
    out.update(caps)
    return out


class AppState:
    def __init__(self, disable_autoshutdown: bool = False):
        self.store = Store()
        self.engine = Engine()
        self.lock = threading.RLock()
        self.last_seen = time.time()
        self.bye_at: float | None = None
        self.seen_ui = False
        self.stopping = False
        self.shutdown_reason: str | None = None
        self.httpd: NavaHTTPServer | None = None
        self.disable_autoshutdown = disable_autoshutdown
        self.cancel_events: dict[str, threading.Event] = {}
        self.creative_lock = threading.Lock()  # one local image/music/clip job at a time (CPU-friendly)
        self.clients: dict[str, float] = {}  # client_id -> last heartbeat time
        self.remote_seen = False  # an allowed phone/laptop on the LAN has connected during this run
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        try:
            config.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
            config.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        try:
            self.store.cleanup_devices()
        except Exception:
            pass
        try:
            self.store.cleanup_uploads(keep_days=config.UPLOAD_KEEP_DAYS, keep_count=config.UPLOAD_KEEP_COUNT)
        except Exception:
            pass

        settings = self.store.get_settings()
        model = settings.get("model") or config.DEFAULT_MODEL
        if not self.engine.model_available(model):
            available = [k for k in config.MODELS if self.engine.model_available(k)]
            if available:
                model = available[0]
                self.store.update_settings({"model": model})
        self.engine.load_async(model)
        threading.Thread(target=self._monitor, name="nava-monitor", daemon=True).start()

    # ------------------------------------------------------------- lifecycle
    def _monitor(self) -> None:
        while True:
            time.sleep(1.0)
            try:
                now = time.time()
                with self.lock:
                    if self.stopping:
                        return
                    bye = self.bye_at
                    seen_ui = self.seen_ui
                    stopping = self.disable_autoshutdown
                    active = self.engine.active
                    engine_state = self.engine.state
                    remote_mode = self.remote_seen
                    if self.clients:
                        self.clients = {k: t for k, t in self.clients.items()
                                        if now - t <= max(60.0, config.CLIENT_TTL_SECONDS * 3)}
                if stopping:
                    continue
                # Once a phone/laptop on the LAN has connected, Parsa acts as a small home
                # server and stays up until an explicit shutdown (power button) or process exit.
                if remote_mode:
                    continue
                if bye is not None and now - bye >= config.BYE_GRACE_SECONDS \
                        and self.last_seen <= bye + 0.35 and active == 0:
                    self.request_shutdown("bye")
                    return
                if seen_ui and now - self.last_seen > config.IDLE_SHUTDOWN_SECONDS \
                        and active == 0 and engine_state != "loading":
                    self.request_shutdown("idle")
                    return
            except Exception:
                pass

    def request_shutdown(self, reason: str) -> None:
        with self.lock:
            if self.stopping:
                return
            self.stopping = True
            self.shutdown_reason = reason
        threading.Thread(target=self._do_shutdown, name="nava-shutdown", daemon=True).start()

    def _do_shutdown(self) -> None:
        try:
            self.engine.stop()
        except Exception:
            pass
        httpd = self.httpd
        if httpd is not None:
            try:
                httpd.shutdown()
            except Exception:
                pass

    def _touch(self) -> None:
        with self.lock:
            self.last_seen = time.time()
            self.bye_at = None


_CONV_RE = re.compile(r"^/api/conversations/([A-Za-z0-9_\-]+)$")
_DEVICE_RE = re.compile(r"^/api/devices/([A-Za-z0-9_\-]+)$")
_MEDIA_RE = re.compile(r"^/api/media/([A-Za-z0-9_\-]+)$")
_UPLOAD_RE = re.compile(r"^/api/uploads/([A-Za-z0-9_\-]+)$")
_KINDS = ("image", "music", "video")
_KIND_CAPS = {"image": "image", "music": "music", "video": "video"}
_KIND_LABELS = {"image": "ساخت و ویرایش عکس", "music": "ساخت آهنگ", "video": "ساخت کلیپ متحرک"}


class NavaHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Nava/1.0"
    sys_version = ""

    # --------------------------------------------------------------- plumbing
    @property
    def state(self) -> AppState:
        return self.server.state  # type: ignore[attr-defined]

    def _is_remote(self) -> bool:
        # Cloud edition: every visitor is a full-access client of the shared public instance
        # (Render's proxy connects from a private IP, and visitors come from the whole internet).
        if config.CLOUD:
            return False
        ip = (self.client_address[0] if self.client_address else "") or ""
        return not (ip.startswith("127.") or ip in ("::1", "::ffff:127.0.0.1", "localhost"))

    def _read_json_safe(self) -> dict:
        try:
            return self._read_json()
        except Exception:
            return {}

    def log_message(self, fmt, *args):  # noqa: A002
        return

    def _body_unread(self) -> bool:
        """True when this request carried a body that the handler never consumed.

        Reusing such a keep-alive connection would make the leftover bytes look like the
        next request line, so any response sent in that state must close the connection.
        """
        return bool(getattr(self, "_req_body_len", 0)) and not getattr(self, "_req_body_read", False)

    def _finish_headers_for_body(self) -> None:
        if self._body_unread():
            self.close_connection = True
            self.send_header("Connection", "close")

    def _send_json(self, obj: dict, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._finish_headers_for_body()
        if getattr(self, "_set_cookie_id", None):
            self.send_header(
                "Set-Cookie",
                f"{config.DEVICE_COOKIE}={self._set_cookie_id}; Path=/; Max-Age=31536000; SameSite=Lax; HttpOnly",
            )
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _error(self, message: str, status: int = 400, extra: dict | None = None) -> None:
        payload = {"error": message}
        if extra:
            payload.update(extra)
        self._send_json(payload, status)

    def _read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > 4 * 1024 * 1024:
            raise ValueError("request too large")
        raw = self.rfile.read(length)
        self._req_body_read = True
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise ValueError("invalid json") from exc
        return data if isinstance(data, dict) else {}

    def _query(self) -> dict:
        try:
            return urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        except Exception:
            return {}

    def _cap_allowed(self, cap: str) -> bool:
        """Host PC always may; LAN devices need the per-device grant (which itself needs chat)."""
        if not self._remote:
            return True
        a = self._access or {}
        return bool(a.get("can_" + cap))

    @staticmethod
    def _content_disposition(disp: str, filename: str) -> str:
        filename = " ".join(str(filename or "file").split()) or "file"
        ascii_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename) or "file"
        return f"{disp}; filename=\"{ascii_name}\"; filename*=UTF-8''{urllib.parse.quote(filename, safe='')}"

    def _send_bytes(self, data: bytes, ctype: str, status: int = 200, cache: str = "no-store",
                    extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self._finish_headers_for_body()
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _serve_static(self, url_path: str) -> None:
        rel = "index.html" if url_path in ("/", "/index.html") else url_path.lstrip("/")
        web_root = config.WEB_DIR.resolve()
        try:
            full = (web_root / rel).resolve()
        except Exception:
            self._error("not found", 404)
            return
        if not str(full).lower().startswith(str(web_root).lower()) or not full.is_file():
            # SPA-friendly fallback for unknown non-API GET paths (except asset-looking ones)
            if "." not in Path(rel).name:
                full = web_root / "index.html"
            else:
                self._error("not found", 404)
                return
        try:
            data = full.read_bytes()
        except Exception:
            self._error("not found", 404)
            return
        ctype = _MIME.get(full.suffix.lower()) or mimetypes.guess_type(str(full))[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if full.suffix.lower() in (".woff2", ".woff", ".svg", ".png", ".ico"):
            self.send_header("Cache-Control", "public, max-age=86400")
        else:
            self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    # ------------------------------------------------------------------ verbs
    def do_GET(self):  # noqa: N802
        self._dispatch("GET")

    def do_POST(self):  # noqa: N802
        self._dispatch("POST")

    def do_PUT(self):  # noqa: N802
        self._dispatch("PUT")

    def do_PATCH(self):  # noqa: N802
        self._dispatch("PATCH")

    def do_DELETE(self):  # noqa: N802
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(parsed.path)
        self._remote = self._is_remote()
        self._set_cookie_id = None
        self._device = None
        self._access = None
        self._req_body_read = False
        try:
            self._req_body_len = max(0, int(self.headers.get("Content-Length") or 0))
        except (TypeError, ValueError):
            self._req_body_len = 0
        if path not in ("/api/heartbeat", "/api/status", "/api/bye", "/api/ping"):
            self._log_request(method, path)
        state = self.state
        try:
            if path.startswith("/api/"):
                if self._remote and path not in ("/api/ping", "/api/bye"):
                    # LAN devices are identified, rate-limited by approval and checked per request.
                    if not self._remote_gate(path):
                        return
                elif not self._remote and path != "/api/bye":
                    # Any normal local API request cancels a pending goodbye (the desktop UI is still around).
                    state._touch()
                self._api(method, path)
            elif method == "GET":
                self._serve_static(path)
            else:
                self._error("not found", 404)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True
        except Exception as exc:  # noqa: BLE001
            self._log_error(exc)
            try:
                self._error("خطای داخلی سرور", 500)
            except Exception:
                pass

    def _log_request(self, method: str, path: str) -> None:
        """Lightweight request log (helps trace who loads/changes what on the LAN)."""
        try:
            config.DATA_DIR.mkdir(parents=True, exist_ok=True)
            logp = config.DATA_DIR / "requests.log"
            try:
                if logp.exists() and logp.stat().st_size > 300_000:
                    logp.write_text("", encoding="utf-8")
            except Exception:
                pass
            h = self.headers
            ua = (h.get("User-Agent") or "")[:220]
            ref = (h.get("Referer") or "")[:140]
            org = (h.get("Origin") or "")[:80]
            sf = f"{h.get('Sec-Fetch-Site', '')}/{h.get('Sec-Fetch-Mode', '')}/{h.get('Sec-Fetch-Dest', '')}"
            ip = self.client_address[0] if self.client_address else "?"
            with open(logp, "a", encoding="utf-8") as f:
                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {method} {path} ip={ip} "
                        f"ua={ua!r} ref={ref!r} org={org!r} sf={sf}\n")
        except Exception:
            pass

    def _log_error(self, exc: Exception) -> None:
        try:
            config.DATA_DIR.mkdir(parents=True, exist_ok=True)
            with open(config.DATA_DIR / "errors.log", "a", encoding="utf-8") as f:
                f.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] {self.command} {self.path}\n")
                f.write("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
        except Exception:
            pass

    # ---------------------------------------------------------- device access
    def _client_ip(self) -> str:
        return self.client_address[0] if self.client_address else "?"

    def _cookie(self, name: str) -> str | None:
        raw = self.headers.get("Cookie") or ""
        if not raw:
            return None
        try:
            jar = SimpleCookie()
            jar.load(raw)
        except Exception:
            return None
        morsel = jar.get(name)
        return morsel.value if morsel is not None else None

    def _resolve_device(self) -> dict:
        """Find the browser/device behind a LAN request and issue its identity cookie."""
        state = self.state
        store = state.store
        ip = self._client_ip()
        ua = (self.headers.get("User-Agent") or "")[:320]
        cookie_id = self._cookie(config.DEVICE_COOKIE)
        dev = store.get_device(cookie_id) if cookie_id else None
        if dev is None:
            # Fallback for browsers that block cookies: the same IP + browser stays one device.
            dev = store.find_device(ip, ua)
        if dev is None:
            dev = store.create_device(ip, ua)
        if dev["id"] != cookie_id:
            self._set_cookie_id = dev["id"]
        return dev

    def _remote_gate(self, path: str) -> bool:
        """Register/track a LAN device and decide whether this request may proceed."""
        state = self.state
        store = state.store
        settings = store.get_settings()
        lan_enabled = bool(settings.get("lan_enabled", True))
        if not lan_enabled:
            self._access = access_info(None, True, False)
            self._send_json({
                "error": "دسترسی دستگاه‌های وای‌فای از طرف میزبان خاموش است.",
                "code": "lan_disabled",
                "access": self._access,
            }, 403)
            return False
        dev = self._resolve_device()
        store.touch_device(dev["id"], ip=self._client_ip())
        access = access_info(dev, True, True)
        self._access = access
        self._device = dev
        if access["can_chat"]:
            with state.lock:
                state.remote_seen = True
            return True
        code = access["status"]
        if code == "pending":
            msg = "این دستگاه در انتظار تأیید میزبان است."
        elif code == "blocked":
            msg = "دسترسی این دستگاه توسط میزبان مسدود شده است."
        else:
            msg = "دسترسی هوش مصنوعی برای این دستگاه از طرف میزبان بسته شده است."
            code = "chat_disabled"
        self._send_json({"error": msg, "code": code, "access": access}, 403)
        return False

    def _public_device(self, d: dict, now: float) -> dict:
        a = access_info(d, True, True)
        return {
            "id": d["id"],
            "name": d["name"],
            "auto_name": d["auto_name"],
            "kind": d.get("kind") or "device",
            "browser": d.get("browser") or "",
            "ip": d.get("ip") or "",
            "approved": bool(d["approved"]),
            "blocked": bool(d["blocked"]),
            "chat_allowed": bool(d["chat_allowed"]),
            "voice_allowed": bool(d["voice_allowed"]),
            "image_allowed": bool(d.get("image_allowed")),
            "music_allowed": bool(d.get("music_allowed")),
            "video_allowed": bool(d.get("video_allowed")),
            "files_allowed": bool(d.get("files_allowed")),
            "status": a["status"],  # pending | blocked | allowed | no_access
            "can_chat": a["can_chat"],
            "can_voice": a["can_voice"],
            "can_image": a["can_image"],
            "can_music": a["can_music"],
            "can_video": a["can_video"],
            "can_files": a["can_files"],
            "online": (now - float(d.get("last_seen") or 0)) <= config.DEVICE_ONLINE_SECONDS,
            "created_at": d.get("created_at"),
            "last_seen": d.get("last_seen"),
        }

    def _devices_snapshot(self) -> dict:
        state = self.state
        store = state.store
        now = time.time()
        settings = store.get_settings()
        devices = [self._public_device(d, now) for d in store.list_devices()]
        order = {"pending": 0, "allowed": 1, "no_access": 1, "blocked": 2}
        devices.sort(key=lambda d: (order.get(d["status"], 3), 0 if d["online"] else 1, -(d["last_seen"] or 0)))
        counts = {
            "pending": sum(1 for d in devices if d["status"] == "pending"),
            "pending_online": sum(1 for d in devices if d["status"] == "pending" and d["online"]),
            "allowed": sum(1 for d in devices if d["status"] in ("allowed", "no_access")),
            "allowed_online": sum(1 for d in devices if d["status"] in ("allowed", "no_access") and d["online"]),
            "blocked": sum(1 for d in devices if d["status"] == "blocked"),
            "online": sum(1 for d in devices if d["online"]),
            "total": len(devices),
        }
        return {
            "lan_enabled": bool(settings.get("lan_enabled", True)),
            "lan_urls": config.lan_urls(),
            "devices": devices,
            "counts": counts,
            "now": now,
        }

    # -------------------------------------------------------------------- API
    def _api(self, method: str, path: str) -> None:
        state = self.state
        store = state.store
        remote = bool(getattr(self, "_remote", False))

        # ---- cloud edition: the shared public site has no host-only shutdown, LAN-device list
        # or "wipe everything" endpoint.
        if config.CLOUD and (
            path == "/api/shutdown"
            or path.startswith("/api/devices")
            or (path == "/api/conversations" and method == "DELETE")
        ):
            self._error("این قابلیت در نسخهٔ وب در دسترس نیست.", 403, {"code": "cloud_disabled"})
            return

        # ---- host-only operations: devices on the LAN may never change settings or permissions
        if remote and (
            path == "/api/settings"
            or path == "/api/models/switch"
            or path == "/api/shutdown"
            or path.startswith("/api/devices")
            or (path == "/api/conversations" and method == "DELETE")
        ):
            self._error("این عملیات فقط از روی کامپیوتر میزبان ممکن است.", 403, {"code": "admin_only"})
            return

        # ---- health / lifecycle
        if path == "/api/ping" and method == "GET":
            self._send_json({"ok": True, "app": config.APP_ID, "version": config.APP_VERSION, "name": config.APP_NAME})
            return
        if path == "/api/heartbeat" and method == "POST":
            body = self._read_json_safe()
            cid = str(body.get("client_id") or "").strip()[:64] or ("ip:" + self._client_ip())
            now = time.time()
            if remote:
                # Remote heartbeats never touch the host's auto-shutdown timers.
                self._send_json({"ok": True, "engine": state.engine.status(),
                                 "remote_mode": state.remote_seen, "access": self._access})
                return
            with state.lock:
                state.seen_ui = True
                state.bye_at = None
                state.clients[cid] = now
            pending_online = 0
            try:
                pending_online = sum(
                    1 for d in store.list_devices()
                    if not d["approved"] and not d["blocked"]
                    and (now - float(d.get("last_seen") or 0)) <= config.DEVICE_ONLINE_SECONDS
                )
            except Exception:
                pass
            self._send_json({"ok": True, "engine": state.engine.status(), "remote_mode": state.remote_seen,
                             "clients": len(state.clients), "pending_online": pending_online})
            return
        if path == "/api/bye" and method == "POST":
            body = self._read_json_safe()
            cid = str(body.get("client_id") or "").strip()[:64]
            if remote:
                if cid:
                    with state.lock:
                        state.clients.pop(cid, None)
                self._send_json({"ok": True, "remote_mode": state.remote_seen})
                return
            with state.lock:
                state.seen_ui = True
                if cid:
                    state.clients.pop(cid, None)
                # Only the local desktop window closing can arm auto-shutdown, and only while
                # Parsa runs in single-PC mode (no allowed remote device active in this session).
                if not state.remote_seen:
                    state.last_seen = time.time()
                    state.bye_at = state.last_seen
            self._send_json({"ok": True, "remote_mode": state.remote_seen})
            return
        if path == "/api/shutdown" and method == "POST":
            self._send_json({"ok": True})
            state.request_shutdown("api")
            return
        if path == "/api/status" and method == "GET":
            settings = store.get_settings()
            lan_enabled = True if config.CLOUD else bool(settings.get("lan_enabled", True))
            access = self._access if remote else access_info(None, False, lan_enabled)
            payload = {
                "ok": True,
                "app": config.APP_ID,
                "version": config.APP_VERSION,
                "name": config.APP_NAME,
                "cloud": config.CLOUD,
                "limits": {k: list(v) for k, v in config.SETTINGS_LIMITS.items()},
                "lan_enabled": lan_enabled,
                "lan_urls": config.lan_urls(),
                "remote_mode": state.remote_seen,
                "access": access,
                "engine": state.engine.status(),
                "models": state.engine.available_models(),
                "settings": settings,
                "conversations": store.conversation_count(),
            }
            if not remote and not config.CLOUD:
                try:
                    n = time.time()
                    payload["pending_online"] = sum(
                        1 for d in store.list_devices()
                        if not d["approved"] and not d["blocked"]
                        and (n - float(d.get("last_seen") or 0)) <= config.DEVICE_ONLINE_SECONDS
                    )
                except Exception:
                    payload["pending_online"] = 0
            self._send_json(payload)
            return

        # ---- generated media (SVG images/clips, WAV music)
        mm = _MEDIA_RE.match(path)
        if mm and method == "GET":
            a = store.get_artifact(mm.group(1))
            if not a:
                self._error("فایل رسانه پیدا نشد.", 404)
                return
            fname = Path(str(a.get("file") or "")).name
            fp = config.MEDIA_DIR / fname
            if not fname or not fp.is_file():
                self._error("فایل رسانه پیدا نشد.", 404)
                return
            try:
                data = fp.read_bytes()
            except Exception:
                self._error("خواندن فایل رسانه ممکن نشد.", 500)
                return
            pub = store.artifact_public(a)
            mime = str(a.get("mime") or "application/octet-stream")
            if mime.startswith("image/svg"):
                ctype = "image/svg+xml"
            elif mime.startswith("audio/"):
                ctype = "audio/wav" if "wav" in mime else mime
            else:
                ctype = mime
            dl = str((self._query().get("download") or [""])[0]).lower() in ("1", "true", "yes")
            extra = {
                "Content-Disposition": self._content_disposition("attachment" if dl else "inline", pub["download"]),
            }
            if ctype == "image/svg+xml":
                extra["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; img-src data:"
            self._send_bytes(data, ctype, 200, "private, max-age=86400", extra)
            return

        # ---- file / zip uploads (raw binary body, ?name=<filename>)
        if path == "/api/uploads" and method == "POST":
            if not self._cap_allowed("files"):
                self._error("دریافت و خواندن فایل و زیپ برای این دستگاه از طرف میزبان مجاز نشده است.", 403,
                            {"code": "files_denied", "cap": "files"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length <= 0:
                self._error("فایلی ارسال نشده است.", 400, {"code": "empty_upload"})
                return
            if length > config.MAX_UPLOAD_BYTES:
                self.close_connection = True
                self._error("حجم فایل بیشتر از حد مجاز (۱۲ مگابایت) است.", 413, {"code": "too_large"})
                return
            raw = self.rfile.read(length)
            if len(raw) != length:
                self._error("دریافت فایل کامل نشد؛ دوباره تلاش کن.", 400, {"code": "short_read"})
                return
            self._req_body_read = True
            q = self._query()
            orig_name = (q.get("name") or ["file"])[0]
            try:
                processed = filetools.process_upload(orig_name, raw)
            except filetools.FileError as exc:
                self._error(str(exc), 400, {"code": "bad_upload"})
                return
            except Exception as exc:  # noqa: BLE001
                self._log_error(exc)
                self._error("فایل قابل پردازش نیست یا آسیب‌دیده است.", 400, {"code": "bad_upload"})
                return
            uid = "up_" + uuid.uuid4().hex[:12]
            stored = f"{uid}{processed.get('ext') or '.bin'}"
            try:
                config.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
                target = config.UPLOADS_DIR / stored
                part = config.UPLOADS_DIR / (stored + ".part")
                part.write_bytes(raw)
                part.replace(target)
            except Exception as exc:  # noqa: BLE001
                self._log_error(exc)
                self._error("ذخیرهٔ فایل روی کامپیوتر ممکن نشد.", 500)
                return
            try:
                up = store.add_upload(uid, processed["name"], processed["kind"], processed.get("mime") or "application/octet-stream",
                                      int(processed.get("size") or len(raw)), stored, processed.get("text") or "",
                                      processed.get("summary") or "")
                store.cleanup_uploads(keep_days=config.UPLOAD_KEEP_DAYS, keep_count=config.UPLOAD_KEEP_COUNT)
            except Exception:
                try:
                    target.unlink(missing_ok=True)
                except Exception:
                    pass
                raise
            info = processed.get("info") if isinstance(processed.get("info"), dict) else {}
            self._send_json({"ok": True, "upload": {
                "id": up["id"], "name": up["name"], "kind": up["kind"], "mime": up["mime"],
                "size": up["size"], "summary": up["summary"], "created_at": up["created_at"],
                "is_image": up["kind"] == "image", "info": info,
                "url": f"/api/uploads/{up['id']}",
            }}, 201)
            return

        um = _UPLOAD_RE.match(path)
        if um and method == "GET":
            if not self._cap_allowed("files"):
                self._error("دریافت و خواندن فایل و زیپ برای این دستگاه از طرف میزبان مجاز نشده است.", 403,
                            {"code": "files_denied", "cap": "files"})
                return
            up = store.get_upload(um.group(1))
            if not up:
                self._error("فایل پیوست پیدا نشد.", 404)
                return
            fname = Path(str(up.get("file") or "")).name
            fp = config.UPLOADS_DIR / fname
            if not fname or not fp.is_file():
                self._error("فایل پیوست پیدا نشد.", 404)
                return
            try:
                data = fp.read_bytes()
            except Exception:
                self._error("خواندن فایل پیوست ممکن نشد.", 500)
                return
            sniffed = filetools.sniff_image_mime(data)
            if sniffed in ("image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"):
                self._send_bytes(data, sniffed, 200, "private, max-age=86400", {
                    "Content-Disposition": self._content_disposition("inline", up["name"]),
                    "Content-Security-Policy": "default-src 'none'",
                })
            else:
                self._send_bytes(data, "application/octet-stream", 200, "private, max-age=3600", {
                    "Content-Disposition": self._content_disposition("attachment", up["name"]),
                    "Content-Security-Policy": "default-src 'none'",
                })
            return

        # ---- LAN device management (host PC only; guarded above)
        if path == "/api/devices" and method == "GET":
            self._send_json(self._devices_snapshot())
            return
        if path == "/api/devices/policy" and method == "POST":
            body = self._read_json()
            if "lan_enabled" not in body:
                self._error("وضعیت دسترسی شبکه مشخص نشده است.", 400)
                return
            raw = body.get("lan_enabled")
            enabled = raw if isinstance(raw, bool) else str(raw).strip().lower() in ("1", "true", "on", "yes")
            store.update_settings({"lan_enabled": enabled})
            if not enabled:
                with state.lock:
                    # With Wi-Fi sharing off, Parsa returns to normal single-PC auto-shutdown.
                    state.remote_seen = False
            self._send_json({"ok": True, **self._devices_snapshot()})
            return
        dm = _DEVICE_RE.match(path)
        if dm:
            dev_id = dm.group(1)
            if method == "PATCH":
                body = self._read_json()
                try:
                    dev = store.apply_device_action(
                        dev_id, body.get("action"), value=body.get("value"), name=body.get("name"),
                    )
                except ValueError as exc:
                    msg = ("برای فعال کردن این قابلیت، اول دسترسی چت باید روشن باشد."
                           if str(exc) == "chat_required" else "درخواست نامعتبر است.")
                    self._error(msg, 400, {"code": str(exc)})
                    return
                if not dev:
                    self._error("دستگاه پیدا نشد.", 404)
                    return
                snap = self._devices_snapshot()
                snap["ok"] = True
                snap["device"] = self._public_device(dev, time.time())
                self._send_json(snap)
                return
            if method == "DELETE":
                if not store.delete_device(dev_id):
                    self._error("دستگاه پیدا نشد.", 404)
                    return
                self._send_json({"ok": True, **self._devices_snapshot()})
                return

        # ---- settings
        if path == "/api/settings":
            if method == "GET":
                self._send_json({"settings": store.get_settings(), "engine": state.engine.status()})
                return
            if method == "PUT":
                body = self._read_json()
                patch = body.get("settings") if isinstance(body.get("settings"), dict) else body
                patch = {k: v for k, v in patch.items() if k in config.DEFAULT_SETTINGS}
                if "model" in patch:
                    model = str(patch["model"])
                    if model not in config.MODELS or not state.engine.model_available(model):
                        patch.pop("model", None)
                settings = store.update_settings(patch)
                if "model" in patch and (patch["model"] != state.engine.model_key or state.engine.state == "error"):
                    state.engine.load_async(settings["model"])
                self._send_json({"settings": settings, "engine": state.engine.status()})
                return

        # ---- model switching
        if path == "/api/models/switch" and method == "POST":
            body = self._read_json()
            model = str(body.get("model") or "")
            if model not in config.MODELS:
                self._error("مدل نامعتبر است.", 400)
                return
            if not state.engine.model_available(model):
                self._error("فایل این مدل هنوز روی سیستم دانلود نشده است.", 409)
                return
            if state.engine.active > 0:
                self._error("تا وقتی پاسخ در حال تولید است نمی‌توان مدل را عوض کرد.", 409)
                return
            store.update_settings({"model": model})
            if model != state.engine.model_key or state.engine.state != "ready":
                state.engine.load_async(model)
            self._send_json({"ok": True, "engine": state.engine.status(), "settings": store.get_settings()})
            return

        # ---- conversations
        if path == "/api/conversations":
            if method == "GET":
                self._send_json({"conversations": store.list_conversations()})
                return
            if method == "POST":
                body = self._read_json()
                title = str(body.get("title") or "گفتگوی جدید").strip()[:80] or "گفتگوی جدید"
                conv = store.create_conversation(title=title, model=state.engine.model_key)
                conv["message_count"] = 0
                self._send_json({"conversation": conv}, 201)
                return
            if method == "DELETE":
                # Keep a restorable snapshot before wiping all conversations.
                try:
                    store.backup("before-clear-all")
                except Exception:
                    pass
                store.delete_all_conversations()
                self._send_json({"ok": True})
                return

        m = _CONV_RE.match(path)
        if m:
            cid = m.group(1)
            if method == "GET":
                conv = store.get_conversation(cid)
                if not conv:
                    self._error("گفتگو پیدا نشد.", 404)
                    return
                self._send_json({"conversation": conv})
                return
            if method == "PATCH":
                body = self._read_json()
                title = str(body.get("title") or "").strip()
                if not title:
                    self._error("عنوان نمی‌تواند خالی باشد.", 400)
                    return
                res = store.rename_conversation(cid, title)
                if not res:
                    self._error("گفتگو پیدا نشد.", 404)
                    return
                self._send_json({"ok": True, "conversation": res})
                return
            if method == "DELETE":
                ok = store.delete_conversation(cid)
                if not ok:
                    self._error("گفتگو پیدا نشد.", 404)
                    return
                self._send_json({"ok": True, "id": cid})
                return

        # ---- stop an in-flight generation (cooperative; the SSE stream answers with done/stopped)
        if path == "/api/stop" and method == "POST":
            try:
                body = self._read_json()
            except ValueError:
                body = {}
            cid = str(body.get("conversation_id") or "")
            with state.lock:
                evt = state.cancel_events.get(cid) if cid else None
                if evt is None and state.cancel_events:
                    evt = list(state.cancel_events.values())[-1]
            if evt is not None:
                evt.set()
                self._send_json({"ok": True, "stopping": True})
            else:
                self._send_json({"ok": True, "stopping": False})
            return

        # ---- local creative tools (vector image + edits, WAV music, animated SVG clip)
        if path == "/api/create" and method == "POST":
            self._create()
            return

        # ---- chat (SSE)
        if path == "/api/chat" and method == "POST":
            self._chat()
            return

        self._error("not found", 404)

    # ---------------------------------------------------------------- creative
    @staticmethod
    def _attach_meta(up: dict) -> dict:
        """Small attachment descriptor stored on a message (full text stays in uploads)."""
        return {
            "id": up["id"],
            "name": up.get("name") or "فایل",
            "kind": up.get("kind") or "other",
            "summary": up.get("summary") or "",
            "size": int(up.get("size") or 0),
        }

    @staticmethod
    def _read_upload_bytes(up: dict) -> bytes | None:
        fname = Path(str(up.get("file") or "")).name
        if not fname or str(up.get("file") or "") != fname:
            return None
        fp = config.UPLOADS_DIR / fname
        try:
            return fp.read_bytes() if fp.is_file() else None
        except Exception:
            return None

    def _create(self) -> None:
        state = self.state
        store = state.store
        try:
            body = self._read_json()
        except ValueError:
            self._error("درخواست نامعتبر است.", 400, {"code": "bad_request"})
            return
        kind = str(body.get("kind") or "").strip().lower()
        if kind not in _KINDS:
            self._error("نوع خروجی نامعتبر است.", 400, {"code": "bad_kind"})
            return
        cap = _KIND_CAPS[kind]
        if not self._cap_allowed(cap):
            self._error(f"{_KIND_LABELS[kind]} برای این دستگاه از طرف میزبان مجاز نشده است.", 403,
                        {"code": "cap_denied", "cap": cap})
            return
        prompt = " ".join(str(body.get("prompt") or "").split())
        if len(prompt) > 700:
            prompt = prompt[:700].rstrip()
        if not prompt:
            self._error("اول توصیف یا دستور را بنویس.", 400, {"code": "empty_prompt"})
            return
        options = body.get("options") if isinstance(body.get("options"), dict) else {}
        edit_of = str(body.get("edit_of") or "").strip()
        upload_id = str(body.get("upload_id") or "").strip()
        if kind != "image" and (edit_of or upload_id):
            self._error("ویرایش فقط برای عکس ممکن است.", 400, {"code": "edit_not_supported"})
            return

        cid = str(body.get("conversation_id") or "").strip() or None
        if cid and not store.get_conversation(cid):
            self._error("گفتگو پیدا نشد.", 404)
            return

        # Resolve the edit source BEFORE generating or creating any rows.
        source: dict | None = None
        attach: dict | None = None
        if kind == "image" and edit_of:
            art = store.get_artifact(edit_of)
            if not art or art.get("kind") != "image":
                self._error("عکس مرجع برای ویرایش پیدا نشد.", 404, {"code": "edit_not_found"})
                return
            meta = art.get("meta") if isinstance(art.get("meta"), dict) else {}
            raster = meta.get("raster")
            if isinstance(raster, dict):
                uid = str(raster.get("upload_id") or "")
                up = store.get_upload(uid) if uid else None
                raw = self._read_upload_bytes(up) if up else None
                if not up or raw is None:
                    self._error("فایل اصلی این عکس دیگر در دسترس نیست؛ یک عکس تازه بساز یا دوباره پیوستش کن.",
                                409, {"code": "source_missing"})
                    return
                source = {
                    "type": "upload", "data": raw, "mime": up.get("mime") or "",
                    "name": up.get("name") or "عکس", "upload_id": up["id"],
                    "post": meta.get("post") if isinstance(meta.get("post"), dict) else {},
                }
                attach = self._attach_meta(up)
            else:
                spec = meta.get("spec")
                if not isinstance(spec, dict) or not spec.get("scene"):
                    self._error("این عکس برای ویرایش قابل استفاده نیست؛ یک عکس تازه بساز.", 400,
                                {"code": "not_editable"})
                    return
                source = {"type": "artifact", "spec": spec}
        elif kind == "image" and upload_id:
            up = store.get_upload(upload_id)
            raw = self._read_upload_bytes(up) if up else None
            if not up or raw is None:
                self._error("عکس پیوست پیدا نشد؛ دوباره پیوستش کن.", 404, {"code": "upload_not_found"})
                return
            mime = filetools.sniff_image_mime(raw) or ""
            if not mime.startswith("image/"):
                self._error("فایل پیوست‌شده عکس نیست؛ فقط PNG، JPG، WebP، GIF یا BMP قابل ویرایش است.", 400,
                            {"code": "not_image"})
                return
            source = {"type": "upload", "data": raw, "mime": mime, "name": up.get("name") or "عکس",
                      "upload_id": up["id"], "post": {}}
            attach = self._attach_meta(up)

        try:
            with state.creative_lock:
                if kind == "image":
                    result = creative.edit_image(prompt, source, options) if source is not None \
                        else creative.generate_image(prompt, options)
                elif kind == "music":
                    result = creative.generate_music(prompt, options)
                else:
                    result = creative.generate_video(prompt, options)
        except creative.CreativeError as exc:
            self._error(str(exc), 400, {"code": "creative_error"})
            return

        data = result.get("data")
        raw_bytes = bytes(data) if isinstance(data, (bytes, bytearray)) else str(data or "").encode("utf-8")
        ext = re.sub(r"[^a-z0-9]", "", str(result.get("ext") or "bin").lower()) or "bin"
        aid = "art_" + uuid.uuid4().hex[:12]
        stored = f"{aid}.{ext}"
        try:
            config.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
            target = config.MEDIA_DIR / stored
            part = config.MEDIA_DIR / (stored + ".part")
            part.write_bytes(raw_bytes)
            part.replace(target)
        except Exception as exc:  # noqa: BLE001
            self._log_error(exc)
            self._error("ذخیرهٔ خروجی روی کامپیوتر ممکن نشد.", 500)
            return

        if kind == "image" and source is not None:
            user_text = "ویرایش عکس: " + prompt
        elif kind == "music":
            user_text = "آهنگ بساز: " + prompt
        elif kind == "video":
            user_text = "کلیپ بساز: " + prompt
        else:
            user_text = prompt
        kind_out = str(result.get("type") or kind)
        try:
            if not cid:
                prefix = {"image": "عکس: ", "music": "آهنگ: ", "video": "کلیپ: "}.get(kind, "")
                conv = store.create_conversation(title=make_title(prefix + prompt), model=None)
                cid = conv["id"]
            user_msg = store.add_message(cid, "user", user_text[:2000], attachments=[attach] if attach else None)
            assistant_id = "msg_" + uuid.uuid4().hex[:12]
            msg = store.add_message(cid, "assistant", str(result.get("message") or ""), mid=assistant_id)
            art = store.add_artifact(aid, cid, assistant_id, kind_out,
                                     str(result.get("mime") or "application/octet-stream"),
                                     stored, prompt, result.get("meta") or {})
            pub = store.artifact_public(art)
            msg["artifacts"] = [pub]
            store.touch_conversation(cid)
            conv_full = store.get_conversation(cid) or {}
        except Exception:
            try:
                target.unlink(missing_ok=True)
            except Exception:
                pass
            raise
        self._send_json({
            "ok": True, "conversation_id": cid, "conversation": conv_summary(conv_full),
            "user_message": user_msg, "message": msg, "artifact": pub,
        }, 201)

    # ------------------------------------------------------------------- chat
    def _sse_start(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def _sse_send(self, obj: dict) -> None:
        chunk = ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8")
        self.wfile.write(chunk)
        self.wfile.flush()

    def _chat(self) -> None:
        state = self.state
        store = state.store
        engine = state.engine
        try:
            body = self._read_json()
        except ValueError:
            self._error("درخواست نامعتبر است.", 400)
            return

        # Voice-driven chats need the per-device voice grant (the host PC always has it).
        if self._remote and body.get("voice") and not (self._access and self._access.get("can_voice")):
            self._error("گفتگوی صوتی برای این دستگاه مجاز نیست.", 403, {"code": "voice_denied"})
            return

        # File attachments (text/sheets/slides/PDF/ZIP/images) need the per-device files grant.
        raw_ids = body.get("attachment_ids")
        attachment_ids: list[str] = []
        if isinstance(raw_ids, list):
            for item in raw_ids:
                uid = str(item or "").strip() if isinstance(item, str) else ""
                if uid and uid not in attachment_ids:
                    attachment_ids.append(uid)
        attachment_ids = attachment_ids[:8]
        if attachment_ids and self._remote and not self._cap_allowed("files"):
            self._error("دریافت و خواندن فایل و پیوست‌ها برای این دستگاه از طرف میزبان مجاز نشده است.", 403,
                        {"code": "files_denied", "cap": "files"})
            return

        if engine.status()["state"] != "ready":
            self._error("مدل هنوز آماده نیست؛ چند لحظه صبر کن.", 503, {"engine": engine.status()})
            return

        settings = store.get_settings()
        regenerate = bool(body.get("regenerate"))
        cid = str(body.get("conversation_id") or "").strip() or None
        thinking = bool(body.get("thinking", settings.get("thinking", False)))
        engine_key = engine.model_key

        user_msg = None
        if regenerate:
            if not cid:
                self._error("شناسهٔ گفتگو لازم است.", 400)
                return
            if not store.get_conversation(cid):
                self._error("گفتگو پیدا نشد.", 404)
                return
            if store.pop_last_assistant(cid) is None:
                self._error("پیامی برای تولید دوباره وجود ندارد.", 400)
                return
        else:
            content = str(body.get("content") or "").strip()
            attachments: list[dict] = []
            if attachment_ids:
                for uid in attachment_ids:
                    up = store.get_upload(uid)
                    if up:
                        attachments.append(self._attach_meta(up))
                if not attachments:
                    self._error("فایل پیوست پیدا نشد؛ دوباره پیوستش کن.", 400, {"code": "attachment_missing"})
                    return
            if not content and attachments:
                content = "فایل‌های پیوست را بررسی و خلاصه کن."
            if not content:
                self._error("متن پیام خالی است.", 400)
                return
            if len(content) > 12000:
                content = content[:12000]
            if cid:
                if not store.get_conversation(cid):
                    self._error("گفتگو پیدا نشد.", 404)
                    return
            else:
                conv = store.create_conversation(title=make_title(content), model=engine_key)
                cid = conv["id"]
            user_msg = store.add_message(cid, "user", content, attachments=attachments or None)

        history = store.history_for_model(cid)
        max_tokens = int(settings["max_tokens"])
        if thinking:
            max_tokens = min(3072, max(2048, max_tokens))
        budget = max(512, config.CONTEXT_SIZE - max_tokens - 192)
        prompt = build_prompt(history, settings.get("system_prompt", ""), budget)
        if not prompt or not any(m["role"] != "system" for m in prompt):
            self._error("پیامی برای ارسال وجود ندارد.", 400)
            return

        assistant_id = "msg_" + uuid.uuid4().hex[:12]
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        usage: dict = {}
        started = time.time()
        first_token_at: float | None = None
        saved = False
        gen = None
        interrupted = False
        stopped_by_user = False
        cancel_evt = threading.Event()
        with state.lock:
            prev_evt = state.cancel_events.get(cid)
            if prev_evt is not None:
                prev_evt.set()
            state.cancel_events[cid] = cancel_evt

        def save_assistant(stopped: bool) -> dict | None:
            nonlocal saved
            if saved:
                return None
            content_text = "".join(content_parts)
            reasoning_text = "".join(reasoning_parts)
            if not content_text and not reasoning_text:
                return None
            end = time.time()
            gen_seconds = max(end - (first_token_at or started), 0.05)
            comp_tokens = int(usage.get("completion_tokens") or 0)
            if comp_tokens <= 0:
                comp_tokens = max(1, est_tokens(content_text) + est_tokens(reasoning_text) - 8)
            stats = {
                "completion_tokens": comp_tokens,
                "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                "tps": round(comp_tokens / gen_seconds, 1),
                "total_ms": int((end - started) * 1000),
                "first_token_ms": int(((first_token_at or end) - started) * 1000),
                "thinking": thinking,
                "stopped": stopped,
            }
            saved = True
            msg = store.add_message(
                cid, "assistant", content_text, reasoning=reasoning_text or None,
                model=engine_key, stats=stats, mid=assistant_id,
            )
            engine.last_tps = stats["tps"]
            return msg

        def send_done(msg: dict, stopped_flag: bool) -> None:
            store.touch_conversation(cid, engine_key)
            conv = store.get_conversation(cid) or {"id": cid}
            payload = {
                "t": "done",
                "message": msg,
                "stats": msg.get("stats"),
                "conversation": conv_summary(conv),
            }
            if stopped_flag:
                payload["stopped"] = True
            self._sse_send(payload)

        try:
            self._sse_start()
            self._sse_send({
                "t": "meta",
                "conversation_id": cid,
                "user_message": user_msg,
                "assistant_id": assistant_id,
                "model": engine_key,
                "thinking": thinking,
            })
            gen = engine.stream_chat(
                prompt, thinking=thinking,
                temperature=float(settings.get("temperature", 0.7)),
                max_tokens=max_tokens,
            )
            for ev in gen:
                if cancel_evt.is_set():
                    stopped_by_user = True
                    break
                t = ev["t"]
                if t == "content":
                    if first_token_at is None:
                        first_token_at = time.time()
                    content_parts.append(ev["d"])
                    self._sse_send({"t": "content", "d": ev["d"]})
                elif t == "reasoning":
                    if first_token_at is None:
                        first_token_at = time.time()
                    reasoning_parts.append(ev["d"])
                    self._sse_send({"t": "reasoning", "d": ev["d"]})
                elif t == "usage":
                    usage = ev.get("usage") or {}

            if stopped_by_user:
                # Closing the generator (in finally) aborts the llama-server request immediately.
                msg = save_assistant(stopped=True)
                try:
                    if msg is not None:
                        send_done(msg, True)
                    else:
                        self._sse_send({"t": "stopped"})
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                return

            msg = save_assistant(stopped=False)
            if msg is None:
                self._sse_send({"t": "error", "message": "پاسخی از مدل دریافت نشد. دوباره تلاش کن."})
                return
            send_done(msg, False)
        except EngineError as exc:
            save_assistant(stopped=True)
            try:
                self._sse_send({"t": "error", "message": str(exc)})
            except Exception:
                pass
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            interrupted = True
        finally:
            with state.lock:
                if state.cancel_events.get(cid) is cancel_evt:
                    state.cancel_events.pop(cid, None)
            if gen is not None:
                try:
                    gen.close()
                except Exception:
                    pass
            if interrupted or not saved:
                save_assistant(stopped=True)


class NavaHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, addr, handler, state: AppState):
        self.state = state
        super().__init__(addr, handler)


def create_server(state: AppState | None = None) -> tuple[NavaHTTPServer, AppState]:
    state = state or AppState()
    httpd = NavaHTTPServer((config.BIND_HOST, config.APP_PORT), NavaHandler, state)
    state.httpd = httpd
    return httpd, state
