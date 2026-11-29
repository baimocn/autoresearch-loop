#!/usr/bin/env python3
"""Stage 0: Feishu (`lark-cli`) Account Binding Check & Interactive Onboarding Helper.

Usage:
  python3 scripts/lark_onboard.py [--verify-live]
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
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
                "安装完成后执行：`~/.local/bin/lark-cli auth login` 完成个人飞书扫码绑定。",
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

    # Check if refresh token itself has expired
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
            "login_command": f"{lark_bin} auth login",
            "guide": [
                f"请在终端运行 `{lark_bin} auth login`（或授权模型发起 Device Flow 登录并生成二维码链接）；",
                "使用您提交题包所用的个人飞书账号扫码确认授权；",
                "授权完成后告知模型，模型将自动复核您的姓名与 open_id 并继续定位提交表。",
            ],
        }

    missing_scopes = sorted(REQUIRED_SCOPES - granted_scopes)
    live_ok = True
    live_note = ""
    if verify_live:
        # Trigger a lightweight wiki space list to confirm auto-refresh works cleanly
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
            "login_command": f"{lark_bin} auth login",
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-live", action="store_true", help="Make a read-only API call to verify token refresh")
    args = parser.parse_args(argv)

    result = check_onboarding(verify_live=args.verify_live)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["bound"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
