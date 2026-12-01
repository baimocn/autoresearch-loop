#!/usr/bin/env python3
"""Stage 3.1: Multi-Round QA Report Delta & Regression Analyzer (`report_delta.py`).

Compares a newly received platform QA report (JSON `report.json`, Markdown `static-feedback.md`,
or plain final-inspection text reason) against prior QA reports and file-level SHA-256 manifests
to classify every failure into one of 4 actionable buckets:

1. `REGRESSION_NEWLY_INTRODUCED` (🔴 本轮返修新引入的回归错误)
   - Prior round passed this check (or had no such failure) AND evidence files changed SHA-256!
2. `CARRYOVER_INCOMPLETE_FIX` (🟠 前轮未修透残留 / 多副本漏改)
   - Prior round already failed this check_id/rule and the failure persists.
3. `NEWLY_EXPOSED_LEGACY` (🟡 评审深挖或标准升级暴露的历史存量问题)
   - Prior round did not flag this check, AND the cited evidence files were untouched since last round.
4. `PLATFORM_OR_INSPECTION_FAULT` (🔵 平台侧或质检工具责任 / 环境偶发故障 — 严禁乱改包)
   - `responsibility` in `{"platform", "inspection"}` or text matches known infra pull/disk/scheduler faults.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any
import zipfile


def _zip_manifest(zip_path: Path | None) -> dict[str, str]:
    if zip_path is None or not zip_path.is_file() or not zipfile.is_zipfile(zip_path):
        return {}
    out: dict[str, str] = {}
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            h = hashlib.sha256()
            with zf.open(info) as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    h.update(block)
            out[info.filename.lstrip("./")] = h.hexdigest()
    return out


def _resolve_report_json(path: Path) -> Path | None:
    if path.is_file() and path.suffix.lower() == ".json":
        return path
    if path.is_dir():
        for cand in [path / "report.json", *sorted(path.rglob("report.json"))]:
            if cand.is_file():
                return cand
    return None


def _load_structured_report(path: Path) -> dict[str, Any]:
    # Support reading report.json or feedback.md directly from a downloaded Feishu .zip attachment
    if path.is_file() and zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            if any(Path(n).name == "local_preqa_identity.json" for n in names) or "local_preqa" in path.stem.lower():
                raise ValueError(
                    f"检测到传入了本地预检报告 ({path.name})：report_delta.py 仅用于对比平台官方质检报告，严禁与本地预检报告混用！"
                )
            json_cands = [n for n in names if Path(n).name == "report.json"]
            if json_cands:
                obj = json.loads(zf.read(json_cands[0]).decode("utf-8"))
                return _parse_json_report_obj(obj, f"{path}::{json_cands[0]}")
            md_cands = [
                n for n in names if Path(n).name.endswith(".md") or Path(n).name.endswith(".txt")
            ]
            if md_cands:
                raw_txt = zf.read(md_cands[0]).decode("utf-8", errors="replace")
                return _parse_text_report(raw_txt, f"{path}::{md_cands[0]}")

    rj = _resolve_report_json(path)
    if rj is not None:
        obj = json.loads(rj.read_text(encoding="utf-8"))
        return _parse_json_report_obj(obj, str(rj))

    txt_file = path
    if path.is_dir():
        md_cands = [*path.rglob("*feedback*.md"), *path.rglob("report.md"), *path.rglob("*.txt")]
        if md_cands:
            txt_file = md_cands[0]
    raw_txt = txt_file.read_text(encoding="utf-8") if txt_file.is_file() else ""
    return _parse_text_report(raw_txt, str(txt_file))


def _parse_json_report_obj(obj: dict[str, Any], source_label: str) -> dict[str, Any]:
    if obj.get("report_kind") == "LOCAL_ADVERSARIAL_PREQA" or obj.get("is_official_platform_report") is False:
        raise ValueError(
            f"检测到本地预检报告 JSON ({source_label})：report_delta.py 仅用于对比平台官方质检报告，严禁混用！"
        )
    manifest = {
        str(m["path"]): str(m["sha256"])
        for m in (obj.get("source_manifest") or [])
        if isinstance(m, dict) and m.get("path") and m.get("sha256")
    }
    check_results = {
        str(c["id"]): str(c.get("result") or c.get("status") or "")
        for c in (obj.get("checks") or [])
        if isinstance(c, dict) and c.get("id")
    }
    findings = list(obj.get("findings") or [])
    for iss in obj.get("inspection_issues") or []:
        if isinstance(iss, dict):
            findings.append({**iss, "responsibility": iss.get("responsibility", "inspection")})
    return {
        "kind": "json_report",
        "source_path": source_label,
        "version": obj.get("version"),
        "decision": obj.get("decision") or obj.get("result"),
        "timestamp": (
            obj.get("generated_at")
            or obj.get("timestamp")
            or (obj.get("review_job") or {}).get("finished_at")
            or (obj.get("review_job") or {}).get("created_at")
            or (obj.get("provenance") or {}).get("generated_at")
        ),
        "check_results": check_results,
        "findings": findings,
        "manifest": manifest,
    }


def _parse_text_report(raw_txt: str, source_label: str) -> dict[str, Any]:
    parsed_findings: list[dict[str, Any]] = []
    for idx, line in enumerate(raw_txt.splitlines(), start=1):
        m = re.match(r"^\s*[-*]\s*([A-Z]+-?[A-Z0-9]+(?:\s*/\s*[A-Z]+-?[A-Z0-9]+)*)\s*[：:]\s*(.+)$", line)
        if m:
            cids = [c.strip() for c in m.group(1).split("/")]
            parsed_findings.append(
                {
                    "check_id": cids[0],
                    "related_check_ids": cids,
                    "rule": "text_parsed",
                    "reason": m.group(2).strip(),
                    "remediation": "",
                    "evidence": [],
                    "responsibility": "author",
                    "line": idx,
                }
            )
    if not parsed_findings and raw_txt.strip():
        parsed_findings.append(
            {
                "check_id": "FINAL_OR_TEXT",
                "rule": "rollout_or_text",
                "reason": raw_txt.strip()[:1000],
                "remediation": "",
                "evidence": [],
                "responsibility": "author",
            }
        )
    return {
        "kind": "text_report",
        "source_path": source_label,
        "version": "text",
        "decision": "FAIL" if parsed_findings else "UNKNOWN",
        "check_results": {},
        "findings": parsed_findings,
        "manifest": {},
    }


def _strip_ref_pos(ev: str) -> str:
    return re.split(r":\d+|#", ev, maxsplit=1)[0].strip().lstrip("./")


def _is_platform_fault(finding: dict[str, Any]) -> bool:
    resp = str(finding.get("responsibility") or "author")
    if resp in {"platform", "inspection"}:
        return True
    reason = str(finding.get("reason") or "")
    # Known platform-side transient infra failures (not caused by bad Dockerfile source)
    if re.search(r"质检端未能完成|inspection_issue|pull access denied.*harbor-registry|宿主机磁盘已满|调度器内部异常", reason):
        return True
    return False


def _sort_key_for_prior(path: Path, loaded: dict[str, Any], orig_idx: int) -> tuple[int, float, int]:
    """Derive a chronological sort key (priority, epoch_or_rank, orig_idx) for a prior report.
    Prefers explicit ISO timestamp inside JSON report; falls back to file mtime."""
    ts_raw = loaded.get("timestamp")
    if isinstance(ts_raw, str) and ts_raw.strip():
        try:
            iso = ts_raw.strip().replace("Z", "+00:00")
            dt = datetime.fromisoformat(iso)
            return (0, dt.timestamp(), orig_idx)
        except Exception:
            pass
    try:
        return (1, path.stat().st_mtime, orig_idx)
    except OSError:
        return (2, float(orig_idx), orig_idx)


def analyze_delta(
    current_path: Path,
    prior_paths: list[Path],
    prev_zip: Path | None = None,
    curr_zip: Path | None = None,
    preserve_order: bool = False,
) -> dict[str, Any]:
    curr = _load_structured_report(current_path)
    loaded_priors = [(p, _load_structured_report(p), i) for i, p in enumerate(prior_paths)]
    if not preserve_order and len(loaded_priors) > 1:
        loaded_priors.sort(key=lambda item: _sort_key_for_prior(item[0], item[1], item[2]))
    priors = [item[1] for item in loaded_priors]
    latest_prior = priors[-1] if priors else None

    prev_manifest = (latest_prior["manifest"] if latest_prior and latest_prior["manifest"] else None) or _zip_manifest(prev_zip)
    curr_manifest = curr["manifest"] or _zip_manifest(curr_zip)

    changed_files: set[str] = set()
    added_files: set[str] = set()
    removed_files: set[str] = set()
    if prev_manifest and curr_manifest:
        all_paths = set(prev_manifest) | set(curr_manifest)
        for p in all_paths:
            if p not in prev_manifest:
                added_files.add(p)
                changed_files.add(p)
            elif p not in curr_manifest:
                removed_files.add(p)
            elif prev_manifest[p] != curr_manifest[p]:
                changed_files.add(p)

    prior_failed_checks: set[str] = set()
    all_historical_failed_checks: set[str] = set()
    if latest_prior:
        for cid, res in latest_prior["check_results"].items():
            if res in {"不通过", "FAIL", "fail"}:
                prior_failed_checks.add(cid)
        for f in latest_prior["findings"]:
            if f.get("check_id"):
                prior_failed_checks.add(str(f["check_id"]))
    for pr in priors:
        for cid, res in pr["check_results"].items():
            if res in {"不通过", "FAIL", "fail"}:
                all_historical_failed_checks.add(cid)
        for f in pr["findings"]:
            if f.get("check_id"):
                all_historical_failed_checks.add(str(f["check_id"]))

    classified: list[dict[str, Any]] = []
    counts = {
        "REGRESSION_NEWLY_INTRODUCED": 0,
        "CARRYOVER_INCOMPLETE_FIX": 0,
        "NEWLY_EXPOSED_LEGACY": 0,
        "PLATFORM_OR_INSPECTION_FAULT": 0,
    }

    # Collapse multi-check_id fan-out findings that share identical root-cause `code` + `reason` (0.5.6-current.2)
    grouped_findings: list[dict[str, Any]] = []
    by_root_cause: dict[tuple[str, str], dict[str, Any]] = {}
    for f in curr["findings"]:
        cid = str(f.get("check_id") or "UNKNOWN")
        f_code = str(f.get("code") or "")
        reason_str = str(f.get("reason") or "")
        root_key = (f_code or str(f.get("rule") or ""), reason_str) if len(reason_str) > 20 else (f"{cid}:{f_code}", reason_str)
        existing = by_root_cause.get(root_key)
        if existing is not None:
            rel_ids: list[str] = existing.setdefault("aggregated_check_ids", [existing["check_id"]])
            if cid not in rel_ids:
                rel_ids.append(cid)
            continue
        entry_copy = dict(f)
        entry_copy["check_id"] = cid
        entry_copy["aggregated_check_ids"] = list(dict.fromkeys([cid, *[str(x) for x in (f.get("related_check_ids") or []) if x]]))
        by_root_cause[root_key] = entry_copy
        grouped_findings.append(entry_copy)

    for f in grouped_findings:
        cid = str(f.get("check_id") or "UNKNOWN")
        agg_cids: list[str] = f.get("aggregated_check_ids") or [cid]
        reason_str = str(f.get("reason") or "")

        ev_list = list(dict.fromkeys(str(e) for e in (f.get("evidence") or [])))
        ev_files = list(dict.fromkeys(_strip_ref_pos(e) for e in ev_list if _strip_ref_pos(e)))
        touched_ev = [ef for ef in ev_files if ef in changed_files]

        # Identify whether reason explicitly names a primary defective implementation file (first path-like token in reason)
        m_primary = re.match(r"^\s*`?((?:workspace/harbor_task/)?[A-Za-z0-9_./-]+\.[A-Za-z0-9]+)", reason_str)
        primary_rel = ""
        if m_primary:
            raw_prim = m_primary.group(1).lstrip("./")
            primary_rel = raw_prim if raw_prim.startswith("workspace/") or "/" not in raw_prim else f"workspace/harbor_task/{raw_prim}"

        if _is_platform_fault(f):
            cat = "PLATFORM_OR_INSPECTION_FAULT"
            rationale = "责任归属为平台/质检端或属基础设施瞬态异常，严禁盲目改动已合规模板破坏基线。"
        elif latest_prior is None:
            cat = "NEWLY_EXPOSED_LEGACY"
            rationale = "首轮质检报告基线项（无前序报告对比）。"
        elif any(c in prior_failed_checks for c in agg_cids):
            hit_prior = [c for c in agg_cids if c in prior_failed_checks]
            cat = "CARRYOVER_INCOMPLETE_FIX"
            rationale = (
                f"上一轮检查项 `{','.join(hit_prior)}` 即为未通过；"
                + (f"虽修改了 {touched_ev} 但问题仍未彻底消除或遗漏了关联副本。" if touched_ev else "关联证据文件在上轮返修中未被触达。")
            )
        elif not prev_manifest:
            cat = "NEWLY_EXPOSED_LEGACY"
            rationale = (
                f"上一轮 `{cid}` 未报错；未提供上轮题包清单（`--prev-zip`），无法证实所涉文件在上轮发生变动，按新暴露存量项归类。"
            )
        elif touched_ev:
            if primary_rel and primary_rel in prev_manifest and primary_rel not in changed_files:
                cat = "NEWLY_EXPOSED_LEGACY"
                rationale = (
                    f"上一轮 `{cid}` 未报错；虽然关联参照文件 {touched_ev} 在上轮有修改，"
                    f"但报告首句指名的主缺陷文件 `{primary_rel}` 与上轮 SHA-256 完全一致（属前置阻断扫清后新暴露的存量双端漂移）。"
                )
            else:
                cat = "REGRESSION_NEWLY_INTRODUCED"
                rationale = f"上一轮 `{cid}` 通过，本轮首次失败，且证据指向的上轮改动文件 {touched_ev} 发生了变更！"
        else:
            cat = "NEWLY_EXPOSED_LEGACY"
            rationale = f"上一轮 `{cid}` 未报错，且所涉文件 {ev_files} 未在上轮修改集中，属深挖暴露的历史存量问题。"

        counts[cat] += 1
        classified.append(
            {
                "category": cat,
                "check_id": cid,
                "related_check_ids": agg_cids,
                "code": f.get("code"),
                "rule": f.get("rule"),
                "responsibility": f.get("responsibility", "author"),
                "reason": reason_str,
                "remediation": f.get("remediation"),
                "evidence": ev_list,
                "touched_evidence_files": touched_ev,
                "classification_rationale": rationale,
            }
        )

    # Check which prior failures were successfully resolved!
    curr_failed_checks = {str(f.get("check_id")) for f in curr["findings"] if f.get("check_id")}
    resolved_checks = sorted(prior_failed_checks - curr_failed_checks)

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "current_report": curr["source_path"],
        "prior_reports": [p["source_path"] for p in priors],
        "current_decision": curr["decision"],
        "manifest_diff": {
            "compared": bool(prev_manifest and curr_manifest),
            "changed_or_added_files": sorted(changed_files),
            "removed_files": sorted(removed_files),
        },
        "resolved_check_ids_since_last_round": resolved_checks,
        "category_counts": counts,
        "items": classified,
    }


def render_delta_md(result: dict[str, Any]) -> str:
    c = result["category_counts"]
    lines = [
        "# 质检报告多轮对比与回归定性分析（Step 1）",
        "",
        f"- **最新报告**: `{result['current_report']}`（结论：`{result['current_decision']}`）",
        f"- **对比历史轮数**: `{len(result['prior_reports'])}`",
        f"- **上轮已成功消除项**: `{', '.join(result['resolved_check_ids_since_last_round']) or '无'}`",
        f"- **定性汇总**: 🔴 新引入回归=`{c['REGRESSION_NEWLY_INTRODUCED']}` | 🟠 前轮未修透=`{c['CARRYOVER_INCOMPLETE_FIX']}` | 🟡 新暴露存量=`{c['NEWLY_EXPOSED_LEGACY']}` | 🔵 平台/质检侧异常=`{c['PLATFORM_OR_INSPECTION_FAULT']}`",
        "",
    ]
    if result["manifest_diff"]["compared"]:
        ch = result["manifest_diff"]["changed_or_added_files"]
        lines.append(f"- **距上轮实际变动文件数**: `{len(ch)}` -> `{ch[:12]}`")
        lines.append("")

    badge = {
        "REGRESSION_NEWLY_INTRODUCED": "🔴 新引入回归",
        "CARRYOVER_INCOMPLETE_FIX": "🟠 前轮未修透",
        "NEWLY_EXPOSED_LEGACY": "🟡 新暴露存量",
        "PLATFORM_OR_INSPECTION_FAULT": "🔵 平台侧故障(勿改包)",
    }
    for idx, item in enumerate(result["items"], start=1):
        ev = "；".join(f"`{e}`" for e in item["evidence"]) or "无显式文件行号"
        cids_str = " / ".join(item.get("related_check_ids") or [item["check_id"]])
        code_sfx = f" · `{item['code']}`" if item.get("code") else ""
        lines.extend(
            [
                f"## {idx}. [{badge[item['category']]}] `{cids_str}` ({item.get('rule') or 'N/A'}{code_sfx})",
                f"- **定性依据**: {item['classification_rationale']}",
                f"- **报告原因**: {item['reason']}",
                f"- **平台建议修改**: {item.get('remediation') or '按最小可行面定位修复'}",
                f"- **证据位置**: {ev}",
                "",
            ]
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("current", type=Path, help="New report.json, report dir, or feedback.md")
    parser.add_argument("--prior", nargs="*", type=Path, default=[], help="Prior round report paths (auto-sorted chronologically unless --preserve-order)")
    parser.add_argument("--preserve-order", action="store_true", help="Keep exact caller-supplied --prior order without timestamp sorting")
    parser.add_argument("--prev-zip", type=Path, help="Optional prior submitted .zip if report lacks source_manifest")
    parser.add_argument("--curr-zip", type=Path, help="Optional current submitted .zip if report lacks source_manifest")
    parser.add_argument("--out-dir", type=Path, help="Optional output directory for delta_analysis.{json,md}")
    args = parser.parse_args(argv)

    res = analyze_delta(
        args.current,
        args.prior,
        prev_zip=args.prev_zip,
        curr_zip=args.curr_zip,
        preserve_order=args.preserve_order,
    )
    md = render_delta_md(res)
    if args.out_dir:
        out = args.out_dir.expanduser().resolve()
        out.mkdir(parents=True, exist_ok=True)
        (out / "delta_analysis.json").write_text(json.dumps(res, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (out / "delta_analysis.md").write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
