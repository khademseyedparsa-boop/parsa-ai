"""Parsa AI — configuration and shared constants (internal package: nava)."""
from __future__ import annotations

import os
import socket
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = BASE_DIR / "web"
_data_env = os.environ.get("NAVA_DATA_DIR", "").strip()
DATA_DIR = Path(_data_env).expanduser().resolve() if _data_env else (BASE_DIR / "data")
MODELS_DIR = BASE_DIR / "models"
RUNTIME_DIR = BASE_DIR / "runtime" / "llama"
DB_PATH = DATA_DIR / "nava.db"

APP_NAME = "پارسا"
APP_ID = "nava-ai"
APP_VERSION = "1.3.0"
# Cloud mode (render.yaml sets NAVA_CLOUD=1): public web edition with no LAN approval gate,
# no auto-shutdown and a smaller model that fits a free 512 MB hosting instance.
CLOUD = os.environ.get("NAVA_CLOUD", "").strip().lower() in ("1", "true", "yes", "on")

# Files cloud_build.py fetches when building the Docker image for Render.
# Qwen2.5-0.5B-Instruct (Q3_K_S ≈ 323 MiB) is the safest fit for Render's free 512 MB instance:
# its tiny KV cache (2 KV heads ≈ 24 MiB at 2048 context) leaves headroom for llama-server + Python.
# (Qwen3-0.6B was rejected: 8 KV heads need ≈ 224 MiB cache at 2048 context and would OOM.)
CLOUD_MODEL_FILE = os.environ.get("NAVA_CLOUD_MODEL_FILE") or "Qwen2.5-0.5B-Instruct-Q3_K_S.gguf"
CLOUD_MODEL_URL = "https://huggingface.co/bartowski/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/" + CLOUD_MODEL_FILE
CLOUD_LLAMA_TAG = "b13733"
CLOUD_LLAMA_URL = (
    f"https://github.com/ggml-org/llama.cpp/releases/download/{CLOUD_LLAMA_TAG}/"
    f"llama-{CLOUD_LLAMA_TAG}-bin-ubuntu-x64.tar.gz"
)


def _resolve_port() -> int:
    raw = os.environ.get("NAVA_PORT")
    if not raw and CLOUD:
        raw = os.environ.get("PORT")
    try:
        return int(raw) if raw else 8765
    except ValueError:
        return 8765


# Local (this PC) address used by the app window and the launcher health-check.
APP_HOST = "127.0.0.1"
APP_PORT = _resolve_port()
APP_URL = f"http://{APP_HOST}:{APP_PORT}"
# Address the web server listens on. 0.0.0.0 = reachable from other devices on the same Wi-Fi/LAN.
BIND_HOST = os.environ.get("NAVA_BIND", "0.0.0.0")

LLAMA_HOST = "127.0.0.1"
LLAMA_PORT = int(os.environ.get("NAVA_LLAMA_PORT", "8766"))
LLAMA_BASE = f"http://{LLAMA_HOST}:{LLAMA_PORT}"

# Context window requested from llama-server (tokens). Cloud free instances use a smaller window.
try:
    CONTEXT_SIZE = int(os.environ.get("NAVA_CONTEXT") or (2048 if CLOUD else 8192))
except ValueError:
    CONTEXT_SIZE = 2048 if CLOUD else 8192

# Threads used for generation / prompt processing.
# Default uses all available CPU threads for maximum speed; override with NAVA_THREADS
# (e.g. set NAVA_THREADS=4 if you want to keep the machine quieter).
def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


_CPU_COUNT = os.cpu_count() or 4
CPU_THREADS = max(1, min(_CPU_COUNT, _env_int("NAVA_THREADS", 2 if CLOUD else min(6, _CPU_COUNT))))

# Idle safety-net: if the UI disappears without saying goodbye, shut down after this many seconds.
IDLE_SHUTDOWN_SECONDS = 180
# Grace period after the UI window is closed (allows instant re-open / page reload).
BYE_GRACE_SECONDS = 8
# A connected phone/laptop heartbeat is considered "alive" for this many seconds.
CLIENT_TTL_SECONDS = 20
# A device seen by the server within this window is shown as "online" in settings.
DEVICE_ONLINE_SECONDS = 15
# Cookie that identifies a browser/device on the LAN.
DEVICE_COOKIE = "nava_device"

# ---------------------------------------------------------------------------
# Local creative toolbox + file/zip reading (all offline, stdlib only)
# ---------------------------------------------------------------------------
UPLOADS_DIR = DATA_DIR / "uploads"
MEDIA_DIR = DATA_DIR / "media"
MAX_UPLOAD_BYTES = 12 * 1024 * 1024
# Zip reading is done in memory with hard limits (zip-bomb protection).
MAX_ZIP_ENTRIES = 250
MAX_ZIP_ENTRY_BYTES = 6 * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = 24 * 1024 * 1024
# Maximum extracted characters fed to the language model per attachment set.
MAX_EXTRACT_CHARS = 16000
UPLOAD_KEEP_DAYS = 14
UPLOAD_KEEP_COUNT = 240
# Capability names (persisted as "<cap>_allowed" on devices).
DEVICE_CAPS = ("chat", "voice", "image", "music", "video", "files")
# Device actions that toggle one capability on/off.
CAP_ACTIONS = {
    "set_chat": "chat_allowed",
    "set_voice": "voice_allowed",
    "set_image": "image_allowed",
    "set_music": "music_allowed",
    "set_video": "video_allowed",
    "set_files": "files_allowed",
}
CAP_LABELS = {
    "voice": "گفتگوی صوتی",
    "image": "تولید و ویرایش عکس",
    "music": "ساخت آهنگ",
    "video": "ساخت فیلم",
    "files": "دریافت و خواندن فایل و زیپ",
}


