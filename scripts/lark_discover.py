#!/usr/bin/env python3
"""Stage 1: Model-Assisted Feishu Submission Table Discovery & Watch Profile Generator.

Given any Feishu Wiki URL, Docx URL, Base URL, or `base_token`:
1. Resolves Wiki nodes / embedded document links to discover candidate Bitable `base_token`s.
2. Dumps all tables, field schemas,heuristic role suggestions, and rows matching the current user.
3. Saves the model-verified `watch_profile.json` (`--save-profile`) for local watch & closed-loop repair.

Usage:
  # Step 1A: Probe a Feishu URL or base_token so the model can inspect schema & user records
  python3 scripts/lark_discover.py inspect "<feishu_url_or_base_token>" [--owner "<name_or_open_id>"]

  # Step 1B: Save confirmed watch profile to `<workspace>/.watch/watch_profile.json`
  python3 scripts/lark_discover.py save-profile --workspace /path/to/ws --profile-json '<json_or_@file>'
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import time
from typing import Any

THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from lark_client import atomic_write_json, run_lark_json
from lark_onboard import check_onboarding


def _extract_tokens_from_url_or_text(text: str) -> dict[str, list[str]]:
    wiki_tokens = list(dict.fromkeys(re.findall(r"/wiki/([A-Za-z0-9]{15,35})", text)))
    base_tokens = list(dict.fromkeys(re.findall(r"/base/([A-Za-z0-9]{15,35})", text)))
    docx_tokens = list(dict.fromkeys(re.findall(r"/docx/([A-Za-z0-9]{15,35})", text)))
    table_ids = list(dict.fromkeys(re.findall(r"\b(tbl[A-Za-z0-9]{10,24})\b", text)))
    # Bare token passed directly
    stripped = text.strip()
    if re.fullmatch(r"[A-Za-z0-9]{20,35}", stripped) and not (wiki_tokens or base_tokens or docx_tokens):
        base_tokens.append(stripped)
    return {
        "wiki": wiki_tokens,
        "base": base_tokens,
        "docx": docx_tokens,
        "tables": table_ids,
    }


def _resolve_base_tokens(target: str) -> tuple[list[str], list[str], list[dict[str, Any]]]:
    extracted = _extract_tokens_from_url_or_text(target)
    base_tokens = list(extracted["base"])
    hinted_tables = list(extracted["tables"])
    trace: list[dict[str, Any]] = []

    # Resolve wiki nodes
    for wt in extracted["wiki"]:
        resp = run_lark_json(["wiki", "+node-get", "--node-token", wt, "--as", "user", "--format", "json"])
        node = (resp.get("data") or {}).get("node") or resp.get("node") or resp.get("data") or {}
        obj_type = str(node.get("obj_type") or "")
        obj_token = str(node.get("obj_token") or "")
        title = str(node.get("title") or "")
        trace.append({"source_wiki": wt, "title": title, "obj_type": obj_type, "obj_token": obj_token})
        if obj_type in {"bitable", "base"} and obj_token and obj_token not in base_tokens:
            base_tokens.append(obj_token)
        elif obj_type in {"docx", "doc"} and obj_token and obj_token not in extracted["docx"]:
            extracted["docx"].append(obj_token)

    # Resolve docx documents to find embedded base / wiki links
    for dt in extracted["docx"]:
        doc_resp = run_lark_json(["docs", "+fetch", "--doc-id", dt, "--as", "user", "--format", "json"])
        raw_str = json.dumps(doc_resp, ensure_ascii=False)
        nested = _extract_tokens_from_url_or_text(raw_str)
        for bt in nested["base"]:
            if bt not in base_tokens:
                base_tokens.append(bt)
        for tid in nested["tables"]:
            if tid not in hinted_tables:
                hinted_tables.append(tid)
        for nwt in nested["wiki"][:10]:
            wresp = run_lark_json(["wiki", "+node-get", "--node-token", nwt, "--as", "user", "--format", "json"])
            wnode = (wresp.get("data") or {}).get("node") or wresp.get("node") or wresp.get("data") or {}
            if str(wnode.get("obj_type") or "") in {"bitable", "base"}:
                ot = str(wnode.get("obj_token") or "")
                if ot and ot not in base_tokens:
                    base_tokens.append(ot)
                    trace.append(
                        {"from_docx": dt, "nested_wiki": nwt, "title": wnode.get("title"), "base_token": ot}
                    )

    return base_tokens, hinted_tables, trace


def _heuristic_column_roles(fields: list[dict[str, Any]]) -> dict[str, Any]:
    names = [str(f.get("field_name") or f.get("name") or "") for f in fields]

    def pick_one(patterns: list[str]) -> str | None:
        for pat in patterns:
            for n in names:
                if re.search(pat, n, flags=re.IGNORECASE):
                    return n
        return None

    def pick_all(patterns: list[str]) -> list[str]:
        matched: list[str] = []
        for n in names:
            if any(re.search(pat, n, flags=re.IGNORECASE) for pat in patterns):
                matched.append(n)
        return matched

    return {
        "task_id_field": pick_one(
            [r"^题号$", r"题目\s*ID", r"论文\s*ID", r"任务\s*ID", r"^ID$", r"题目编号", r"task[_\s]*id", r"论文编号", r"^编号$"]
        ),
        "owner_field": pick_one([r"标注专家", r"负责人", r"出题人", r"专家", r"作者", r"领题人", r"owner"]),
        "package_attachment_field": pick_one(
            [r"完整提交包\.zip", r"^完整提交包$", r"提交包.*\.zip", r"题包附件", r"^提交附件$"]
        ),
        "aidp_link_field": pick_one([r"附件无法上传", r"附件太大", r"aidp", r"完整包链接", r"外部链接", r"网盘链接"]),
        "repair_status_field": pick_one([r"^返修状态$", r"修改状态", r"提交状态"]),
        "watch_status_fields": pick_all([r"质检结果", r"质检状态", r"终检结果", r"终检状态", r"评审结果", r"验收状态"]),
        "watch_reason_fields": pick_all([r"未通过理由", r"不通过原因", r"返修意见", r"质检反馈", r"终检.*原因", r"rebuttal"]),
        "watch_attachment_fields": pick_all([r"质检附件", r"质检报告", r"终检附件", r"终检报告", r"反馈附件"]),
    }


def _row_matches_owner(row: list[Any], owner_terms: list[str]) -> bool:
    if not owner_terms:
        return False
    dumped = json.dumps(row, ensure_ascii=False)
    return any(term and term in dumped for term in owner_terms)


def cmd_inspect(args: argparse.Namespace) -> int:
    auth = check_onboarding(verify_live=False)
    owner_terms: list[str] = []
    if args.owner:
        owner_terms.append(args.owner.strip())
    if auth.get("user_name"):
        owner_terms.append(str(auth["user_name"]))
    if auth.get("open_id"):
        owner_terms.append(str(auth["open_id"]))
    owner_terms = list(dict.fromkeys(t for t in owner_terms if t))

    base_tokens, hinted_tables, trace = _resolve_base_tokens(args.target)
    if not base_tokens:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "未能从输入链接或文档中解析出多维表格 base_token，请提供包含多维表的飞书 Wiki / Base / Docx 链接。",
                    "resolution_trace": trace,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 1

    bases_report: list[dict[str, Any]] = []
    for bt in base_tokens:
        tlist_resp = run_lark_json(["base", "+table-list", "--base-token", bt, "--as", "user", "--format", "json"])
        raw_tables = (
            (tlist_resp.get("data") or {}).get("items")
            or (tlist_resp.get("data") or {}).get("tables")
            or tlist_resp.get("tables")
            or []
        )
        tables_info: list[dict[str, Any]] = []
        for idx, tb in enumerate(raw_tables):
            tid = str(tb.get("table_id") or tb.get("id") or "")
            tname = str(tb.get("name") or "")
            rec_count = tb.get("records_count")
            if not tid:
                continue
            if rec_count == 0 and tid not in hinted_tables:
                tables_info.append(
                    {
                        "table_id": tid,
                        "table_name": tname,
                        "records_count": 0,
                        "looks_like_submission_table": False,
                        "skipped_reason": "records_count == 0 for current user",
                    }
                )
                continue
            if idx > 0:
                time.sleep(1.5)
            flist_resp = run_lark_json(
                ["base", "+field-list", "--base-token", bt, "--table-id", tid, "--as", "user", "--format", "json"]
            )
            fields = (
                (flist_resp.get("data") or {}).get("items")
                or (flist_resp.get("data") or {}).get("fields")
                or flist_resp.get("fields")
                or []
            )
            compact_fields = [
                {
                    "field_id": f.get("field_id") or f.get("id"),
                    "field_name": f.get("field_name") or f.get("name"),
                    "type": f.get("type"),
                    "multiple": f.get("multiple"),
                    "options": [
                        opt.get("name")
                        for opt in (f.get("options") or ((f.get("property") or {}).get("options")) or [])
                        if isinstance(opt, dict) and opt.get("name")
                    ],
                }
                for f in fields
                if isinstance(f, dict)
                and (f.get("field_name") or f.get("name") or "") not in {"", "无权限访问字段"}
            ]

            time.sleep(1.5)
            rlist = run_lark_json(
                [
                    "base",
                    "+record-list",
                    "--base-token",
                    bt,
                    "--table-id",
                    tid,
                    "--as",
                    "user",
                    "--format",
                    "json",
                    "--limit",
                    "200",
                ]
            )
            rdata = rlist.get("data") or {}
            col_names: list[str] = rdata.get("fields") or []
            rows = rdata.get("data") or []
            rids = rdata.get("record_id_list") or []

            # Supplement compact_fields with any visible column names returned by +record-list
            known_fnames = {cf["field_name"] for cf in compact_fields}
            for cn in col_names:
                if cn and cn != "无权限访问字段" and cn not in known_fnames:
                    compact_fields.append({"field_id": None, "field_name": cn, "type": "inferred_from_record_list"})

            roles = _heuristic_column_roles(compact_fields)
            looks_like_submission_table = bool(
                roles["package_attachment_field"]
                or roles["watch_status_fields"]
                or (tid in hinted_tables)
            )

            matched_records: list[dict[str, Any]] = []
            if looks_like_submission_table:
                t_field = roles["task_id_field"]
                for r_idx, row in enumerate(rows):
                    # Match owner terms OR if row-level permissions already scoped table to <=20 personal rows
                    if _row_matches_owner(row, owner_terms) or (0 < len(rows) <= 20 and not owner_terms):
                        rid = rids[r_idx] if r_idx < len(rids) else ""
                        task_val = ""
                        if t_field and t_field in col_names:
                            task_val = str(row[col_names.index(t_field)] or "")
                        elif row and isinstance(row[0], str):
                            task_val = row[0]
                        preview_cols = set(
                            filter(
                                None,
                                [
                                    roles["task_id_field"],
                                    roles["package_attachment_field"],
                                    roles["repair_status_field"],
                                    *roles["watch_status_fields"],
                                    *roles["watch_reason_fields"],
                                    *roles["watch_attachment_fields"],
                                ],
                            )
                        )
                        preview = {
                            col_names[c_i]: row[c_i]
                            for c_i in range(min(len(col_names), len(row)))
                            if col_names[c_i] in preview_cols
                        }
                        matched_records.append({"record_id": rid, "task_id": task_val, "preview": preview})

            tables_info.append(
                {
                    "table_id": tid,
                    "table_name": tname,
                    "records_count": rec_count,
                    "looks_like_submission_table": looks_like_submission_table,
                    "suggested_roles": roles,
                    "matched_owner_records": matched_records,
                    "fields": compact_fields,
                }
            )
        bases_report.append({"base_token": bt, "tables": tables_info})

    out = {
        "ok": True,
        "bound_user": {"user_name": auth.get("user_name"), "open_id": auth.get("open_id")},
        "owner_filter_terms": owner_terms,
        "resolution_trace": trace,
        "bases": bases_report,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_save_profile(args: argparse.Namespace) -> int:
    ws = args.workspace.expanduser().resolve()
    raw = args.profile_json.strip()
    if raw.startswith("@"):
        payload = json.loads(Path(raw[1:]).expanduser().read_text(encoding="utf-8"))
    else:
        payload = json.loads(raw)

    required_top = {"base_token", "tables"}
    if not isinstance(payload, dict) or not required_top.issubset(payload):
        raise SystemExit(f"watch_profile.json 必须包含顶层键 {sorted(required_top)}")

    profile_path = ws / ".watch" / "watch_profile.json"
    atomic_write_json(profile_path, payload, mode=0o600)
    print(json.dumps({"ok": True, "profile_path": str(profile_path)}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ins = sub.add_parser("inspect", help="Inspect Feishu URL/token and discover submission tables & user rows")
    p_ins.add_argument("target", help="Feishu Wiki/Docx/Base URL or base_token")
    p_ins.add_argument("--owner", help="Optional override owner name or open_id")
    p_ins.set_defaults(func=cmd_inspect)

    p_save = sub.add_parser("save-profile", help="Persist verified watch_profile.json under <workspace>/.watch/")
    p_save.add_argument("--workspace", type=Path, default=Path.cwd())
    p_save.add_argument("--profile-json", required=True, help="JSON string or @/path/to/profile.json")
    p_save.set_defaults(func=cmd_save_profile)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
