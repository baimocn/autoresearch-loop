#!/usr/bin/env python3
"""Stage 3.3: Pre-Upload Minimal-Surface & Dual-Gate Verifier (`verify_minimal_fix.py`, v4.1).

Verifies that a repaired bundle directory or `.zip`:
1. Touches ONLY the intended minimal surface relative to `--prev-bundle` (no accidental file drift,
   no violation of `--allowed-files`, and zero modification to frozen evidence trajectories/rewards
   unless explicitly unlocked);
2. Safely extracts archives (Zip-Slip protected) and reuses already-unpacked directories (eliminating
   double unzipping of 1.7GB+ archives!);
3. Contains zero build/editor junk (`__pycache__`, `.pyc`, `.DS_Store`, `.bak`, multiple `task.toml`,
   or `.sh` CRLF line endings);
4. Passes syntax validation (`py_compile`, `bash -n`, JSON & TOML parsing) on all task & modified files;
5. Runs `adversarial-engineering-qa/gates/run_all_gates.py` (L0 official inner core + L1 5 outer gates)
   and confirms `0` P0 blockers and `0` newly introduced gate regressions vs `--prev-bundle`!
"""
from __future__ import annotations

import argparse
from collections import Counter
import fnmatch
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import py_compile
import subprocess
import sys
import tempfile
from typing import Any
import zipfile

THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from lark_client import safe_extract_zip

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