def _is_private_ip(ip: str) -> bool:
    try:
        parts = [int(p) for p in ip.split(".")]
    except Exception:
        return False
    if len(parts) != 4 or any(p < 0 or p > 255 for p in parts):
        return False
    a, b = parts[0], parts[1]
    return a == 10 or (a == 172 and 16 <= b <= 31) or (a == 192 and b == 168)


def lan_ips() -> list[str]:
    """Best-effort list of this PC's LAN IPv4 addresses (private ranges first)."""
    found: list[str] = []

    def add(ip: str | None) -> None:
        if not ip:
            return
        ip = ip.strip()
        if ip.startswith("127.") or ip.startswith("169.254.") or ip == "0.0.0.0":
            return
        if ip not in found:
            found.append(ip)

    # Primary outbound interface (no packet is actually sent for UDP connect).
    for target in (("192.168.1.1", 80), ("10.255.255.255", 1), ("8.8.8.8", 80), ("1.1.1.1", 80)):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.settimeout(0.15)
            s.connect(target)
            add(s.getsockname()[0])
        except Exception:
            pass
        finally:
            try:
                s.close()
            except Exception:
                pass
    # All IPv4 addresses registered for this host name.
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            add(info[4][0])
    except Exception:
        pass
    # Deduplicate while keeping order; private LAN addresses first.
    ordered = [ip for ip in found if _is_private_ip(ip)] + [ip for ip in found if not _is_private_ip(ip)]
    return ordered


def lan_urls() -> list[str]:
    """URLs other devices on the same network can open in their browser."""
    if CLOUD or BIND_HOST in ("127.0.0.1", "localhost", "::1"):
        return []
    return [f"http://{ip}:{APP_PORT}" for ip in lan_ips()]


# ---------------------------------------------------------------------------
# Model catalog (files live in ./models)
# ---------------------------------------------------------------------------
MODELS: dict[str, dict] = {
    "qwen08b": {
        "id": "qwen08b",
        "file": "Qwen3.5-0.8B-Q4_K_M.gguf",
        "name": "پارسا سبک",
        "family": "Qwen3.5 · 0.8B",
        "size": "۵۰۸ مگابایت",
        "speed": "خیلی سریع",
        "desc": "سبک و سریع؛ مناسب گفتگوهای روزمره، ایده‌پردازی و پرسش‌های کوتاه",
        "badge": "آماده",
        "accent": "#8b5cf6",
    },
    "qwen2b": {
        "id": "qwen2b",
        "file": "Qwen3.5-2B-Q4_K_M.gguf",
        "name": "پارسا تندرو",
        "family": "Qwen3.5 · 2B",
        "size": "۱.۲ گیگابایت",
        "speed": "سریع",
        "desc": "باهوش‌تر برای توضیح مفاهیم، نوشتن متن و کدنویسی‌های ساده",
        "badge": "قوی‌تر",
        "accent": "#22d3ee",
    },
}
DEFAULT_MODEL = "qwen08b"

if CLOUD:
    # Render free instances have 512 MB RAM, so the local 0.8B model does not fit there.
    # The web edition uses Qwen2.5-0.5B-Instruct (Q3_K_S, ~323 MiB) which cloud_build.py downloads.
    MODELS = {
        "qwen08b": {
            "id": "qwen08b",
            "file": CLOUD_MODEL_FILE,
            "name": "پارسا ابری",
            "family": "Qwen2.5 · 0.5B",
            "size": "۳۲۳ مگابایت",
            "speed": "سبک برای وب",
            "desc": "نسخهٔ وب و سبک پارسا؛ مدل کوچک Qwen2.5 برای اجرا روی سرور رایگان (بدون نیاز به نصب)",
            "badge": "وب",
            "accent": "#8b5cf6",
        },
    }
    DEFAULT_MODEL = "qwen08b"

DEFAULT_SYSTEM_PROMPT = (
    "تو «پارسا» هستی؛ یک دستیار هوشمند، صمیمی و دقیق که به‌صورت آفلاین روی سیستم کاربر اجرا می‌شود. "
    "همیشه به زبان خود کاربر (معمولاً فارسی) پاسخ بده. "
    "پاسخ‌ها را روشن، ساختاریافته و مفید بنویس و برای توضیحات فنی در صورت نیاز از قالب‌بندی مارک‌داون و کد استفاده کن. "
    "بی‌جهت طولانی ننویس و اگر چیزی را نمی‌دانی صادقانه بگو."
)

if CLOUD:
    # Render's free instance has a 0.1 CPU quota: shorter answers keep the site usable.
    DEFAULT_SYSTEM_PROMPT = DEFAULT_SYSTEM_PROMPT.replace(
        "که به‌صورت آفلاین روی سیستم کاربر اجرا می‌شود",
        "که به‌صورت آنلاین روی وب اجرا می‌شود",
    )

DEFAULT_SETTINGS: dict = {
    "theme": "dark",
    "font_size": 15,
    "temperature": 0.7,
    "max_tokens": 512 if CLOUD else 1536,
    "system_prompt": DEFAULT_SYSTEM_PROMPT,
    "model": DEFAULT_MODEL,
    "thinking": False,
    # Master switch for phones/laptops on the same Wi-Fi/LAN.
    "lan_enabled": True,
}

# Validation ranges for settings coming from the UI.
SETTINGS_LIMITS = {
    "font_size": (12, 20),
    "temperature": (0.0, 1.5),
    "max_tokens": (256, 1024 if CLOUD else 3072),
}
