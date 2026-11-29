#!/usr/bin/env python3
"""Stage 0: Feishu (`lark-cli`) Account Binding Check & In-Chat Device Flow Onboarding (v4.1).

Supports zero-terminal in-chat authorization via `lark-cli auth login --no-wait --json` + `--device-code`:
  python3 scripts/lark_onboard.py [--verify-live]
  python3 scripts/lark_onboard.py --start-login [--domains base,docs,drive,wiki]
  python3 scripts/lark_onboard.py --complete-login <device_code>
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from lark_client import find_lark_bin, run_lark_json

REQUIRED_SCOPES = {
    "base:table:read",
    "base:field:read",
    "base:record:read",
    "base:record:update",
    "drive:file:download",
    "drive:file:upload",
    "wiki:node:retrieve",
    "docs:document.content:read",
}


def check_onboarding(verify_live: bool = False) -> dict[str, Any]:
    lark_bin = find_lark_bin()
    if not lark_bin:
        return {
            "bound": False,
            "status": "CLI_MISSING",
            "message": "当前环境未安装 lark-cli，无法连接飞书平台。",
            "guide": [
                "请先安装飞书官方 CLI 工具 `lark-cli` 并确保位于 `~/.local/bin/lark-cli` 或系统 `PATH` 中。",
                "安装完成后，让模型运行 `lark_onboard.py --start-login` 在对话内直接获取授权链接与二维码扫码绑定。",
            ],
        }

    status_resp = run_lark_json(["auth", "status"], retries=2)
    identities = status_resp.get("identities", {}) if isinstance(status_resp, dict) else {}
    user_info = identities.get("user", {}) if isinstance(identities, dict) else {}

    available = bool(user_info.get("available"))
    open_id = user_info.get("openId") or ""
    user_name = user_info.get("userName") or ""
    token_status = user_info.get("tokenStatus") or user_info.get("status") or "unknown"
    refresh_exp = user_info.get("refreshExpiresAt") or ""
    granted_scopes = set(str(user_info.get("scope") or "").split())

    refresh_expired = False
    if refresh_exp:
        try:
            exp_dt = datetime.fromisoformat(refresh_exp)
            refresh_expired = exp_dt.timestamp() < datetime.now(exp_dt.tzinfo).timestamp()
        except ValueError:
            pass

    if not available or not open_id or refresh_expired:
        return {
            "bound": False,
            "status": "AUTH_REQUIRED",
            "lark_bin": lark_bin,
            "message": "当前尚未绑定个人飞书账号，或登录授权已过期。",
            "in_chat_start_cmd": f"python3 {Path(__file__).resolve()} --start-login",
            "manual_login_cmd": f"{lark_bin} auth login --domain base,docs,drive,wiki",
            "guide": [
                "推荐（对话内免切终端）：由模型立即运行 `lark_onboard.py --start-login` 生成授权链接与二维码发送给用户；",
                "用户点击链接或手机飞书扫码确认授权后回复「已授权」，模型再运行 `lark_onboard.py --complete-login <device_code>` 完成绑定。",
            ],
        }

    missing_scopes = sorted(REQUIRED_SCOPES - granted_scopes)
    live_ok = True
    live_note = ""
    if verify_live:
        probe = run_lark_json(["wiki", "+space-list", "--as", "user", "--format", "json"], retries=2)
        live_ok = bool(probe.get("ok", True)) and "error" not in probe
        if not live_ok:
            live_note = str(probe.get("error", ""))

    if not live_ok:
        return {
            "bound": False,
            "status": "TOKEN_REFRESH_FAILED",
            "lark_bin": lark_bin,
            "user_name": user_name,
            "open_id": open_id,
            "message": f"飞书账号 {user_name} 刷新访问令牌失败，需重新扫码登录：{live_note}",
            "in_chat_start_cmd": f"python3 {Path(__file__).resolve()} --start-login",
        }

    return {
        "bound": True,
        "status": "READY",
        "lark_bin": lark_bin,
        "user_name": user_name,
        "open_id": open_id,
        "token_status": token_status,
        "refresh_expires_at": refresh_exp,
        "missing_recommended_scopes": missing_scopes,
        "message": f"已成功绑定飞书账号：{user_name} ({open_id})",
    }


def start_device_login(domains: str) -> dict[str, Any]:
    """Initiate non-blocking OAuth Device Flow (`--no-wait --json`) for in-chat authorization."""
    lark_bin = find_lark_bin()
    if not lark_bin:
        return {"ok": False, "error": "未找到 lark-cli，请先安装。"}

    resp = run_lark_json(["auth", "login", "--no-wait", "--json", "--domain", domains], retries=1, timeout=45)
    data = resp.get("data") if isinstance(resp.get("data"), dict) else resp
    verify_url = (
        data.get("verification_uri_complete")
        or data.get("verificationUriComplete")
        or data.get("verification_uri")
        or data.get("url")
        or ""
    )
    device_code = data.get("device_code") or data.get("deviceCode") or ""
    qr_ascii = ""
    if verify_url:
        qr_proc = subprocess.run(
            [lark_bin, "auth", "qrcode", verify_url],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if qr_proc.returncode == 0:
            qr_ascii = qr_proc.stdout.strip()

    return {
        "ok": bool(verify_url or device_code),
        "verification_url": verify_url,
        "device_code": device_code,
        "qr_ascii": qr_ascii,
        "next_step_cmd": f"python3 {Path(__file__).resolve()} --complete-login {device_code}" if device_code else None,
        "raw": resp,
    }


def complete_device_login(device_code: str) -> dict[str, Any]:
    """Complete previously started Device Flow login and verify bound user identity."""
    resp = run_lark_json(["auth", "login", "--device-code", device_code, "--json"], retries=1, timeout=60)
    status = check_onboarding(verify_live=True)
    return {
        "login_response": resp,
        "onboarding_status": status,
        "bound": status.get("bound", False),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-live", action="store_true", help="Make a read-only API call to verify token refresh")
    parser.add_argument("--start-login", action="store_true", help="Start non-blocking Device Flow for in-chat QR/URL login")
    parser.add_argument("--domains", default="base,docs,drive,wiki", help="Feishu domains for --start-login")
    parser.add_argument("--complete-login", metavar="DEVICE_CODE", help="Complete Device Flow using returned device_code")
    args = parser.parse_args(argv)

    if args.start_login:
        res = start_device_login(args.domains)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.complete_login:
        res = complete_device_login(args.complete_login)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("bound") else 1

    result = check_onboarding(verify_live=args.verify_live)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["bound"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