FORBIDDEN_JUNK_PATTERNS = [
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


def _is_frozen_evidence_path(rel_posix: str) -> bool:
    """Robustly detect frozen historical trajectories, raw run logs, & original reward/result files."""
    p = PurePosixPath(rel_posix)
    parts = p.parts
    if not parts:
        return False
    if parts[0] in {"expert_evidence", "optimization_evidence"}:
        name = p.name.lower()
        if name.startswith("trajectory") or name in {"reward.json", "reward.txt", "train.log", "run.log", "result.json"}:
            return True
    return False


def _find_qa_gate_runner() -> Path | None:
    candidates: list[Path] = []
    if os.environ.get("AUTORESEARCH_QA_DIR"):
        candidates.append(Path(os.environ["AUTORESEARCH_QA_DIR"]).expanduser() / "gates" / "run_all_gates.py")
    candidates.extend(
        [
            Path(__file__).resolve().parents[2] / "adversarial-engineering-qa" / "gates" / "run_all_gates.py",
            Path.cwd() / ".agents" / "skills" / "adversarial-engineering-qa" / "gates" / "run_all_gates.py",
            Path.home() / ".agents" / "skills" / "adversarial-engineering-qa" / "gates" / "run_all_gates.py",
            Path.home() / ".gemini" / "antigravity" / "skills" / "adversarial-engineering-qa" / "gates" / "run_all_gates.py",
        ]
    )
    for c in candidates:
        if c.is_file():
            return c.resolve()
    return None


def _find_preqa_packer() -> Path | None:
    runner = _find_qa_gate_runner()
    if runner is not None:
        cand = runner.parents[1] / "scripts" / "local_preqa_pack.py"
        if cand.is_file():
            return cand.resolve()
    return None


def _bundle_hashes(target: Path) -> tuple[dict[str, str], Path, tempfile.TemporaryDirectory[str] | None]:
    tmp: tempfile.TemporaryDirectory[str] | None = None
    if target.is_dir():
        root = target.resolve()
    elif zipfile.is_zipfile(target):
        tmp = tempfile.TemporaryDirectory(prefix="ar_verify_")
        root = Path(tmp.name) / "unpacked"
        safe_extract_zip(target, root)
    else:
        raise ValueError(f"Unsupported bundle target: {target}")

    entries = [p for p in root.iterdir() if p.name != "__MACOSX"]
    if len(entries) == 1 and entries[0].is_dir() and not (root / "workspace").exists() and (entries[0] / "workspace").exists():
        root = entries[0]

    hashes: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_symlink() or not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        h = hashlib.sha256()
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        hashes[rel] = h.hexdigest()
    return hashes, root, tmp


def _syntax_check_files(root: Path, rel_paths: list[str]) -> list[str]:
    errors: list[str] = []
    for rel in rel_paths:
        fpath = root / rel
        if not fpath.is_file():
            continue
        suf = fpath.suffix.lower()
        try:
            if suf == ".py":
                compile(fpath.read_bytes(), str(fpath), "exec")
            elif suf in {".sh", ".bash"}:
                if b"\r\n" in fpath.read_bytes():
                    errors.append(f"{rel}: 含 Windows CRLF (\\r\\n) 换行符，Linux 容器将报错")
                proc = subprocess.run(["bash", "-n", str(fpath)], capture_output=True, text=True, check=False)
                if proc.returncode != 0:
                    errors.append(f"{rel}: bash -n 语法错误: {proc.stderr.strip()}")
            elif suf == ".json":
                json.loads(fpath.read_text(encoding="utf-8"))
            elif suf == ".toml" and tomllib is not None:
                tomllib.loads(fpath.read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append(f"{rel}: 语法/解析校验失败: {exc}")
    return errors


def _gate_sig(f: dict[str, Any]) -> str:
    """Line-number-invariant finding signature so line shifts in edited files do NOT cause false regressions."""
    ev0 = str((f.get("evidence") or [""])[0])
    ev_file = ev0.split(":", 1)[0]
    return f"{f.get('gate')}|{f.get('check_id')}|{f.get('rule')}|{f.get('title')}|{ev_file}"


def verify_repair(
    candidate: Path,
    prev_bundle: Path | None,
    allowed_files: list[str] | None,
    allow_frozen_edits: bool,
    out_dir: Path,
    preqa_zip: Path | None = None,
    require_preqa: bool = False,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    cand_hashes, cand_root, cand_tmp = _bundle_hashes(candidate)
    prev_hashes: dict[str, str] = {}
    prev_root: Path | None = None
    prev_tmp: tempfile.TemporaryDirectory[str] | None = None

    try:
        if prev_bundle is not None:
            prev_hashes, prev_root, prev_tmp = _bundle_hashes(prev_bundle)

        issues: list[str] = []

        # 1. Junk & multiple task.toml check
        for rel in cand_hashes:
            if any(fnmatch.fnmatch(rel, pat) for pat in FORBIDDEN_JUNK_PATTERNS):
                issues.append(f"存在禁止打入提交包的临时/缓存文件: `{rel}`")
        task_tomls = [r for r in cand_hashes if Path(r).name == "task.toml"]
        if task_tomls != ["workspace/harbor_task/task.toml"]:
            issues.append(f"全包 task.toml 必须唯一且位于 workspace/harbor_task/task.toml，当前为: {task_tomls}")

        # 2. Minimal surface diff vs prev_bundle
        modified: list[str] = []
        added: list[str] = []
        removed: list[str] = []
        if prev_hashes:
            for rel in sorted(set(prev_hashes) | set(cand_hashes)):
                if rel not in prev_hashes:
                    added.append(rel)
                elif rel not in cand_hashes:
                    removed.append(rel)
                elif prev_hashes[rel] != cand_hashes[rel]:
                    modified.append(rel)

            all_touched = sorted(set(modified) | set(added) | set(removed))
            if allowed_files:
                allowed_norm = {a.lstrip("./") for a in allowed_files}
                unexpected = [p for p in all_touched if p not in allowed_norm]
                if unexpected:
                    issues.append(f"超出最小可行面修复白名单的文件变更: {unexpected}")

            if not allow_frozen_edits:
                for p in all_touched:
                    if _is_frozen_evidence_path(p):
                        issues.append(f"触碰了冻结历史轨迹或原始分数文件（严禁篡改原始运行证据）: `{p}`")

            # Detect whole-file CRLF <-> LF flip noise on non-shell / non-Dockerfile modified files
            line_ending_warnings: list[str] = []
            if prev_root is not None:
                for p in modified:
                    fp_new = cand_root / p
                    fp_old = prev_root / p
                    if fp_new.suffix.lower() in {".sh", ".bash"} or fp_new.name == "Dockerfile":
                        continue
                    if fp_new.is_file() and fp_old.is_file() and fp_new.stat().st_size < 2_000_000:
                        b_old = fp_old.read_bytes()
                        b_new = fp_new.read_bytes()
                        if b"\x00" not in b_new and (b"\r\n" in b_old) != (b"\r\n" in b_new):
                            old_le = "CRLF" if b"\r\n" in b_old else "LF"
                            new_le = "CRLF" if b"\r\n" in b_new else "LF"
                            line_ending_warnings.append(
                                f"{p}: 整文件行尾由 {old_le} 翻转为 {new_le}，会产生全篇 diff 噪音（建议保留原文件行尾）"
                            )
        else:
            line_ending_warnings = []
            all_touched = sorted(p for p in cand_hashes if p.startswith("workspace/harbor_task/"))

        # 3. Syntax & CRLF check on all touched + active harbor_task scripts
        syntax_targets = sorted(
            set(all_touched) | {p for p in cand_hashes if p.startswith("workspace/harbor_task/")}
        )
        syntax_errors = _syntax_check_files(cand_root, syntax_targets)
        issues.extend(syntax_errors)

        # 4. Run adversarial-engineering-qa L0+L1 gates directly on unpacked dirs (zero double unzip!)
        gate_runner = _find_qa_gate_runner()
        gate_summary: dict[str, Any] = {"executed": False}
        if gate_runner is not None:
            no_bc_env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
            cand_gate_dir = out_dir / "candidate_gates"
            subprocess.run(
                [sys.executable, "-B", str(gate_runner), str(cand_root), "--out-dir", str(cand_gate_dir)],
                capture_output=True,
                text=True,
                check=False,
                env=no_bc_env,
            )
            cand_rep_path = cand_gate_dir / "qa_gate_report.json"
            if cand_rep_path.is_file():
                cand_rep = json.loads(cand_rep_path.read_text(encoding="utf-8"))
                gate_summary = {
                    "executed": True,
                    "verdict": cand_rep["gate_verdict"],
                    "severity_counts": cand_rep["severity_counts"],
                    "static_056_verdict": cand_rep.get("static_056_verdict", cand_rep["gate_verdict"]),
                    "static_056_counts": cand_rep.get("static_056_counts", cand_rep["severity_counts"]),
                    "rollout_rev689_verdict": cand_rep.get("rollout_rev689_verdict"),
                    "rollout_rev689_counts": cand_rep.get("rollout_rev689_counts", {"P0": 0, "P1": 0, "P2": 0}),
                    "new_gate_regressions": [],
                }
                if cand_rep["severity_counts"]["P0"] > 0:
                    p0_titles = [f["title"] for f in cand_rep["findings"] if f["severity"] == "P0"]
                    issues.append(f"质检硬闸门仍存在 P0 阻断项: {p0_titles}")

                if prev_root is not None:
                    prev_gate_dir = out_dir / "previous_gates"
                    subprocess.run(
                        [sys.executable, "-B", str(gate_runner), str(prev_root), "--out-dir", str(prev_gate_dir)],
                        capture_output=True,
                        text=True,
                        check=False,
                        env=no_bc_env,
                    )
                    prev_rep_path = prev_gate_dir / "qa_gate_report.json"
                    if prev_rep_path.is_file():
                        prev_rep = json.loads(prev_rep_path.read_text(encoding="utf-8"))
                        prev_counts = Counter(_gate_sig(f) for f in prev_rep.get("findings", []))
                        cand_list = cand_rep.get("findings", [])
                        cand_counts = Counter(_gate_sig(f) for f in cand_list)
                        added_counts = cand_counts - prev_counts
                        seen_added: Counter[str] = Counter()
                        new_regs: list[dict[str, Any]] = []
                        for f in cand_list:
                            sig = _gate_sig(f)
                            if seen_added[sig] < added_counts[sig]:
                                new_regs.append(f)
                                seen_added[sig] += 1
                        gate_summary["new_gate_regressions"] = new_regs
                        if new_regs:
                            issues.append(f"相比上一版提交包新引入了 {len(new_regs)} 项闸门回归告警: {[r['title'] for r in new_regs]}")

        # 5. Verify `<task>_local_preqa_*.zip` Proof-of-Review receipt when provided or required
        preqa_summary: dict[str, Any] = {"checked": False}
        if preqa_zip is not None or require_preqa:
            if preqa_zip is None:
                preqa_summary = {"checked": True, "valid": False, "reasons": ["未传入 --preqa-zip 本地预检报告压缩包"]}
                issues.append("缺少必填的本地预检报告压缩包（--preqa-zip <task>_local_preqa_*.zip）")
            else:
                packer = _find_preqa_packer()
                if packer is None:
                    preqa_summary = {"checked": True, "valid": False, "reasons": ["未找到 local_preqa_pack.py"]}
                    issues.append("未找到 adversarial-engineering-qa/scripts/local_preqa_pack.py 验卷器")
                else:
                    proc_r = subprocess.run(
                        [sys.executable, "-B", str(packer), "verify-receipt", str(cand_root), "--preqa-zip", str(preqa_zip)],
                        capture_output=True,
                        text=True,
                        check=False,
                        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                    )
                    try:
                        preqa_summary = {"checked": True, **json.loads(proc_r.stdout)}
                    except Exception:
                        preqa_summary = {"checked": True, "valid": False, "reasons": [proc_r.stderr.strip() or proc_r.stdout.strip()]}
                    if not preqa_summary.get("valid"):
                        for r in preqa_summary.get("reasons", ["本地预检凭条校验未通过"]):
                            issues.append(f"[本地预检凭条阻断] {r}")

        passed = len(issues) == 0
        result = {
            "passed": passed,
            "candidate": str(candidate.resolve()),
            "prev_bundle": str(prev_bundle.resolve()) if prev_bundle else None,
            "diff": {
                "modified": modified,
                "added": added,
                "removed": removed,
                "total_touched": len(modified) + len(added) + len(removed),
                "line_ending_warnings": line_ending_warnings,
            },
            "qa_gates": gate_summary,
            "local_preqa_receipt": preqa_summary,
            "blocking_issues": issues,
        }
        (out_dir / "verify_report.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return result
    finally:
        if cand_tmp is not None:
            cand_tmp.cleanup()
        if prev_tmp is not None:
            prev_tmp.cleanup()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path, help="Repaired bundle directory or .zip")
    parser.add_argument("--prev-bundle", type=Path, help="Previous submitted .zip for minimal-surface diff & regression check")
    parser.add_argument("--allowed-files", nargs="*", help="Explicit relative file paths allowed to change")
    parser.add_argument("--allow-frozen-edits", action="store_true", help="Unlock frozen trajectory/reward check if explicitly required")
    parser.add_argument("--preqa-zip", type=Path, default=None, help="Path to `<task>_local_preqa_<ver>_<ts>.zip` report archive")
    parser.add_argument("--require-preqa", action="store_true", help="Require valid `<task>_local_preqa_*.zip` receipt to pass")
    parser.add_argument("--out-dir", type=Path, required=True, help="Directory to store verification artifacts")
    args = parser.parse_args(argv)

    res = verify_repair(
        candidate=args.candidate,
        prev_bundle=args.prev_bundle,
        allowed_files=args.allowed_files,
        allow_frozen_edits=args.allow_frozen_edits,
        out_dir=args.out_dir.expanduser().resolve(),
        preqa_zip=args.preqa_zip,
        require_preqa=args.require_preqa,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
