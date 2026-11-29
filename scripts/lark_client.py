#!/usr/bin/env python3
"""Resilient wrapper around `lark-cli` with DPoP race retry, safe archive extraction, and atomic JSON helpers."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any
import zipfile

MAX_EXTRACT_FILES = 200_000
MAX_EXTRACT_BYTES = 55 * 1024**3


def find_lark_bin() -> str | None:
    candidates = [
        os.environ.get("LARK_CLI_BIN", ""),
        os.path.expanduser("~/.local/bin/lark-cli"),
        "/usr/local/bin/lark-cli",
        "/usr/bin/lark-cli",
        shutil.which("lark-cli") or "",
    ]
    for c in candidates:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def safe_extract_zip(zip_path: Path, dest: Path) -> None:
    """Safely extract zip blocking Zip-Slip (`..`), absolute paths, backslashes, symlinks, and zip bombs."""
    dest_resolved = dest.resolve()
    dest_resolved.mkdir(parents=True, exist_ok=True)
    total_bytes = 0
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        if len(infos) > MAX_EXTRACT_FILES:
            raise ValueError(f"Zip archive exceeds max entry limit ({MAX_EXTRACT_FILES}): {zip_path}")
        for info in infos:
            name = info.filename
            if "\\" in name:
                raise ValueError(f"Unsafe backslash in zip entry: {name!r}")
            rel = Path(name)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"Zip-Slip path traversal blocked: {name!r}")
            unix_mode = (info.external_attr >> 16) & 0o170000
            if unix_mode == 0o120000:
                raise ValueError(f"Unsafe symlink inside zip archive blocked: {name!r}")
            target = (dest_resolved / rel).resolve()
            if target != dest_resolved and not target.is_relative_to(dest_resolved):
                raise ValueError(f"Zip-Slip target escape blocked: {name!r}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            total_bytes += info.file_size
            if total_bytes > MAX_EXTRACT_BYTES:
                raise ValueError(f"Zip unpacked size exceeds safety limit: {zip_path}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)


def run_lark_json(
    args: list[str],
    *,
    retries: int = 5,
    timeout: int = 120,
    pause_base: float = 1.8,
) -> dict[str, Any]:
    """Invoke `lark-cli <args>` and parse JSON response with retry on transient 800030104 / rate limits."""
    lark = find_lark_bin()
    if not lark:
        return {
            "ok": False,
            "error": {
                "code": "LARK_CLI_NOT_FOUND",
                "message": "未检测到可执行 lark-cli，请先安装至 ~/.local/bin/lark-cli 或加入 PATH。",
            },
        }

    env = dict(os.environ)
    env["PATH"] = os.path.expanduser("~/.local/bin") + ":" + env.get("PATH", "/usr/local/bin:/usr/bin:/bin")

    last_err = ""
    for attempt in range(retries):
        if attempt > 0:
            time.sleep(pause_base * attempt)
        proc = subprocess.run(
            [lark, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            check=False,
        )
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()

        # Parse JSON first — never match transient error keywords against valid returned cell values!
        if out:
            brace_idx = out.find("{")
            if brace_idx >= 0:
                try:
                    parsed = json.loads(out[brace_idx:])
                    if isinstance(parsed, dict):
                        if parsed.get("ok") is True or (proc.returncode == 0 and "error" not in parsed):
                            return parsed
                        err_obj = json.dumps(parsed.get("error", {}), ensure_ascii=False)
                        if attempt + 1 < retries and any(
                            tok in err_obj.lower()
                            for tok in ("800030104", "rate", "429", "busy", "internal", "refresh")
                        ):
                            last_err = err_obj[:400]
                            continue
                        return parsed
                except json.JSONDecodeError:
                    pass

        combined = f"{out}\n{err}"
        if attempt + 1 < retries and any(
            tok in combined.lower() for tok in ("800030104", "rate limit", "too many requests")
        ):
            last_err = combined[:400]
            continue

        if proc.returncode == 0:
            return {"ok": True, "raw": out}
        last_err = (err or out or f"rc={proc.returncode}")[:500]
        if "invalid_argument" in last_err or "permission" in last_err.lower():
            break

    return {"ok": False, "error": {"code": "LARK_CMD_FAILED", "message": last_err}}


def atomic_write_json(path: Path, data: Any, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if mode is not None:
        os.chmod(tmp, mode)
    shutil.move(str(tmp), str(path))
