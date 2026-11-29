#!/usr/bin/env python3
"""Stage 2: Local Feishu Submission Watcher & Real-Time Model Dialog Alert Bridge.

Features:
- Polls pinned `record_id`s via lightweight `base +record-get` (falls back to `+record-list` if dynamic).
- Monitors BOTH static QA (`静态质检*`) and dynamic final inspection (`终检*`) statuses, reasons, and attachments.
- Automatically downloads & unpacks newly changed QA report attachments into `<workspace>/reports/<YYYY-MM-DD>/`.
- Writes structured alerts to `<workspace>/.watch/pending_alerts.jsonl` & `latest_alert.md` and exits with
  code `10` (when `--exit-code-on-alert` is set) or prints `[DIALOG_ALERT]` to wake up the model dialog!
- Can also generate & enable a persistent `systemd --user` timer (`--install-systemd`).

Usage:
  python3 scripts/lark_watch_daemon.py --workspace /path/to/ws --init
  python3 scripts/lark_watch_daemon.py --workspace /path/to/ws --once
  python3 scripts/lark_watch_daemon.py --workspace /path/to/ws --pending-alerts [--ack]
  python3 scripts/lark_watch_daemon.py --workspace /path/to/ws --install-systemd --interval 180
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any
import zipfile

THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from lark_client import atomic_write_json, find_lark_bin, run_lark_json


def _normalize_cell(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, list):
        parts: list[str] = []
        for item in val:
            if isinstance(item, dict):
                if "file_token" in item:
                    parts.append(f"{item.get('name', '')}#{item.get('file_token', '')}")
                elif "text" in item:
                    parts.append(str(item["text"]))
                elif "name" in item:
                    parts.append(str(item["name"]))
                else:
                    parts.append(json.dumps(item, ensure_ascii=False, sort_keys=True))
            else:
                parts.append(str(item))
        return " | ".join(parts)
    if isinstance(val, dict):
        return json.dumps(val, ensure_ascii=False, sort_keys=True)
    return str(val).strip()


def _extract_attachments(val: Any) -> list[dict[str, Any]]:
    if not isinstance(val, list):
        return []
    out: list[dict[str, Any]] = []
    for item in val:
        if isinstance(item, dict) and item.get("file_token"):
            out.append(
                {
                    "name": str(item.get("name") or "attachment"),
                    "file_token": str(item["file_token"]),
                    "size": item.get("size"),
                }
            )
    return out


def _download_and_unpack_report(
    *,
    base_token: str,
    table_id: str,
    record_id: str,
    task_id: str,
    att: dict[str, Any],
    reports_root: Path,
) -> dict[str, Any]:
    lark = find_lark_bin()
    date_str = datetime.now().strftime("%Y-%m-%d")
    token_short = att["file_token"][:8]
    safe_task = re.sub(r"[^A-Za-z0-9_.-]+", "_", task_id) or record_id
    dest_dir = reports_root / date_str / f"{safe_task}_{token_short}"
    dest_dir.mkdir(parents=True, exist_ok=True)
    raw_file = dest_dir / att["name"]

    result_meta: dict[str, Any] = {
        "name": att["name"],
        "file_token": att["file_token"],
        "saved_path": str(raw_file),
        "unpacked_dir": None,
        "downloaded": False,
    }
    if not lark:
        return result_meta

    proc = subprocess.run(
        [
            lark,
            "base",
            "+record-download-attachment",
            "--base-token",
            base_token,
            "--table-id",
            table_id,
            "--record-id",
            record_id,
            "--file-token",
            att["file_token"],
            "--output",
            str(raw_file),
            "--overwrite",
            "--as",
            "user",
        ],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    if proc.returncode == 0 and raw_file.is_file():
        result_meta["downloaded"] = True
        if zipfile.is_zipfile(raw_file):
            unpack_dir = dest_dir / "extracted"
            unpack_dir.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(raw_file) as zf:
                zf.extractall(unpack_dir)
            result_meta["unpacked_dir"] = str(unpack_dir)
    else:
        result_meta["error"] = (proc.stderr or proc.stdout or "")[:300]
    return result_meta


def _fetch_watched_records(base_token: str, table_cfg: dict[str, Any]) -> tuple[list[str], list[list[Any]], list[str]]:
    tid = table_cfg["table_id"]
    records_map: dict[str, str] = table_cfg.get("records") or {}
    if records_map:
        cmd = ["base", "+record-get", "--base-token", base_token, "--table-id", tid, "--as", "user", "--format", "json"]
        for rid in records_map:
            cmd.extend(["--record-id", rid])
        resp = run_lark_json(cmd)
    else:
        resp = run_lark_json(
            ["base", "+record-list", "--base-token", base_token, "--table-id", tid, "--as", "user", "--format", "json", "--limit", "200"]
        )
    if not resp.get("ok", True) or "data" not in resp:
        raise RuntimeError(f"拉取表 {tid} 失败: {resp.get('error', resp)}")
    d = resp["data"]
    return d.get("fields", []), d.get("data", []), d.get("record_id_list", [])


def poll_once(workspace: Path, *, init_only: bool = False) -> tuple[list[dict[str, Any]], list[str]]:
    watch_dir = workspace / ".watch"
    profile_path = watch_dir / "watch_profile.json"
    state_path = watch_dir / "watch_state.json"
    alerts_jsonl = watch_dir / "pending_alerts.jsonl"
    latest_md = watch_dir / "latest_alert.md"

    if not profile_path.is_file():
        raise SystemExit(f"未找到监测配置文件 {profile_path}，请先运行 lark_discover.py 完成提交表绑定。")

    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    base_token = str(profile["base_token"])
    old_state: dict[str, Any] = {}
    if state_path.is_file():
        try:
            old_state = (json.loads(state_path.read_text(encoding="utf-8"))).get("tasks", {})
        except Exception:
            old_state = {}

    new_tasks_state: dict[str, Any] = {}
    errors: list[str] = []
    alerts: list[dict[str, Any]] = []

    for idx, tcfg in enumerate(profile.get("tables", [])):
        if idx > 0:
            time.sleep(2.0)
        t_label = tcfg.get("table_name") or tcfg["table_id"]
        tid = tcfg["table_id"]
        rec_map: dict[str, str] = tcfg.get("records") or {}
        roles: dict[str, Any] = tcfg.get("roles") or {}

        watched_cols = list(
            dict.fromkeys(
                filter(
                    None,
                    [
                        *(roles.get("watch_status_fields") or []),
                        *(roles.get("watch_reason_fields") or []),
                        *(roles.get("watch_attachment_fields") or []),
                        roles.get("repair_status_field"),
                    ],
                )
            )
        )
        att_cols = set(roles.get("watch_attachment_fields") or [])

        try:
            fields, rows, rids = _fetch_watched_records(base_token, tcfg)
        except Exception as exc:
            errors.append(f"{t_label}: {exc}")
            continue

        for r_i, rid in enumerate(rids):
            if rec_map and rid not in rec_map:
                continue
            row = rows[r_i]
            task_id = rec_map.get(rid) or rid
            t_field = roles.get("task_id_field")
            if task_id == rid and t_field and t_field in fields:
                task_id = _normalize_cell(row[fields.index(t_field)]) or rid

            snap_entry: dict[str, Any] = {
                "table_id": tid,
                "table_name": t_label,
                "record_id": rid,
                "fields": {},
                "attachments": {},
            }
            for col in watched_cols:
                val = row[fields.index(col)] if col in fields else None
                snap_entry["fields"][col] = _normalize_cell(val)
                if col in att_cols:
                    snap_entry["attachments"][col] = _extract_attachments(val)

            new_tasks_state[task_id] = snap_entry

            # Compare against prior snapshot if not init_only and prior state existed
            if not init_only and task_id in old_state:
                prev_entry = old_state[task_id]
                prev_fields = prev_entry.get("fields", {})
                field_changes: list[dict[str, str]] = []
                for col, new_v in snap_entry["fields"].items():
                    old_v = prev_fields.get(col, "")
                    if old_v != new_v:
                        field_changes.append({"field": col, "old": old_v[:500], "new": new_v[:500]})

                if field_changes:
                    # Download any newly added attachments
                    downloaded_reports: list[dict[str, Any]] = []
                    for col, new_atts in snap_entry["attachments"].items():
                        old_tokens = {
                            a.get("file_token")
                            for a in (prev_entry.get("attachments", {}).get(col) or [])
                            if isinstance(a, dict)
                        }
                        for att in new_atts:
                            if att["file_token"] not in old_tokens:
                                dl = _download_and_unpack_report(
                                    base_token=base_token,
                                    table_id=tid,
                                    record_id=rid,
                                    task_id=task_id,
                                    att=att,
                                    reports_root=workspace / "reports",
                                )
                                downloaded_reports.append(dl)

                    alerts.append(
                        {
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                            "task_id": task_id,
                            "table_name": t_label,
                            "table_id": tid,
                            "record_id": rid,
                            "changes": field_changes,
                            "downloaded_reports": downloaded_reports,
                        }
                    )

    # Preserve old state for tasks whose table failed transiently so we don't lose baseline
    merged_tasks = {**old_state, **new_tasks_state}
    atomic_write_json(
        state_path,
        {
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "base_token": base_token,
            "tasks": merged_tasks,
        },
        mode=0o600,
    )

    if alerts:
        watch_dir.mkdir(parents=True, exist_ok=True)
        with alerts_jsonl.open("a", encoding="utf-8") as f:
            for al in alerts:
                f.write(json.dumps(al, ensure_ascii=False) + "\n")

        md = ["# 🚨 飞书题包质检/终检变动实时告警", ""]
        for al in alerts:
            md.append(f"## 题号 `{al['task_id']}`（{al['table_name']} / `{al['record_id']}`）")
            md.append(f"- **捕获时间**: `{al['timestamp']}`")
            for ch in al["changes"]:
                md.append(f"- **字段 `{ch['field']}` 变动**: `{ch['old'] or '(空)'}` -> `{ch['new'] or '(空)'}`")
            for dl in al["downloaded_reports"]:
                md.append(
                    f"- **已自动拉取报告**: `{dl['saved_path']}`"
                    + (f"（已解压至 `{dl['unpacked_dir']}`）" if dl.get("unpacked_dir") else "")
                )
            md.append("")
        md.append("> 请立即调用 `report_delta.py` 执行 Step 1 多轮报告对比与回归错误定性分析！")
        latest_md.write_text("\n".join(md) + "\n", encoding="utf-8")

    return alerts, errors


def install_systemd_timer(workspace: Path, interval_sec: int) -> dict[str, str]:
    unit_dir = Path.home() / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True, exist_ok=True)
    ws_slug = re.sub(r"[^A-Za-z0-9_-]+", "-", workspace.name).strip("-") or "autoresearch"
    unit_base = f"autoresearch-feishu-watch-{ws_slug}"
    service_path = unit_dir / f"{unit_base}.service"
    timer_path = unit_dir / f"{unit_base}.timer"

    service_txt = f"""[Unit]
