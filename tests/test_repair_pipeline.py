#!/usr/bin/env python3
"""Comprehensive v4.1 regression test suite for `autoresearch-loop`."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = SKILL_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from lark_client import safe_extract_zip
from publish_submission import clean_pack_directory
from report_delta import analyze_delta
from verify_minimal_fix import verify_repair


class TestRepairPipelineV41(unittest.TestCase):
    def test_zip_slip_blocked_in_lark_client(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            evil = p / "evil_report.zip"
            with zipfile.ZipFile(evil, "w") as zf:
                zf.writestr("../../pwn.txt", "x")
            with self.assertRaises(ValueError):
                safe_extract_zip(evil, p / "out")

    def test_delta_reads_raw_zip_report_and_classifies_4_categories(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            r1 = {
                "version": "0.5.6-current.1",
                "decision": "FAIL",
                "checks": [
                    {"id": "QA11", "result": "通过"},
                    {"id": "H04", "result": "不通过"},
                    {"id": "G03", "result": "通过"},
                ],
                "findings": [
                    {
                        "check_id": "H04",
                        "rule": "reward_protocol",
                        "responsibility": "author",
                        "reason": "双 reward 文件冲突",
                        "evidence": ["workspace/harbor_task/tests/grader.py:10"],
                    }
                ],
                "source_manifest": [
                    {"path": "workspace/harbor_task/tests/grader.py", "sha256": "aaa111"},
                    {"path": "workspace/harbor_task/instruction.md", "sha256": "bbb222"},
                ],
            }
            r2 = {
                "version": "0.5.6-current.1",
                "decision": "FAIL",
                "checks": [
                    {"id": "QA11", "result": "不通过"},
                    {"id": "H04", "result": "不通过"},
                    {"id": "G03", "result": "不通过"},
                ],
                "findings": [
                    {
                        "check_id": "QA11",
                        "rule": "task_contract",
                        "responsibility": "author",
                        "reason": "上轮修改 grader.py 新引入未公开守卫",
                        "evidence": ["workspace/harbor_task/tests/grader.py:55"],
                    },
                    {
                        "check_id": "H04",
                        "rule": "reward_protocol",
                        "responsibility": "author",
                        "reason": "双 reward 仍未修净",
                        "evidence": ["workspace/harbor_task/tests/grader.py:10"],
                    },
                    {
                        "check_id": "G03",
                        "rule": "reference_calibration",
                        "responsibility": "author",
                        "reason": "未改动题面中的历史校准问题",
                        "evidence": ["workspace/harbor_task/instruction.md:12"],
                    },
                    {
                        "check_id": "H03",
                        "rule": "harbor_format",
                        "responsibility": "platform",
                        "reason": "平台镜像仓库瞬时超时",
                        "evidence": [],
                    },
                ],
                "source_manifest": [
                    {"path": "workspace/harbor_task/tests/grader.py", "sha256": "aaa999_changed"},
                    {"path": "workspace/harbor_task/instruction.md", "sha256": "bbb222"},
                ],
            }
            (p / "r1.json").write_text(json.dumps(r1), encoding="utf-8")
            # Pack r2 directly into a raw Feishu-style .zip attachment!
            r2_zip = p / "feishu_report_r2.zip"
            with zipfile.ZipFile(r2_zip, "w") as zf:
                zf.writestr("auto0340/report.json", json.dumps(r2))

            res = analyze_delta(r2_zip, [p / "r1.json"])
            by_cid = {item["check_id"]: item["category"] for item in res["items"]}
            self.assertEqual(by_cid["QA11"], "REGRESSION_NEWLY_INTRODUCED")
            self.assertEqual(by_cid["H04"], "CARRYOVER_INCOMPLETE_FIX")
            self.assertEqual(by_cid["G03"], "NEWLY_EXPOSED_LEGACY")
            self.assertEqual(by_cid["H03"], "PLATFORM_OR_INSPECTION_FAULT")

    def test_pack_blocks_crlf_sets_exec_and_verify_blocks_frozen_edits(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            src = p / "src"
            ht = src / "workspace" / "harbor_task"
            (ht / "environment").mkdir(parents=True)
            (ht / "tests").mkdir(parents=True)
            (ht / "solution").mkdir(parents=True)
            (src / "expert_evidence" / "trial1").mkdir(parents=True)
            (src / "expert_evidence" / "trial1" / "reward.json").write_text('{"reward": 0.4}', encoding="utf-8")
            (ht / "task.toml").write_text("[agent]\ntimeout_sec = 600\n[verifier]\ntimeout_sec = 300\n", encoding="utf-8")
            (ht / "instruction.md").write_text("# Task\nSolve `/workspace/solution/ans.py`.\n", encoding="utf-8")
            (ht / "environment" / "Dockerfile").write_text("FROM ubuntu:22.04\nCOPY starter/ /workspace/starter/\n", encoding="utf-8")
            (ht / "tests" / "test.sh").write_text("#!/usr/bin/env bash\nset -euo pipefail\nrm -f /logs/verifier/reward.json\npython3 /tests/g.py\n", encoding="utf-8")
            (ht / "tests" / "g.py").write_text("import json, math, pathlib\nassert pathlib.Path('/workspace/solution/ans.py').is_file()\ns=0.5\nassert math.isfinite(s)\nopen('/logs/verifier/reward.json','w').write(json.dumps({'reward':s}))\n", encoding="utf-8")
            solve_sh = ht / "solution" / "solve.sh"
            solve_sh.write_text("#!/usr/bin/env bash\necho 'x=1' > /workspace/solution/ans.py\n", encoding="utf-8")
            os.chmod(solve_sh, 0o644)  # non-executable -> pack must auto chmod +x

            v1_zip = p / "task-v1.zip"
            pack_info = clean_pack_directory(src, v1_zip)
            self.assertTrue(pack_info["ok"])
            self.assertTrue(bool(solve_sh.stat().st_mode & 0o111))

            # Tamper with frozen expert_evidence reward.json -> verify_repair must block!
            (src / "expert_evidence" / "trial1" / "reward.json").write_text('{"reward": 0.9}', encoding="utf-8")
            bad_frozen = verify_repair(
                candidate=src,
                prev_bundle=v1_zip,
                allowed_files=None,
                allow_frozen_edits=False,
                out_dir=p / "verify_frozen",
            )
            self.assertFalse(bad_frozen["passed"])
            self.assertTrue(any("冻结" in i for i in bad_frozen["blocking_issues"]))

            # Inject CRLF into solve.sh -> clean_pack_directory must abort!
            solve_sh.write_bytes(b"#!/usr/bin/env bash\r\necho 'x=1'\r\n")
            with self.assertRaises(SystemExit):
                clean_pack_directory(src, p / "task-v2-bad.zip")

    def test_delta_auto_sorts_out_of_order_prior_reports_by_timestamp(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            r_old = {
                "version": "0.5.6-current.1",
                "generated_at": "2026-11-26T10:00:00Z",
                "decision": "FAIL",
                "checks": [{"id": "QA11", "result": "不通过"}],
                "findings": [{"check_id": "QA11", "rule": "task_contract", "reason": "old"}],
                "source_manifest": [{"path": "a.py", "sha256": "111"}],
            }
            r_mid = {
                "version": "0.5.6-current.1",
                "generated_at": "2026-11-27T10:00:00Z",
                "decision": "FAIL",
                "checks": [{"id": "QA11", "result": "通过"}],
                "findings": [],
                "source_manifest": [{"path": "a.py", "sha256": "222"}],
            }
            r_cur = {
                "version": "0.5.6-current.1",
                "generated_at": "2026-11-28T10:00:00Z",
                "decision": "FAIL",
                "checks": [{"id": "QA11", "result": "不通过"}],
                "findings": [{"check_id": "QA11", "rule": "task_contract", "reason": "regressed", "evidence": ["a.py:1"]}],
                "source_manifest": [{"path": "a.py", "sha256": "333"}],
            }
            (p / "r_old.json").write_text(json.dumps(r_old), encoding="utf-8")
            (p / "r_mid.json").write_text(json.dumps(r_mid), encoding="utf-8")
            (p / "r_cur.json").write_text(json.dumps(r_cur), encoding="utf-8")

            # Deliberately pass priors in WRONG order [r_mid, r_old]: auto-sort must pick r_mid as latest prior!
            res = analyze_delta(p / "r_cur.json", [p / "r_mid.json", p / "r_old.json"])
            self.assertTrue(res["prior_reports"][-1].endswith("r_mid.json"))
            self.assertEqual(res["items"][0]["category"], "REGRESSION_NEWLY_INTRODUCED")


if __name__ == "__main__":
    unittest.main()
