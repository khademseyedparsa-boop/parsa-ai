"""llama-server process manager + streaming chat client."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import config


class EngineError(RuntimeError):
    """A user-presentable engine error (Persian message)."""


def _http_json(url: str, payload: dict | None = None, timeout: float = 10.0) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url, data=data, method="POST" if data is not None else "GET",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _friendly_llama_error(raw: str) -> str:
    low = (raw or "").lower()
    if "context" in low or "exceeds" in low or "n_ctx" in low or "too long" in low:
        return "پیام و تاریخچهٔ گفتگو از ظرفیت حافظهٔ مدل بیشتر شد؛ گفتگوی جدیدی شروع کن یا پیام کوتاه‌تری بنویس."
    if "busy" in low or "slot" in low or "already processing" in low or "another request" in low:
        return "مدل همین حالا مشغول پاسخ به درخواست دیگری است؛ چند لحظه صبر کن و دوباره بفرست."
    if "loading" in low or "503" in low:
        return "مدل هنوز در حال آماده‌شدن است؛ چند لحظه صبر کن و دوباره تلاش کن."
    return "موتور مدل با خطا مواجه شد. دوباره تلاش کن."


class Engine:
    def __init__(self, log_path: Path | None = None):
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.log_path = Path(log_path or (config.DATA_DIR / "llama-server.log"))
        self._lock = threading.RLock()
        self._load_seq = 0
        self.proc: subprocess.Popen | None = None
        self.model_key: str | None = None
        self.state = "stopped"  # stopped | loading | ready | error
        self.error: str | None = None
        self.started_at: float | None = None
        self.last_tps: float | None = None
        self.active = 0  # number of in-flight generations
        self._log_handle = None

    # ----------------------------------------------------------------- helpers
    def server_exe(self) -> Path:
        """llama-server binary: Windows .exe locally, plain ELF binary in the Linux cloud image."""
        override = os.environ.get("NAVA_LLAMA_BIN", "").strip()
        if override:
            p = Path(override)
            return p if p.is_absolute() else config.RUNTIME_DIR / p
        return config.RUNTIME_DIR / ("llama-server.exe" if os.name == "nt" else "llama-server")

    def model_path(self, key: str) -> Path:
        return config.MODELS_DIR / config.MODELS[key]["file"]

    def model_available(self, key: str) -> bool:
        return key in config.MODELS and self.model_path(key).exists()

    def available_models(self) -> list[dict]:
        out = []
        for key, meta in config.MODELS.items():
            item = {k: v for k, v in meta.items() if k != "file"}
            item["available"] = self.model_available(key)
            out.append(item)
        return out

    def status(self) -> dict:
        with self._lock:
            alive = self.proc is not None and self.proc.poll() is None
            return {
                "state": self.state,
                "model": self.model_key,
                "error": self.error,
                "tps": self.last_tps,
                "active": self.active,
                "alive": alive,
            }

    def _log_tail(self, limit: int = 3) -> str:
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
            lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
            return " | ".join(lines[-limit:])
        except Exception:
            return ""

    # ------------------------------------------------------------ process ctrl
    def stop(self) -> None:
        with self._lock:
            proc = self.proc
            self.proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=4)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=3)
                except Exception:
                    pass
        try:
            if self._log_handle:
                self._log_handle.close()
        except Exception:
            pass
        self._log_handle = None
        with self._lock:
            if self.state not in ("loading",):
                self.state = "stopped"

    def load_async(self, model_key: str) -> None:
        """Switch to (or start) a model in a background thread."""
        with self._lock:
            self._load_seq += 1
            seq = self._load_seq
            self.state = "loading"
            self.model_key = model_key
            self.error = None
        t = threading.Thread(target=self._load, args=(model_key, seq), name="nava-model-load", daemon=True)
        t.start()

    def _load(self, model_key: str, seq: int) -> None:
        # Stop any previous instance first.
        self.stop()
        with self._lock:
            if seq != self._load_seq:
                return
            self.state = "loading"
            self.error = None
            self.model_key = model_key

        exe = self.server_exe()
        if not exe.exists():
            self._fail(seq, f"فایل اجرایی موتور مدل پیدا نشد ({exe.name}).")
            return
        if model_key not in config.MODELS:
            self._fail(seq, "مدل انتخاب‌شده شناخته‌شده نیست.")
            return
        model_file = self.model_path(model_key)
        if not model_file.exists():
            self._fail(seq, "فایل مدل روی دیسک پیدا نشد. لطفاً دوباره برنامه را اجرا یا مدل را دانلود کن.")
            return

        cmd = [
            str(exe),
            "-m", str(model_file),
            "--host", config.LLAMA_HOST,
            "--port", str(config.LLAMA_PORT),
            "-c", str(config.CONTEXT_SIZE),
            "-np", "1",
            "-t", str(config.CPU_THREADS),
            "-tb", str(config.CPU_THREADS),
            "--alias", "nava",
            "--no-webui",
            "--reasoning-format", "deepseek",
        ]
        if config.CLOUD:
            # Small batch + no warmup keeps memory and cold-start time low on a free 512 MB instance.
            cmd += ["-b", "128", "-ub", "128", "--no-warmup"]
        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self._log_handle = open(self.log_path, "w", encoding="utf-8", errors="replace")
            self._log_handle.write("$ " + " ".join(cmd) + "\n")
            self._log_handle.flush()
            proc = subprocess.Popen(
                cmd, cwd=str(config.RUNTIME_DIR), stdin=subprocess.DEVNULL,
                stdout=self._log_handle, stderr=subprocess.STDOUT, creationflags=creationflags,
            )
        except Exception as exc:  # noqa: BLE001
            self._fail(seq, f"اجرای موتور مدل ممکن نشد: {exc}")
            return

        with self._lock:
            if seq != self._load_seq:
                # A newer load request arrived while we were spawning.
                try:
                    proc.terminate()
                except Exception:
                    pass
                return
            self.proc = proc

        # Wait for /health to turn green (cloud's 0.1 CPU can take noticeably longer than a PC).
        deadline = time.time() + (300 if config.CLOUD else 150)
        while time.time() < deadline:
            with self._lock:
                if seq != self._load_seq:
                    self._terminate(proc)
                    return
            if proc.poll() is not None:
                tail = self._log_tail()
                self._fail(seq, "موتور مدل هنگام اجرا متوقف شد." + (f" ({tail[-160:]})" if tail else ""))
                return
            try:
                with urllib.request.urlopen(config.LLAMA_BASE + "/health", timeout=1.5) as r:
                    if r.status == 200:
                        with self._lock:
                            if seq == self._load_seq:
                                self.state = "ready"
                                self.started_at = time.time()
                                self.error = None
                        return
            except urllib.error.HTTPError as e:
                # 503 = still loading
                if e.code not in (503, 500):
                    pass
            except Exception:
                pass
            time.sleep(0.25)

        self._terminate(proc)
        self._fail(seq, "آماده‌شدن مدل بیش از حد طول کشید.")

    @staticmethod
    def _terminate(proc: subprocess.Popen) -> None:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except Exception:
                    proc.kill()
        except Exception:
            pass

    def _fail(self, seq: int, message: str) -> None:
        with self._lock:
            if seq == self._load_seq:
                self.state = "error"
                self.error = message

    # -------------------------------------------------------------- generation
    def stream_chat(self, messages: list[dict], *, thinking: bool = False,
                    temperature: float = 0.7, max_tokens: int = 1536):
        """Yield dicts: {"t": "reasoning"|"content", "d": str} and finally {"t": "usage", "usage": {...}}."""
        with self._lock:
            if self.state != "ready" or self.proc is None or self.proc.poll() is not None:
                raise EngineError("مدل هنوز آماده نیست؛ چند لحظه صبر کن.")
            self.active += 1

        payload = {
            "model": "nava",
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
            "temperature": float(temperature),
            "top_p": 0.95 if thinking else 0.80,
            "top_k": 20,
            "min_p": 0.0,
            "presence_penalty": 1.5,
            "max_tokens": int(max_tokens),
            "chat_template_kwargs": {"enable_thinking": bool(thinking)},
        }
        req = urllib.request.Request(
            config.LLAMA_BASE + "/v1/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        usage: dict | None = None
        resp = None
        try:
            resp = urllib.request.urlopen(req, timeout=600)
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line or line.startswith(":"):
                    continue
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if chunk.get("error"):
                    err = chunk["error"]
                    msg = err.get("message") if isinstance(err, dict) else str(err)
                    raise EngineError(_friendly_llama_error(msg))
                if chunk.get("usage"):
                    usage = chunk["usage"]
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                    if reasoning:
                        yield {"t": "reasoning", "d": reasoning}
                    content = delta.get("content")
                    if content:
                        yield {"t": "content", "d": content}
            yield {"t": "usage", "usage": usage or {}}
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", "replace")
            except Exception:
                pass
            raise EngineError(_friendly_llama_error(body or str(exc))) from exc
        except EngineError:
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise EngineError("ارتباط با موتور مدل قطع شد. لطفاً دوباره تلاش کن.") from exc
        finally:
            if resp is not None:
                try:
                    resp.close()
                except Exception:
                    pass
            with self._lock:
                self.active = max(0, self.active - 1)
