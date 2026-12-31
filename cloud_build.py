#!/usr/bin/env python3
"""Prepare the Linux runtime for the cloud (Render) edition of Parsa.

Runs during the Docker image build (Dockerfile / render.yaml):
  1. downloads the official llama.cpp Linux x64 release into runtime/llama/
  2. downloads the small GGUF model used by the web edition into models/

The Windows desktop app keeps using its own runtime/llama/llama-server.exe and
models/Qwen3.5-0.8B-Q4_K_M.gguf; nothing here touches Windows when run normally
on Windows (pass --runtime-dir to dry-run the extraction into another folder).
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from nava import config  # noqa: E402

CHUNK = 1 << 20


def _human(n: int) -> str:
    return f"{n / 1048576:.1f} MB"


def download(url: str, dest: Path, label: str, *, retries: int = 4, timeout: float = 120.0,
             magic: bytes | None = None) -> None:
    """Download url to dest with progress logging and retries."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    for attempt in range(1, retries + 1):
        try:
            print(f"[cloud_build] downloading {label} (attempt {attempt}/{retries})...", flush=True)
            req = urllib.request.Request(url, headers={"User-Agent": "parsa-cloud-build/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r, open(part, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                done = 0
                last_log = 0
                while True:
                    chunk = r.read(CHUNK)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if done - last_log >= 32 * CHUNK or (total and done >= total):
                        pct = f" ({done * 100 // total}%)" if total else ""
                        print(f"[cloud_build]   {label}: {_human(done)}{pct}", flush=True)
                        last_log = done
            if magic:
                with open(part, "rb") as f:
                    head = f.read(len(magic))
                if head != magic:
                    raise ValueError(f"downloaded file is not valid {label} (bad header)")
            if done < 1024:
                raise ValueError(f"downloaded file is too small ({done} bytes)")
            part.replace(dest)
            print(f"[cloud_build] {label} ready: {dest} ({_human(done)})", flush=True)
            return
        except Exception as exc:  # noqa: BLE001
            try:
                part.unlink(missing_ok=True)
            except Exception:
                pass
            print(f"[cloud_build] {label} download failed: {exc}", flush=True)
            if attempt >= retries:
                raise SystemExit(f"Could not download {label}: {exc}") from exc
            time.sleep(3 * attempt)


def _safe_dest(root: Path, name: str) -> Path | None:
    """Resolve an archive member path inside root (reject absolute / parent-escaping names)."""
    clean = name.replace("\\", "/").lstrip("/")
    while clean.startswith("./"):
        clean = clean[2:]
    if not clean or clean == ".":
        return None
    parts = [p for p in clean.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    target = root.joinpath(*parts)
    try:
        target.resolve().relative_to(root.resolve())
    except Exception:
        return None
    return target


def extract_tar_safely(archive: Path, dest: Path) -> None:
    """Extract a .tar.gz without path traversal; symlinks fall back to copies on Windows."""
    dest.mkdir(parents=True, exist_ok=True)
    links: list[tuple[tarfile.TarInfo, Path]] = []
    with tarfile.open(archive, "r:gz") as tf:
        for member in tf.getmembers():
            target = _safe_dest(dest, member.name)
            if target is None:
                continue
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is None:
                    continue
                with open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
                try:
                    os.chmod(target, (member.mode or 0o644) & 0o777)
                except Exception:
                    pass
            elif member.issym() or member.islnk():
                links.append((member, target))
    # Map normalized target path -> symlink target text, to resolve chains without relying on
    # symlinks having been created yet (Windows fallback copies the final real file).
    symlink_targets: dict[str, str] = {}
    for member, target in links:
        if member.issym():
            symlink_targets[os.path.normcase(os.path.normpath(str(target)))] = member.linkname

    def _resolve_chain(path: Path) -> Path | None:
        cur = Path(os.path.normpath(str(path)))
        for _ in range(20):
            if cur.is_file() and not cur.is_symlink():
                return cur
            link = symlink_targets.get(os.path.normcase(os.path.normpath(str(cur))))
            if link is None:
                return cur if cur.is_file() else None
            nxt = Path(os.path.normpath(str(cur.parent / link)))
            try:
                nxt.relative_to(dest.resolve())
            except Exception:
                return None
            cur = nxt
        return None

    pending: list[tuple[tarfile.TarInfo, Path]] = []
    for member, target in links:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() or target.is_symlink():
            target.unlink()
        try:
            if member.issym():
                os.symlink(member.linkname, target)
            else:
                src = _safe_dest(dest, member.linkname)
                if src is None or not src.exists():
                    raise FileNotFoundError(member.linkname)
                os.link(src, target)
        except Exception:
            # e.g. Windows without symlink privileges: copy the final target file instead.
            pending.append((member, target))
    for member, target in pending:
        try:
            if target.exists() or target.is_symlink():
                target.unlink()
            if member.islnk():
                src = _safe_dest(dest, member.linkname)
            else:
                src = _resolve_chain(target)
            if src is not None and src.is_file():
                shutil.copy2(src, target)
        except Exception:
            pass


def prepare_runtime(runtime_dir: Path, archive: Path | None = None) -> None:
    """Extract llama-server + its shared libraries into runtime_dir."""
    runtime_dir = runtime_dir.resolve()
    if os.name == "nt" and archive is None:
        raise SystemExit(
            "cloud_build.py prepares the Linux runtime for Render. On Windows, pass "
            "--archive <llama-linux.tar.gz> --runtime-dir <temp folder> to test extraction."
        )
    with tempfile.TemporaryDirectory(prefix="parsa-cloud-") as tmp:
        tmp_path = Path(tmp)
        if archive is None:
            archive = tmp_path / "llama-linux.tar.gz"
            download(config.CLOUD_LLAMA_URL, archive, f"llama.cpp {config.CLOUD_LLAMA_TAG} (Linux x64)")
        archive = Path(archive)
        if not archive.is_file():
            raise SystemExit(f"Archive not found: {archive}")
        extracted = tmp_path / "extracted"
        print(f"[cloud_build] extracting {archive.name}...", flush=True)
        extract_tar_safely(archive, extracted)
        server = next((p for p in extracted.rglob("llama-server") if p.is_file()), None)
        if server is None:
            raise SystemExit("llama-server binary was not found inside the archive")
        src_dir = server.parent

        staging = tmp_path / "runtime_stage"
        staging.mkdir()
        copied = 0
        for item in sorted(src_dir.iterdir()):
            name = item.name
            if name != "llama-server" and ".so" not in name:
                continue
            dst = staging / name
            if item.is_symlink():
                os.symlink(os.readlink(item), dst)
            elif item.is_file():
                shutil.copy2(item, dst)
            else:
                continue
            copied += 1
        if not (staging / "llama-server").is_file():
            raise SystemExit("Failed to stage llama-server")
        try:
            os.chmod(staging / "llama-server", 0o755)
        except Exception:
            pass
        if runtime_dir.exists():
            shutil.rmtree(runtime_dir)
        runtime_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(staging, runtime_dir, symlinks=True)
        size = sum(p.stat().st_size for p in runtime_dir.rglob("*") if p.is_file() and not p.is_symlink())
        print(f"[cloud_build] Linux runtime ready: {runtime_dir} ({copied} files, {_human(size)})", flush=True)


def prepare_model(models_dir: Path) -> None:
    models_dir = models_dir.resolve()
    dest = models_dir / config.CLOUD_MODEL_FILE
    if dest.is_file():
        try:
            with open(dest, "rb") as f:
                if f.read(4) == b"GGUF":
                    print(f"[cloud_build] model already present: {dest} ({_human(dest.stat().st_size)})", flush=True)
                    return
        except Exception:
            pass
    download(config.CLOUD_MODEL_URL, dest, f"cloud model {config.CLOUD_MODEL_FILE}", magic=b"GGUF")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Prepare the Linux runtime + model for Parsa Cloud")
    ap.add_argument("--skip-model", action="store_true", help="do not download the GGUF model")
    ap.add_argument("--skip-runtime", action="store_true", help="do not download/extract llama-server")
    ap.add_argument("--archive", help="use a local llama.cpp ubuntu x64 .tar.gz instead of downloading it")
    ap.add_argument("--runtime-dir", help="override runtime output dir (default: runtime/llama)")
    ap.add_argument("--models-dir", help="override models dir (default: models)")
    args = ap.parse_args(argv)

    runtime_dir = Path(args.runtime_dir) if args.runtime_dir else config.RUNTIME_DIR
    models_dir = Path(args.models_dir) if args.models_dir else config.MODELS_DIR
    if not args.skip_runtime and (args.runtime_dir or args.archive or os.name != "nt"):
        prepare_runtime(runtime_dir, Path(args.archive) if args.archive else None)
    elif not args.skip_runtime and os.name == "nt":
        raise SystemExit(
            "cloud_build.py prepares the Linux runtime for Render. On Windows, pass "
            "--archive <llama-linux.tar.gz> --runtime-dir <temp folder> to test extraction."
        )
    if not args.skip_model:
        prepare_model(models_dir)
    print("[cloud_build] done.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
