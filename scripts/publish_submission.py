#!/usr/bin/env python3
"""Stage 3.4: Clean Submission Packager & Controlled Atomic Feishu Publisher (`publish_submission.py`).

Safety Guardrails:
1. `pack`: Builds a clean UTF-8 `.zip` (stripping `__pycache__`, `*.pyc`, `.DS_Store`, `*.bak`),
   verifies exactly one `workspace/harbor_task/task.toml`, computes SHA-256, and updates `SHA256SUMS.txt`.
2. `publish`:
   - Defaults to **DRY-RUN** unless `--user-authorized` is explicitly passed after user confirmation!
   - Checks live Feishu record before writing: aborts if any status column indicates active platform run
     (`质检中` / `终检中` / `评测中`), or if mutual-exclusive `aidp` link column is populated.
   - Executes 4-step atomic sequence:
     Step A: Upload new `.zip` via `base +record-upload-attachment` and confirm new `file_token`;
     Step B: Remove old `.zip` `file_token`(s) via `base +record-remove-attachment --yes`;
     Step C: Set `返修状态` = `返修完成` (auto-detecting `select` array `["返修完成"]` vs `text` `"返修完成"`);
     Step D: Read back live record via `base +record-get` to confirm single attachment + `返修完成`!
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any
import zipfile

THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from lark_client import find_lark_bin, run_lark_json

EXCLUDE_GLOBS = [
    "*/__pycache__/*",
    "__pycache__/*",
    "*.pyc",
    "*.pyo",
    "*.bak",
    "*.orig",
    "*.swp",
    "*/.DS_Store",
    ".DS_Store",
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def clean_pack_directory(source_dir: Path, out_zip: Path) -> dict[str, Any]:
    source_dir = source_dir.expanduser().resolve()
    out_zip = out_zip.expanduser().resolve()
    if not (source_dir / "workspace" / "harbor_task" / "task.toml").is_file():
        raise SystemExit(f"打包源目录缺少 workspace/harbor_task/task.toml: {source_dir}")

    rel_files: list[str] = []
    task_tomls: list[str] = []
    for p in sorted(source_dir.rglob("*")):
        if p.is_symlink():
            raise SystemExit(f"提交包严禁包含符号链接: {p}")
        if not p.is_file():
            continue
        rel = p.relative_to(source_dir).as_posix()
        if any(fnmatch.fnmatch(rel, pat) for pat in EXCLUDE_GLOBS):
            continue
        rel.encode("utf-8")  # assert valid UTF-8 path
        if p.name == "task.toml":
            task_tomls.append(rel)
        rel_files.append(rel)

    if task_tomls != ["workspace/harbor_task/task.toml"]:
        raise SystemExit(f"全包只允许存在唯一 workspace/harbor_task/task.toml，当前检出: {task_tomls}")

    # Pre-pack hygiene: block Windows CRLF on active scripts, normalize .sh (0755) & .dockerignore (0644)
    for rel in rel_files:
        sp = source_dir / rel
        if Path(rel).name == ".dockerignore":
            cur_mode = sp.stat().st_mode & 0o777
            if cur_mode != 0o644:
                os.chmod(sp, 0o644)
        if rel.startswith("workspace/harbor_task/") and Path(rel).suffix.lower() in {".sh", ".bash"}:
            if "paper_reproduction" in Path(rel).parts:
                continue
            if b"\r\n" in sp.read_bytes():
                raise SystemExit(f"阻断打包：启动脚本 `{rel}` 包含 Windows CRLF (\\r\\n) 换行符，请先转为 Unix LF！")
            mode = sp.stat().st_mode
            if not (mode & 0o111):
                os.chmod(sp, 0o755)

    out_zip.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = out_zip.with_suffix(".zip.tmp")
    if tmp_zip.exists():
        tmp_zip.unlink()

    bsdtar = shutil.which("bsdtar")
    if bsdtar:
        # Pack via bsdtar excluding junk patterns cleanly
        cmd = [
            bsdtar,
            "-a",
            "--format",
            "zip",
            "-cf",
            str(tmp_zip),
            "--exclude",
            "__pycache__",
            "--exclude",
            "*.pyc",
            "--exclude",
            "*.pyo",
            "--exclude",
            ".DS_Store",
            "--exclude",
            "*.bak",
            "--exclude",
            "*.swp",
            "-C",
            str(source_dir),
            *[p.name for p in sorted(source_dir.iterdir()) if p.name not in {".DS_Store", "__pycache__"}],
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise SystemExit(f"bsdtar 打包失败: {proc.stderr}")
    else:
        import stat as _stat

        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for rel in rel_files:
                src = source_dir / rel
                zinfo = zipfile.ZipInfo.from_file(src, arcname=rel)
                zinfo.date_time = (1980, 1, 1, 0, 0, 0)
                zinfo.compress_type = zipfile.ZIP_DEFLATED
                fmode = src.stat().st_mode & 0o777
                zinfo.external_attr = (_stat.S_IFREG | (fmode or 0o644)) << 16
                with src.open("rb") as sf:
                    zf.writestr(zinfo, sf.read(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)

    shutil.move(str(tmp_zip), str(out_zip))
    digest = sha256_file(out_zip)
    size_bytes = out_zip.stat().st_size

    # Update SHA256SUMS.txt alongside submissions/ if present
    sha_file = out_zip.parent / "SHA256SUMS.txt"
    existing_lines: list[str] = []
    if sha_file.is_file():
        existing_lines = [
            ln for ln in sha_file.read_text(encoding="utf-8").splitlines() if ln.strip() and out_zip.name not in ln
        ]
    existing_lines.append(f"{digest}  {out_zip.name}")
    sha_file.write_text("\n".join(existing_lines) + "\n", encoding="utf-8")

    return {
        "ok": True,
        "zip_path": str(out_zip),
        "file_count": len(rel_files),
        "size_bytes": size_bytes,
        "sha256": digest,
        "packer": "bsdtar" if bsdtar else "python_zipfile",
    }


def _resolve_task_target(workspace: Path, task_id: str) -> dict[str, Any]:
    profile_path = workspace / ".watch" / "watch_profile.json"
    if not profile_path.is_file():
        raise SystemExit(f"未找到 {profile_path}，请先通过 lark_discover.py 保存提交表映射。")
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    base_token = str(profile["base_token"])
    for tcfg in profile.get("tables", []):
        rec_map: dict[str, str] = tcfg.get("records") or {}
        for rid, tid_val in rec_map.items():
            if tid_val == task_id or task_id in tid_val or tid_val in task_id:
                return {
                    "base_token": base_token,
                    "table_id": tcfg["table_id"],
                    "table_name": tcfg.get("table_name", tcfg["table_id"]),
                    "record_id": rid,
                    "task_id": tid_val,
                    "roles": tcfg.get("roles") or {},
                }
    raise SystemExit(f"在 watch_profile.json 中未找到题号 `{task_id}` 对应的记录映射。")


def _detect_field_type(base_token: str, table_id: str, field_name: str) -> str:
    resp = run_lark_json(
        ["base", "+field-list", "--base-token", base_token, "--table-id", table_id, "--as", "user", "--format", "json"]
    )
    fields = (resp.get("data") or {}).get("fields") or (resp.get("data") or {}).get("items") or []
    for f in fields:
        if isinstance(f, dict) and (f.get("name") or f.get("field_name")) == field_name:
            return str(f.get("type") or "select")
    return "select"


def _find_preqa_packer() -> Path | None:
    candidates: list[Path] = []
    if os.environ.get("AUTORESEARCH_QA_DIR"):
        candidates.append(Path(os.environ["AUTORESEARCH_QA_DIR"]).expanduser() / "scripts" / "local_preqa_pack.py")
    candidates.extend(
        [
            Path(__file__).resolve().parents[2] / "adversarial-engineering-qa" / "scripts" / "local_preqa_pack.py",
            Path.cwd() / ".agents" / "skills" / "adversarial-engineering-qa" / "scripts" / "local_preqa_pack.py",
            Path.home() / ".agents" / "skills" / "adversarial-engineering-qa" / "scripts" / "local_preqa_pack.py",
            Path.home() / ".gemini" / "antigravity" / "skills" / "adversarial-engineering-qa" / "scripts" / "local_preqa_pack.py",
        ]
    )
    for c in candidates:
        if c.is_file():
            return c.resolve()
    return None


def publish_to_feishu(
    *,
    workspace: Path,
    task_id: str,
    zip_path: Path,
    repair_done_value: str,
    user_authorized: bool,
    force_while_busy: bool = False,
    preqa_zip: Path | None = None,
    emergency_bypass_preqa: bool = False,
) -> dict[str, Any]:
    zip_path = zip_path.expanduser().resolve()
    if not zip_path.is_file() or not zipfile.is_zipfile(zip_path):
        raise SystemExit(f"待上传文件不是有效 .zip 压缩包: {zip_path}")

    # Pre-check single task.toml inside zip
    with zipfile.ZipFile(zip_path) as zf:
        tomls = [n for n in zf.namelist() if Path(n).name == "task.toml"]
        if tomls != ["workspace/harbor_task/task.toml"]:
            raise SystemExit(f"阻断上传：压缩包内 task.toml 异常 ({tomls})，必须唯一位于 workspace/harbor_task/task.toml")

    # Mandatory Proof-of-Review Receipt Gate (`<task>_local_preqa_*.zip`)
    preqa_verification: dict[str, Any] = {"checked": False}
    if preqa_zip is not None:
        packer = _find_preqa_packer()
        if packer is None:
            raise SystemExit("阻断上传：未找到 local_preqa_pack.py，无法核验 --preqa-zip 凭条。")
        proc_v = subprocess.run(
            [sys.executable, "-B", str(packer), "verify-receipt", str(zip_path), "--preqa-zip", str(preqa_zip)],
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        try:
            preqa_verification = {"checked": True, **json.loads(proc_v.stdout)}
        except Exception:
            raise SystemExit(f"阻断上传：解析 --preqa-zip 核验结果失败: {proc_v.stderr or proc_v.stdout}")
        if not preqa_verification.get("valid"):
            raise SystemExit(f"阻断上传：本地预检报告凭条未通过核验: {preqa_verification.get('reasons')}")
    elif user_authorized and not emergency_bypass_preqa:
        raise SystemExit(
            "阻断上传（缺少本地对抗预检报告凭条 --preqa-zip）：\n"
            "  为杜绝未审透漏项反复返修，真实上传前必须先用 local_preqa_pack.py 完成结构化底稿验卷与波及对账，\n"
            "  并传入生成的 `<task>_local_preqa_<ver>_<ts>.zip`（含哈希绑定的 local_preqa_gate_receipt.json）！"
        )

    target = _resolve_task_target(workspace, task_id)
    base_token = target["base_token"]
    table_id = target["table_id"]
    record_id = target["record_id"]
    roles = target["roles"]

    pkg_col = roles.get("package_attachment_field") or "完整提交包.zip"
    aidp_col = roles.get("aidp_link_field")
    repair_col = roles.get("repair_status_field") or "返修状态"
    status_cols = roles.get("watch_status_fields") or []

    # Live read current record state BEFORE any write
    rec_resp = run_lark_json(
        [
            "base",
            "+record-get",
            "--base-token",
            base_token,
            "--table-id",
            table_id,
            "--record-id",
            record_id,
            "--as",
            "user",
            "--format",
            "json",
        ]
    )
    if not rec_resp.get("ok", True) or "data" not in rec_resp:
        raise SystemExit(f"读取线上记录失败，中止上传: {rec_resp}")

    rdata = rec_resp["data"]
    col_names: list[str] = rdata.get("fields") or []
    rows = rdata.get("data") or []
    if not rows:
        raise SystemExit(f"线上未找到记录 {record_id}")
    row = rows[0]

    def get_col(cname: str | None) -> Any:
        if cname and cname in col_names:
            return row[col_names.index(cname)]
        return None

    # Check active inspection lock (`质检中` / `终检中`)
    live_statuses = {sc: get_col(sc) for sc in status_cols}
    busy_hits = [
        f"{k}={v}" for k, v in live_statuses.items() if any(w in str(v) for w in ("质检中", "终检中", "评测中", "运行中"))
    ]
    if busy_hits and not force_while_busy:
        raise SystemExit(f"安全锁阻断：线上当前处于评测进行态 ({busy_hits})，严禁中途覆盖附件！")

    aidp_val = get_col(aidp_col)
    if aidp_val and str(aidp_val).strip():
        raise SystemExit(
            f"互斥锁阻断：线上备用链接列 `{aidp_col}` 非空 ({aidp_val})，平台规定附件列与链接列严禁同时填写。"
        )

    old_atts_raw = get_col(pkg_col) or []
    old_tokens = [
        str(x["file_token"]) for x in old_atts_raw if isinstance(x, dict) and x.get("file_token")
    ]
    repair_field_type = _detect_field_type(base_token, table_id, repair_col)
    formatted_status_val: Any = [repair_done_value] if repair_field_type == "select" else repair_done_value

    plan = {
        "mode": "AUTHORIZED_LIVE_WRITE" if user_authorized else "DRY_RUN_PREVIEW_ONLY",
        "task_id": target["task_id"],
        "table": f"{target['table_name']} ({table_id})",
        "record_id": record_id,
        "zip_path": str(zip_path),
        "zip_size_bytes": zip_path.stat().st_size,
        "zip_sha256": sha256_file(zip_path),
        "package_column": pkg_col,
        "old_attachment_tokens_to_remove": old_tokens,
        "repair_status_column": repair_col,
        "repair_status_payload": {repair_col: formatted_status_val},
        "live_statuses": live_statuses,
        "preqa_receipt_status": (
            preqa_verification if preqa_zip is not None else ("BYPASSED_EMERGENCY" if emergency_bypass_preqa else "MISSING_REQUIRED_FOR_LIVE_UPLOAD")
        ),
    }

    if not user_authorized:
        plan["notice"] = "当前为安全预演模式（未写入飞书）。请向用户展示此计划并获明确同意后，附带 --user-authorized 执行真实上传。"
        return plan

    lark = find_lark_bin()
    if not lark:
        raise SystemExit("未找到 lark-cli")

    # Step A: Upload new attachment (adaptive timeout for multi-GB archives over throttled links)
    adaptive_timeout = max(900, int(zip_path.stat().st_size / (180 * 1024)) + 300)
    up_resp = run_lark_json(
        [
            "base",
            "+record-upload-attachment",
            "--base-token",
            base_token,
            "--table-id",
            table_id,
            "--record-id",
            record_id,
            "--field-id",
            pkg_col,
            "--file",
            str(zip_path),
            "--as",
            "user",
            "--format",
            "json",
        ],
        retries=2,
        timeout=adaptive_timeout,
    )
    if not up_resp.get("ok", True) or "error" in up_resp:
        raise SystemExit(f"Step A 上传新提交包失败（旧包未删除，线上状态安全）: {up_resp}")

    # Step A.1: Mandatory post-upload readback BEFORE deleting old tokens or setting 返修完成!
    # Prevents catastrophic empty-cell + 返修完成 state if large-file upload silently fails to attach.
    mid_resp = run_lark_json(
        [
            "base",
            "+record-get",
            "--base-token",
            base_token,
            "--table-id",
            table_id,
            "--record-id",
            record_id,
            "--as",
            "user",
            "--format",
            "json",
        ]
    )
    mdata = mid_resp.get("data") or {}
    mcols = mdata.get("fields") or []
    mrow = (mdata.get("data") or [[]])[0]
    mid_atts = mrow[mcols.index(pkg_col)] if pkg_col in mcols else []
    old_token_set = set(old_tokens)
    new_attached = [
        a
        for a in (mid_atts if isinstance(mid_atts, list) else [])
        if isinstance(a, dict)
        and a.get("file_token")
        and str(a["file_token"]) not in old_token_set
        and a.get("name") == zip_path.name
    ]
    if not new_attached:
        raise SystemExit(
            f"Step A.1 回读校验阻断：上传命令返回后线上单元格未检出新附件 `{zip_path.name}` "
            f"(当前附件={mid_atts})。已自动中止后续删旧与状态更新，线上原有旧包与状态完好保留！"
        )

    # Step B: Remove old attachment tokens (so cell strictly holds ONLY the 1 new zip)
    if old_tokens:
        rm_cmd = [
            "base",
            "+record-remove-attachment",
            "--base-token",
            base_token,
            "--table-id",
            table_id,
            "--record-id",
            record_id,
            "--field-id",
            pkg_col,
            "--yes",
            "--as",
            "user",
            "--format",
            "json",
        ]
        for tok in old_tokens:
            rm_cmd.extend(["--file-token", tok])
        rm_resp = run_lark_json(rm_cmd, retries=3)
        if not rm_resp.get("ok", True) or "error" in rm_resp:
            raise SystemExit(f"Step B 移除旧附件异常，请立即核查线上记录附件列: {rm_resp}")

    # Step C: Update repair status = 返修完成
    upd_payload = json.dumps({"update_records": {record_id: {repair_col: formatted_status_val}}}, ensure_ascii=False)
    upd_resp = run_lark_json(
        [
            "base",
            "+record-batch-update",
            "--base-token",
            base_token,
            "--table-id",
            table_id,
            "--json",
            upd_payload,
            "--as",
            "user",
            "--format",
            "json",
        ],
        retries=3,
    )
    if not upd_resp.get("ok", True) or "error" in upd_resp:
        raise SystemExit(f"Step C 更新 `{repair_col}` 失败: {upd_resp}")

    # Step D: Read-back verification
    verify_resp = run_lark_json(
        [
            "base",
            "+record-get",
            "--base-token",
            base_token,
            "--table-id",
            table_id,
            "--record-id",
            record_id,
            "--as",
            "user",
            "--format",
            "json",
        ]
    )
    vdata = verify_resp.get("data") or {}
    vcols = vdata.get("fields") or []
    vrow = (vdata.get("data") or [[]])[0]
    final_atts = vrow[vcols.index(pkg_col)] if pkg_col in vcols else []
    final_repair_status = vrow[vcols.index(repair_col)] if repair_col in vcols else None

    verified_ok = (
        isinstance(final_atts, list)
        and len(final_atts) == 1
        and final_atts[0].get("name") == zip_path.name
        and repair_done_value in str(final_repair_status)
    )

    # Log to local audit trail
    ledger = workspace / ".watch" / "publish_history.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    record_log = {
        "published_at": datetime.now(timezone.utc).isoformat(),
        "verified_ok": verified_ok,
        **plan,
        "readback_attachments": final_atts,
        "readback_repair_status": final_repair_status,
    }
    with ledger.open("a", encoding="utf-8") as lf:
        lf.write(json.dumps(record_log, ensure_ascii=False) + "\n")

    return record_log


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_pack = sub.add_parser("pack", help="Cleanly pack a task directory into a compliant UTF-8 .zip")
    p_pack.add_argument("source_dir", type=Path)
    p_pack.add_argument("out_zip", type=Path)

    p_pub = sub.add_parser("publish", help="Validate & atomically upload submission .zip to Feishu (dry-run unless --user-authorized)")
    p_pub.add_argument("--workspace", type=Path, default=Path.cwd())
    p_pub.add_argument("--task-id", required=True, help="Task ID in watch_profile.json (e.g. 0340, auto0340)")
    p_pub.add_argument("--zip", dest="zip_path", type=Path, required=True)
    p_pub.add_argument("--repair-done-value", default="返修完成")
    p_pub.add_argument("--preqa-zip", type=Path, default=None, help="Mandatory `<task>_local_preqa_<ver>_<ts>.zip` Proof-of-Review archive for live upload")
    p_pub.add_argument("--emergency-bypass-preqa", action="store_true", help="Emergency manual override only (logged to publish_history.jsonl)")
    p_pub.add_argument("--user-authorized", action="store_true", help="Execute live Feishu write after explicit user approval")
    p_pub.add_argument("--force-while-busy", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "pack":
        res = clean_pack_directory(args.source_dir, args.out_zip)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    res = publish_to_feishu(
        workspace=args.workspace.expanduser().resolve(),
        task_id=args.task_id,
        zip_path=args.zip_path,
        repair_done_value=args.repair_done_value,
        user_authorized=args.user_authorized,
        force_while_busy=args.force_while_busy,
        preqa_zip=args.preqa_zip,
        emergency_bypass_preqa=args.emergency_bypass_preqa,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if args.user_authorized and not res.get("verified_ok", False):
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
