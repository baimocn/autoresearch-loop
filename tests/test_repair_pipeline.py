#!/usr/bin/env python3
"""Regression test suite for `autoresearch-loop` Delta Analyzer, Minimal-Fix Verifier, and Packager."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = SKILL_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from publish_submission import clean_pack_directory
from report_delta import analyze_delta
from verify_minimal_fix import verify_repair


class TestRepairPipeline(unittest.TestCase):
    def test_delta_regression_vs_carryover_vs_legacy_vs_platform(self) -> None:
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
            (p / "r2.json").write_text(json.dumps(r2), encoding="utf-8")

            res = analyze_delta(p / "r2.json", [p / "r1.json"])
            by_cid = {item["check_id"]: item["category"] for item in res["items"]}
            self.assertEqual(by_cid["QA11"], "REGRESSION_NEWLY_INTRODUCED")
            self.assertEqual(by_cid["H04"], "CARRYOVER_INCOMPLETE_FIX")
            self.assertEqual(by_cid["G03"], "NEWLY_EXPOSED_LEGACY")
            self.assertEqual(by_cid["H03"], "PLATFORM_OR_INSPECTION_FAULT")

    def test_pack_and_minimal_fix_whitelist(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            src = p / "src"
            ht = src / "workspace" / "harbor_task"
            (ht / "environment").mkdir(parents=True)
            (ht / "tests").mkdir(parents=True)
            (ht / "solution").mkdir(parents=True)
            (ht / "task.toml").write_text("[agent]\ntimeout_sec = 600\n[verifier]\ntimeout_sec = 300\n", encoding="utf-8")
            (ht / "instruction.md").write_text("# Task\nSolve `/workspace/solution/ans.py`.\n", encoding="utf-8")
            (ht / "environment" / "Dockerfile").write_text("FROM ubuntu:22.04\nCOPY starter/ /workspace/starter/\n", encoding="utf-8")
            (ht / "tests" / "test.sh").write_text("#!/usr/bin/env bash\nset -euo pipefail\nrm -f /logs/verifier/reward.json\npython3 /tests/g.py\n", encoding="utf-8")
            (ht / "tests" / "g.py").write_text("import json, math, pathlib\nassert pathlib.Path('/workspace/solution/ans.py').is_file()\ns=0.5\nassert math.isfinite(s)\nopen('/logs/verifier/reward.json','w').write(json.dumps({'reward':s}))\n", encoding="utf-8")
            (ht / "solution" / "solve.sh").write_text("#!/usr/bin/env bash\necho 'x=1' > /workspace/solution/ans.py\n", encoding="utf-8")

            v1_zip = p / "task-v1.zip"
            pack_info = clean_pack_directory(src, v1_zip)
            self.assertTrue(pack_info["ok"])

            # Modify an unapproved file -> verify_repair must block!
            (ht / "instruction.md").write_text("# Changed unexpectedly\n", encoding="utf-8")
            bad_res = verify_repair(
                candidate=src,
                prev_bundle=v1_zip,
                allowed_files=["workspace/harbor_task/tests/g.py"],
                allow_frozen_edits=False,
                out_dir=p / "verify_bad",
            )
            self.assertFalse(bad_res["passed"])


if __name__ == "__main__":
    unittest.main()
