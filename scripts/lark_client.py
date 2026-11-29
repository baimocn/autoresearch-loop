#!/usr/bin/env python3
"""Resilient wrapper around `lark-cli` with DPoP race retry and safe file helpers."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any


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


def run_lark_json(
    args: list[str],
    *,
    retries: int = 5,
    timeout: int = 120,
    pause_base: float = 1.8,
) -> dict[str, Any]:
    """Invoke `lark-cli <args>` and parse JSON response with retry on 800030104 DPoP race."""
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

        # Always try parsing valid JSON output first — never match error substrings against user cell contents!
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
        # Non-transient validation error -> don't spin all retries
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