Description=AutoResearch Feishu QA Watch ({workspace})

[Service]
Type=oneshot
WorkingDirectory={workspace}
ExecStart={sys.executable} {Path(__file__).resolve()} --workspace {workspace} --once
"""
    timer_txt = f"""[Unit]
Description=Periodic Feishu QA Watch Timer ({workspace})

[Timer]
OnBootSec=30s
OnUnitActiveSec={max(60, interval_sec)}s
Persistent=true

[Install]
WantedBy=timers.target
"""
    service_path.write_text(service_txt, encoding="utf-8")
    timer_path.write_text(timer_txt, encoding="utf-8")
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    subprocess.run(["systemctl", "--user", "enable", "--now", f"{unit_base}.timer"], check=False)
    return {"service": str(service_path), "timer": str(timer_path), "unit": f"{unit_base}.timer"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--init", action="store_true", help="Initialize baseline snapshot silently without alerting")
    parser.add_argument("--once", action="store_true", help="Poll once and emit [DIALOG_ALERT] if changed")
    parser.add_argument("--daemon", action="store_true", help="Run continuous foreground loop")
    parser.add_argument("--interval", type=int, default=180, help="Polling interval in seconds (default: 180s = 3min)")
    parser.add_argument("--exit-code-on-alert", action="store_true", help="Exit 10 when an alert is triggered")
    parser.add_argument("--pending-alerts", action="store_true", help="Print unacknowledged alerts for model dialog")
    parser.add_argument("--ack", action="store_true", help="Archive pending_alerts.jsonl after reading")
    parser.add_argument("--install-systemd", action="store_true", help="Install & start systemd --user timer")
    args = parser.parse_args(argv)

    ws = args.workspace.expanduser().resolve()

    if args.install_systemd:
        info = install_systemd_timer(ws, args.interval)
        print(json.dumps({"ok": True, **info}, ensure_ascii=False, indent=2))
        return 0

    if args.pending_alerts:
        pfile = ws / ".watch" / "pending_alerts.jsonl"
        if not pfile.is_file() or pfile.stat().st_size == 0:
            print(json.dumps({"pending_count": 0, "alerts": []}, ensure_ascii=False))
            return 0
        items = [json.loads(line) for line in pfile.read_text(encoding="utf-8").splitlines() if line.strip()]
        if args.ack:
            hist = ws / ".watch" / "acknowledged_alerts.jsonl"
            with hist.open("a", encoding="utf-8") as hf:
                hf.write(pfile.read_text(encoding="utf-8"))
            pfile.unlink()
        print(json.dumps({"pending_count": len(items), "alerts": items}, ensure_ascii=False, indent=2))
        return 0

    if args.init:
        _, errs = poll_once(ws, init_only=True)
        print(json.dumps({"initialized": True, "errors": errs}, ensure_ascii=False))
        return 1 if errs else 0

    if args.daemon:
        while True:
            alerts, _ = poll_once(ws, init_only=False)
            if alerts:
                print("[DIALOG_ALERT] " + json.dumps(alerts, ensure_ascii=False), flush=True)
            time.sleep(max(30, args.interval))

    # Default / --once
    alerts, errs = poll_once(ws, init_only=False)
    if alerts:
        print("[DIALOG_ALERT]")
        print((ws / ".watch" / "latest_alert.md").read_text(encoding="utf-8"))
        if args.exit_code_on_alert:
            return 10
    elif errs:
        print(json.dumps({"status": "POLL_PARTIAL_ERROR", "errors": errs}, ensure_ascii=False), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
