#!/usr/bin/env python3
"""Parsa AI launcher.

Starts the local web server + the llama.cpp model engine and opens the UI in a
frameless app window (Edge/Chrome ``--app`` mode). Re-running the launcher
simply focuses/opens another window on the already running instance.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

# Make Persian text safe on Windows consoles.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass

from nava import config  # noqa: E402
from nava.server import AppState, create_server  # noqa: E402


def _show_error(title: str, message: str) -> None:
    print(f"{title}: {message}", flush=True)
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)
    except Exception:
        pass


def ping_existing() -> bool:
    try:
        with urllib.request.urlopen(config.APP_URL + "/api/ping", timeout=1.5) as r:
            data = json.loads(r.read().decode("utf-8"))
            return bool(data.get("ok")) and data.get("app") == config.APP_ID
    except Exception:
        return False


def _browser_candidates() -> list[str]:
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local = os.environ.get("LOCALAPPDATA", "")
    # Edge first: its built-in online voices give much better Persian speech (TTS/STT).
    paths = [
        os.path.join(pf86, "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(pf, "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(local, "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(pf, "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(pf86, "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(local, "Google", "Chrome", "Application", "chrome.exe"),
    ]
    return [p for p in paths if os.path.isfile(p)]


def _screen_size() -> tuple[int, int]:
    try:
        import ctypes
        user32 = ctypes.windll.user32
        return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
    except Exception:
        return 1440, 900


def open_app_window(url: str) -> None:
    """Open the UI in a chromeless desktop-like window (falls back to default browser)."""
    sw, sh = _screen_size()
    width = max(980, min(1460, sw - 48))
    height = max(640, min(960, sh - 64))
    x = max(0, (sw - width) // 2)
    y = max(0, (sh - height) // 2 - 10)

    candidates = _browser_candidates()
    if os.name == "nt" and candidates:
        browser = candidates[0]
        args = [
            browser,
            f"--app={url}",
            f"--window-size={width},{height}",
            f"--window-position={x},{y}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=Translate,msEdgeSplitScreen",
            "--disable-session-crashed-bubble",
        ]
        try:
            subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except Exception:
            pass
    try:
        webbrowser.open(url, new=1)
    except Exception:
        _show_error(config.APP_NAME, f"مرورگر پیدا نشد. لطفاً این آدرس را دستی باز کن:\n{url}")


def _bind_with_retry(state: AppState, attempts: int = 8):
    last_exc: Exception | None = None
    for _ in range(attempts):
        try:
            return create_server(state)
        except OSError as exc:
            last_exc = exc
            time.sleep(0.6)
            if not config.CLOUD and ping_existing():
                return None, state
    raise last_exc  # type: ignore[misc]


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    no_browser = "--no-browser" in argv or os.environ.get("NAVA_NO_BROWSER") == "1" or config.CLOUD

    if not config.CLOUD and ping_existing():
        if not no_browser:
            open_app_window(config.APP_URL)
        return 0

    try:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        # Cloud mode is a long-running public web service: never auto-shut down.
        state = AppState(disable_autoshutdown=config.CLOUD)
        httpd, state = _bind_with_retry(state)
    except Exception as exc:  # noqa: BLE001
        _show_error(config.APP_NAME, f"راه‌اندازی برنامه ممکن نشد:\n{exc}")
        return 1

    if httpd is None:
        # Another instance came up while we were retrying.
        if not no_browser:
            open_app_window(config.APP_URL)
        return 0

    serve_thread = threading.Thread(
        target=httpd.serve_forever, kwargs={"poll_interval": 0.25},
        name="nava-http", daemon=True,
    )
    serve_thread.start()
    print(f"[{config.APP_NAME}] running at {config.APP_URL}", flush=True)
    if config.CLOUD:
        print(f"[{config.APP_NAME}] cloud mode on port {config.APP_PORT} (model: {config.DEFAULT_MODEL})", flush=True)
    for lan_url in config.lan_urls():
        print(f"[{config.APP_NAME}] on this Wi-Fi/LAN: {lan_url}", flush=True)

    # Render stops services with SIGTERM; shut the model down cleanly in cloud mode.
    if config.CLOUD:
        def _handle_stop(signum, _frame):
            state.request_shutdown("signal")
        for sig in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGINT", None)):
            if sig is None:
                continue
            try:
                signal.signal(sig, _handle_stop)
            except Exception:
                pass

    if not no_browser:
        open_app_window(config.APP_URL)

    try:
        while not state.stopping:
            time.sleep(0.3)
    except KeyboardInterrupt:
        state.request_shutdown("ctrl-c")

    # Wait briefly for the shutdown worker to stop the model engine.
    deadline = time.time() + 8
    while time.time() < deadline and state.engine.proc is not None and state.engine.proc.poll() is None:
        time.sleep(0.15)
    try:
        state.engine.stop()
    except Exception:
        pass
    try:
        httpd.server_close()
    except Exception:
        pass
    print(f"[{config.APP_NAME}] stopped ({state.shutdown_reason or 'exit'})", flush=True)
    return 0


if __name__ == "__main__":
    # pythonw.exe has no console; avoid traceback dialogs from unhandled daemon noise.
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as _exc:  # noqa: BLE001
        try:
            with open(config.DATA_DIR / "errors.log", "a", encoding="utf-8") as _f:
                import traceback as _tb
                _f.write("\n[launcher]\n" + "".join(_tb.format_exception(type(_exc), _exc, _exc.__traceback__)))
        except Exception:
            pass
        try:
            _show_error(config.APP_NAME, f"خطای غیرمنتظره:\n{_exc}")
        except Exception:
            pass
        sys.exit(1)
