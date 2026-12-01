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

    def test_v44_fanout_dedup_lineshift_immunity_and_frozen_logs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            # 1. 0.5.6-current.2 multi-check_id fan-out with identical code + reason -> collapsed into 1 root cause!
            r_fan = {
                "version": "0.5.6-current.2",
                "decision": "FAIL",
                "checks": [{"id": c, "result": "不通过"} for c in ("G03", "QA02", "QA03", "QA04")],
                "findings": [
                    {
                        "check_id": c,
                        "code": "current.calibration_boundary_eval_order",
                        "rule": "reference_calibration",
                        "reason": "训练循环将边界 eval 移到末次采样/更新之后改变 RNG 状态，历史三 seed 不能证明同协议。",
                        "evidence": ["workspace/harbor_task/solution/trainer.py:90"],
                    }
                    for c in ("G03", "QA02", "QA03", "QA04")
                ],
            }
            (p / "fan.json").write_text(json.dumps(r_fan, ensure_ascii=False), encoding="utf-8")
            res = analyze_delta(p / "fan.json", [])
            self.assertEqual(len(res["items"]), 1)
            self.assertEqual(res["items"][0]["related_check_ids"], ["G03", "QA02", "QA03", "QA04"])

            # 2. Line-shift immunity in verify_repair + frozen train.log / result.json protection
            src = p / "pkg"
            ht = src / "workspace" / "harbor_task"
            (ht / "environment" / "starter").mkdir(parents=True)
            (ht / "environment" / "starter" / "init.py").write_text("x = 1\n", encoding="utf-8")
            (ht / "tests").mkdir(parents=True)
            (ht / "solution").mkdir(parents=True)
            (src / "expert_evidence").mkdir(parents=True)
            (src / "optimization_evidence" / "reference_runs" / "seed_1").mkdir(parents=True)
            (src / "optimization_evidence" / "reference_runs" / "seed_1" / "train.log").write_text("ok\n", encoding="utf-8")
            (ht / "task.toml").write_text(
                '[agent]\ntimeout_sec = 600\n'
                '[environment]\nbuild_timeout_sec = 600\n'
                '[verifier]\ntimeout_sec = 300\nenvironment_mode = "separate"\n'
                '[verifier.environment]\ngpus = 0\nbuild_timeout_sec = 600\n',
                encoding="utf-8",
            )
            (ht / "instruction.md").write_text("# Task\nSolve `/workspace/solution/ans.py`. Disk: 10 GiB.\n", encoding="utf-8")
            # Pre-existing P1 warning (CUDA 11.8) at line 6 after 5 comment lines
            (ht / "environment" / "Dockerfile").write_text(
                "# c1\n# c2\n# c3\n# c4\n# c5\nFROM nvidia/cuda:11.8.0-devel-ubuntu22.04\nCOPY starter/ /workspace/starter/\n",
                encoding="utf-8",
            )
            (ht / "tests" / "Dockerfile").write_text(
                "FROM python:3.11-slim\nCOPY g.py /tests/g.py\nCOPY test.sh /tests/test.sh\n",
                encoding="utf-8",
            )
            (ht / "tests" / "test.sh").write_text("#!/usr/bin/env bash\nset -euo pipefail\nrm -f /logs/verifier/reward.json\npython3 /tests/g.py\n", encoding="utf-8")
            (ht / "tests" / "g.py").write_text("import json, math, pathlib\nassert pathlib.Path('/workspace/solution/ans.py').is_file()\ns=0.5\nassert math.isfinite(s)\nopen('/logs/verifier/reward.json','w').write(json.dumps({'reward':s}))\n", encoding="utf-8")
            (ht / "solution" / "solve.sh").write_text("#!/usr/bin/env bash\necho 'x=1' > /workspace/solution/ans.py\n", encoding="utf-8")

            prev_zip = p / "prev.zip"
            clean_pack_directory(src, prev_zip)

            # Delete 4 comment lines in Dockerfile -> CUDA 11.8 warning shifts from line 6 to line 2; must NOT be a regression!
            (ht / "environment" / "Dockerfile").write_text(
                "# c1\nFROM nvidia/cuda:11.8.0-devel-ubuntu22.04\nCOPY starter/ /workspace/starter/\n",
                encoding="utf-8",
            )
            ver_ok = verify_repair(
                candidate=src,
                prev_bundle=prev_zip,
                allowed_files=["workspace/harbor_task/environment/Dockerfile"],
                allow_frozen_edits=False,
                out_dir=p / "ver_shift_ok",
            )
            self.assertTrue(ver_ok["passed"], msg=ver_ok)
            self.assertEqual(ver_ok["qa_gates"].get("new_gate_regressions", []), [])

            # Touch frozen optimization_evidence/**/train.log -> must block!
            (src / "optimization_evidence" / "reference_runs" / "seed_1" / "train.log").write_text("tampered\n", encoding="utf-8")
            ver_tamper = verify_repair(
                candidate=src,
                prev_bundle=prev_zip,
                allowed_files=None,
                allow_frozen_edits=False,
                out_dir=p / "ver_tamper",
            )
            self.assertFalse(ver_tamper["passed"])
            self.assertTrue(any("冻结" in i for i in ver_tamper["blocking_issues"]))

    def test_v45_local_preqa_zip_proof_of_review_and_blast_radius_locks(self) -> None:
        qa_scripts = SKILL_ROOT.parent / "adversarial-engineering-qa" / "scripts"
        if str(qa_scripts) not in sys.path:
            sys.path.insert(0, str(qa_scripts))
        import local_preqa_pack as preqa
        from publish_submission import publish_to_feishu

        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            src = p / "0999-完整提交包-v2"
            ht = src / "workspace" / "harbor_task"
            (ht / "environment" / "starter").mkdir(parents=True)
            (ht / "tests").mkdir(parents=True)
            (ht / "solution").mkdir(parents=True)
            (src / "expert_evidence").mkdir(parents=True)
            (src / "optimization_evidence").mkdir(parents=True)
            (src / "paper_reproduction").mkdir(parents=True)
            (src / "expert_evidence" / "README.md").write_text("# Evidence\n", encoding="utf-8")
            (src / "optimization_evidence" / "README.md").write_text("# Optimization\n", encoding="utf-8")
            (src / "paper_reproduction" / "README.md").write_text("# Paper\n", encoding="utf-8")

            # v1 has gpu_types = ["H20", "L20"] in both task.toml and instruction.md
            (ht / "task.toml").write_text(
                'schema_version = "1.3"\n'
                'artifacts = ["/workspace/solution"]\n'
                '[task]\nname = "autoresearch/demo-0999"\nversion = "1.0.0"\n'
                '[environment]\ncpus = 4\nmemory_mb = 8192\nstorage_mb = 16384\ngpus = 1\ngpu_types = ["H20", "L20"]\nbuild_timeout_sec = 600\n'
                '[agent]\ntimeout_sec = 3600\n'
                '[verifier]\ntimeout_sec = 600\nenvironment_mode = "separate"\ndockerfile = "tests/Dockerfile"\ncontext = "tests/"\nentrypoint = "/tests/test.sh"\n'
                '[verifier.environment]\ncpus = 4\nmemory_mb = 8192\nstorage_mb = 8192\ngpus = 0\nbuild_timeout_sec = 600\n'
                '[entrypoint]\nsolution_script = "solution/solve.sh"\ngrader_script = "tests/g.py"\ntest_script = "tests/test.sh"\n'
                '[submit]\nreward_file = "/logs/verifier/reward.json"\n',
                encoding="utf-8",
            )
            (ht / "instruction.md").write_text(
                "# Task 0999\nResources: 4 CPUs, 8 GiB RAM, 16 GiB disk, GPU `H20` or `L20`.\nWrite `/workspace/solution/ans.py`.\n",
                encoding="utf-8",
            )
            (ht / "environment" / "Dockerfile").write_text(
                "FROM python:3.11.9-slim-bookworm\nCOPY starter/ /workspace/starter/\n",
                encoding="utf-8",
            )
            (ht / "environment" / "starter" / "ans.py").write_text("x = 0\n", encoding="utf-8")
            (ht / "tests" / "Dockerfile").write_text(
                "FROM python:3.11.9-slim-bookworm\nCOPY g.py /tests/g.py\nCOPY test.sh /tests/test.sh\n",
                encoding="utf-8",
            )
            (ht / "tests" / "test.sh").write_text(
                "#!/usr/bin/env bash\nset -euo pipefail\nexport OMP_NUM_THREADS=1\nrm -f /logs/verifier/reward.json\npython3 /tests/g.py\n",
                encoding="utf-8",
            )
            (ht / "tests" / "g.py").write_text(
                "import json, math, pathlib, sys\n"
                "p = pathlib.Path('/workspace/solution/ans.py')\n"
                "if not p.is_file():\n"
                "    open('/logs/verifier/reward.json','w').write(json.dumps({'reward': -10.0}))\n"
                "    sys.exit(0)\n"
                "s = 0.5\n"
                "assert math.isfinite(s)\n"
                "open('/logs/verifier/reward.json','w').write(json.dumps({'reward': s}))\n",
                encoding="utf-8",
            )
            (ht / "solution" / "solve.sh").write_text(
                "#!/usr/bin/env bash\npython3 /workspace/harbor_task/solution/ref.py 2>/dev/null || echo 'x = 1' > /workspace/solution/ans.py\n",
                encoding="utf-8",
            )
            (ht / "solution" / "ref.py").write_text("open('/workspace/solution/ans.py', 'w').write('x = 1\\n')\n", encoding="utf-8")

            v1_zip = p / "0999-完整提交包-v1.zip"
            clean_pack_directory(src, v1_zip)

            # Simulate the EXACT 0340 v38/v39 mistake: update task.toml gpu_types to RTX 4080 SUPER, forgetting instruction.md L20!
            (ht / "task.toml").write_text(
                (ht / "task.toml").read_text(encoding="utf-8").replace('"L20"', '"RTX 4080 SUPER"'),
                encoding="utf-8",
            )
            prep_leaky = preqa.prepare_preqa(src, p / "prep_leaky", prev_bundle=v1_zip, task_id="0999", version_tag="v2")
            self.assertGreaterEqual(prep_leaky["blast_radius_items_count"], 1)
            ws_leaky = json.loads(Path(prep_leaky["worksheet_path"]).read_text(encoding="utf-8"))
            hit_refs = [it["hit_ref"] for it in ws_leaky["blast_radius_ledger"]["items"]]
            self.assertTrue(any("workspace/harbor_task/instruction.md" in r for r in hit_refs), msg=hit_refs)

            # Unfilled worksheet MUST fail finalize (`upload_ready == False`, `inspection_complete == False`)
            fin_bad = preqa.finalize_preqa(src, Path(prep_leaky["worksheet_path"]), p / "fin_bad")
            self.assertFalse(fin_bad["upload_ready"])
            self.assertFalse(fin_bad["inspection_complete"])

            # Naming without `local_preqa` MUST raise ValueError
            with self.assertRaises(ValueError):
                preqa.finalize_preqa(src, Path(prep_leaky["worksheet_path"]), p / "fin_bad", zip_out=p / "report.zip")

            # Feeding local_preqa zip to report_delta.py MUST raise ValueError (strict separation from official reports!)
            with self.assertRaises(ValueError):
                analyze_delta(Path(fin_bad["preqa_zip_path"]), [])

            # Now fix instruction.md too so 0 stale L20 remains, re-prepare, fill worksheet completely, and finalize!
            (ht / "instruction.md").write_text(
                "# Task 0999\nResources: 4 CPUs, 8 GiB RAM, 16 GiB disk, GPU `gpu_types = [\"H20\", \"RTX 4080 SUPER\"]`.\nWrite `/workspace/solution/ans.py`.\n",
                encoding="utf-8",
            )
            prep_clean = preqa.prepare_preqa(src, p / "prep_clean", prev_bundle=v1_zip, task_id="0999", version_tag="v2")
            self.assertEqual(prep_clean["blast_radius_items_count"], 0)
            ws = json.loads(Path(prep_clean["worksheet_path"]).read_text(encoding="utf-8"))

            ev_default = ["workspace/harbor_task/task.toml:1-20", "workspace/harbor_task/instruction.md:1-3"]
            # Fill engineering groups
            for gname, gval in ws["engineering"].items():
                if not isinstance(gval, dict):
                    continue
                gval["status"] = "pass"
                gval["summary"] = f"本题 {gname} 经逐行核对 task.toml、test.sh 与 g.py 确认符合当前规范。"
                gval["evidence"] = list(ev_default)
                if gname == "score_paths":
                    for bname, bval in gval["branches"].items():
                        bval["summary"] = f"分支 {bname} 在 g.py 与 test.sh 中归因清晰、无混罚。"
                        bval["outcome"] = "reward.json 写出或非零退出符合四路径契约"
                        bval["evidence"] = ["workspace/harbor_task/tests/g.py:1-8"]

            # Fill delivery_contract groups
            for gname, gval in ws["delivery_contract"]["groups"].items():
                gval["status"] = "not_applicable" if gname == "batch_acceptance" else "pass"
                gval["summary"] = f"本题合同组 {gname} 经逐文件核对题面、配置与评分脚本确认自洽。"
                gval["evidence"] = list(ev_default)
                for dkey, dval in gval.get("details", {}).items():
                    dval["status"] = "pass"
                    dval["summary"] = f"子项 {gname}.{dkey} 经源码与配置逐行对照确认一致。"
                    dval["evidence"] = list(ev_default)
                if gname == "normalization_anchors":
                    hw = gval["details"]["hardware_calibration"]
                    hw.update(
                        hardware_sensitive=False,
                        hardware_mismatch_confirmed=False,
                        formal_anchor_reused=False,
                        target_protocol_calibrated=True,
                    )
                if gname == "new_intake_protocol":
                    det = gval["details"]
                    det["oracle_entry"].update(entry="solution/solve.sh", implementation_paths=["solution/ref.py"])
                    det["formal_reward"].update(output_files=["/logs/verifier/reward.json"], json_main_key="reward")
                    det["gate_penalty"].update(value=-10)
                    det["dependency_lock"].update(locked=True)

            for lst_key in ("current_056_delta_checks", "rollout_rev727_checks", "core_checks"):
                for item in ws[lst_key]:
                    item["status"] = "pass"
                    item["summary"] = f"检查项 {item['id']} 已核对本题 task.toml、instruction.md 与评分入口，确认合规。"
                    item["evidence"] = list(ev_default)

            ws["key_files_coverage"]["content_read_complete"] = True
            for fitem in ws["key_files_coverage"]["files"]:
                fitem["disposition"] = "read"
                fitem["read_ranges"] = [[1, fitem["lines"]]]

            filled_ws_path = p / "prep_clean" / "filled_worksheet.json"
            filled_ws_path.write_text(json.dumps(ws, ensure_ascii=False, indent=2), encoding="utf-8")

            fin_ok = preqa.finalize_preqa(src, filled_ws_path, p / "fin_ok")
            self.assertTrue(fin_ok["upload_ready"], msg=fin_ok)
            self.assertTrue(fin_ok["inspection_complete"])
            preqa_zip = Path(fin_ok["preqa_zip_path"])
            self.assertIn("0999_local_preqa_v2_", preqa_zip.name)

            # Pack v2.zip and verify receipt matches BOTH directory and packed .zip!
            v2_zip = p / "0999-完整提交包-v2.zip"
            clean_pack_directory(src, v2_zip)
            rec_ok = preqa.verify_preqa_receipt(v2_zip, preqa_zip)
            self.assertTrue(rec_ok["valid"], msg=rec_ok)

            # verify_minimal_fix with --require-preqa MUST pass with valid preqa_zip
            ver_preqa_ok = verify_repair(
                candidate=src,
                prev_bundle=v1_zip,
                allowed_files=["workspace/harbor_task/task.toml", "workspace/harbor_task/instruction.md"],
                allow_frozen_edits=False,
                out_dir=p / "ver_preqa_ok",
                preqa_zip=preqa_zip,
                require_preqa=True,
            )
            self.assertTrue(ver_preqa_ok["passed"], msg=ver_preqa_ok)

            # Live upload without --preqa-zip MUST immediately abort before touching Feishu!
            with self.assertRaises(SystemExit) as cm:
                publish_to_feishu(
                    workspace=p,
                    task_id="0999",
                    zip_path=v2_zip,
                    repair_done_value="返修完成",
                    user_authorized=True,
                    preqa_zip=None,
                )
            self.assertIn("preqa-zip", str(cm.exception))

            # Modify 1 byte in src after finalize -> receipt MUST immediately become invalid!
            (ht / "instruction.md").write_text(
                (ht / "instruction.md").read_text(encoding="utf-8") + "\n", encoding="utf-8"
            )
            rec_stale = preqa.verify_preqa_receipt(src, preqa_zip)
            self.assertFalse(rec_stale["valid"])

    def test_v450_publish_pre_delete_readback_guard_exit_code_and_dockerignore_perms(self) -> None:
        from unittest.mock import patch
        import publish_submission as pub_mod

        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            src = p / "pkg"
            ht = src / "workspace" / "harbor_task"
            (ht / "environment").mkdir(parents=True)
            (ht / "tests").mkdir(parents=True)
            (ht / "solution").mkdir(parents=True)
            (ht / "task.toml").write_text("[agent]\ntimeout_sec = 600\n[verifier]\ntimeout_sec = 300\n", encoding="utf-8")
            (ht / "instruction.md").write_text("# Task\n", encoding="utf-8")
            di = ht / "environment" / ".dockerignore"
            di.write_text("__pycache__\n", encoding="utf-8")
            os.chmod(di, 0o444)  # BuildKit-breaking 0444 -> clean_pack_directory must normalize to 0644!
            sub_sh = ht / "environment" / "run.sh"
            sub_sh.write_text("#!/usr/bin/env bash\necho ok\n", encoding="utf-8")
            os.chmod(sub_sh, 0o644)  # nested .sh -> must be normalized to 0755!
            (ht / "tests" / "test.sh").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (ht / "solution" / "solve.sh").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")

            out_zip = p / "demo-v2.zip"
            with patch.object(pub_mod.shutil, "which", return_value=None):
                res_pack = clean_pack_directory(src, out_zip)
            self.assertTrue(res_pack["ok"])
            self.assertEqual(di.stat().st_mode & 0o777, 0o644)
            self.assertEqual(sub_sh.stat().st_mode & 0o777, 0o755)
            with zipfile.ZipFile(out_zip) as zf:
                di_mode = (zf.getinfo("workspace/harbor_task/environment/.dockerignore").external_attr >> 16) & 0o777
                sh_mode = (zf.getinfo("workspace/harbor_task/environment/run.sh").external_attr >> 16) & 0o777
                self.assertEqual(di_mode, 0o644)
                self.assertEqual(sh_mode, 0o755)

            # Set up mock watch_profile.json and simulate silent upload attachment miss (0823 incident!)
            (p / ".watch").mkdir()
            (p / ".watch" / "watch_profile.json").write_text(
                json.dumps(
                    {
                        "base_token": "b1",
                        "tables": [
                            {
                                "table_id": "t1",
                                "table_name": "tbl",
                                "records": {"rec1": "demo"},
                                "roles": {"package_attachment_field": "完整提交包.zip", "repair_status_field": "返修状态"},
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            calls: list[str] = []

            def fake_lark_missing_new_att(args: list[str], **kwargs: object) -> dict[str, object]:
                cmd_key = args[1]
                calls.append(cmd_key)
                if cmd_key == "+field-list":
                    return {"ok": True, "data": {"fields": [{"name": "返修状态", "type": "select"}]}}
                if cmd_key == "+record-get":
                    # Upload claimed ok, but readback STILL only has old token (no demo-v2.zip)!
                    return {
                        "ok": True,
                        "data": {
                            "fields": ["完整提交包.zip", "返修状态"],
                            "data": [[{"file_token": "old_tok", "name": "demo-v1.zip"}, []]],
                        },
                    }
                if cmd_key == "+record-upload-attachment":
                    return {"ok": True}
                raise AssertionError(f"Should NOT reach {cmd_key} when Step A.1 readback fails!")

            with patch.object(pub_mod, "run_lark_json", side_effect=fake_lark_missing_new_att), patch.object(
                pub_mod, "find_lark_bin", return_value="/usr/bin/lark-cli"
            ):
                with self.assertRaises(SystemExit) as cm:
                    pub_mod.publish_to_feishu(
                        workspace=p,
                        task_id="demo",
                        zip_path=out_zip,
                        repair_done_value="返修完成",
                        user_authorized=True,
                        emergency_bypass_preqa=True,
                    )
                self.assertIn("Step A.1", str(cm.exception))
            self.assertNotIn("+record-remove-attachment", calls)
            self.assertNotIn("+record-batch-update", calls)

            # Also verify main() returns exit code 3 if final Step D verified_ok is False
            with patch.object(
                pub_mod,
                "publish_to_feishu",
                return_value={"verified_ok": False, "mode": "AUTHORIZED_LIVE_WRITE"},
            ):
                rc = pub_mod.main(
                    [
                        "publish",
                        "--workspace",
                        str(p),
                        "--task-id",
                        "demo",
                        "--zip",
                        str(out_zip),
                        "--user-authorized",
                        "--emergency-bypass-preqa",
                    ]
                )
                self.assertEqual(rc, 3)

    def test_v451_delta_primary_file_vs_legacy_and_crlf_flip_warning(self) -> None:
        """v4.5.1: Verify report_delta does not misclassify untouched primary file / missing manifest as new regression,
        and verify_repair warns on accidental CRLF <-> LF flip on non-shell text files."""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            r1 = {
                "version": "0.5.6-current.2",
                "decision": "FAIL",
                "checks": [{"id": "QA11", "result": "通过"}, {"id": "H04", "result": "不通过"}],
                "findings": [{"check_id": "H04", "reason": "old issue", "evidence": ["workspace/harbor_task/tests/grader.py:1"]}],
                "source_manifest": [
                    {"path": "workspace/harbor_task/environment/starter/evaluate.py", "sha256": "unchanged_sha"},
                    {"path": "workspace/harbor_task/tests/grader.py", "sha256": "old_grader"},
                ],
            }
            r2 = {
                "version": "0.5.6-current.2",
                "decision": "FAIL",
                "checks": [{"id": "QA11", "result": "不通过"}],
                "findings": [
                    {
                        "check_id": "QA11",
                        "reason": "environment/starter/evaluate.py:87 missing seq_len vs tests/grader.py:20",
                        "evidence": [
                            "workspace/harbor_task/environment/starter/evaluate.py:87",
                            "workspace/harbor_task/tests/grader.py:20",
                        ],
                    }
                ],
                "source_manifest": [
                    {"path": "workspace/harbor_task/environment/starter/evaluate.py", "sha256": "unchanged_sha"},
                    {"path": "workspace/harbor_task/tests/grader.py", "sha256": "new_grader"},
                ],
            }
            (p / "r1.json").write_text(json.dumps(r1), encoding="utf-8")
            (p / "r2.json").write_text(json.dumps(r2), encoding="utf-8")
            res = analyze_delta(p / "r2.json", [p / "r1.json"])
            self.assertEqual(res["items"][0]["category"], "NEWLY_EXPOSED_LEGACY")

            # Missing manifest case must also default to NEWLY_EXPOSED_LEGACY rather than false regression
            r1_no_m = {k: v for k, v in r1.items() if k != "source_manifest"}
            r2_no_m = {k: v for k, v in r2.items() if k != "source_manifest"}
            (p / "r1_nom.json").write_text(json.dumps(r1_no_m), encoding="utf-8")
            (p / "r2_nom.json").write_text(json.dumps(r2_no_m), encoding="utf-8")
            res_nom = analyze_delta(p / "r2_nom.json", [p / "r1_nom.json"])
            self.assertEqual(res_nom["items"][0]["category"], "NEWLY_EXPOSED_LEGACY")

            # CRLF -> LF flip warning check in verify_repair
            prev_dir = p / "prev"
            cand_dir = p / "cand"
            for d, nl in [(prev_dir, "\r\n"), (cand_dir, "\n")]:
                ht = d / "workspace" / "harbor_task"
                (ht / "solution").mkdir(parents=True)
                (ht / "tests").mkdir(parents=True)
                (ht / "task.toml").write_text('[task]\nname = "org/demo"\n', encoding="utf-8")
                (ht / "instruction.md").write_bytes(f"# Title{nl}Body line{nl}".encode("utf-8"))
                (ht / "solution" / "solve.sh").write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
                (ht / "tests" / "test.sh").write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
            prev_zip = p / "prev.zip"
            clean_pack_directory(prev_dir, prev_zip)
            vres = verify_repair(
                candidate=cand_dir,
                prev_bundle=prev_zip,
                allowed_files=["workspace/harbor_task/instruction.md"],
                allow_frozen_edits=False,
                out_dir=p / "vout",
            )
            self.assertEqual(len(vres["diff"]["line_ending_warnings"]), 1)
            self.assertIn("CRLF 翻转为 LF", vres["diff"]["line_ending_warnings"][0])

    def test_v452_zero_token_wait_filters_transient_queue_transitions(self) -> None:
        """v4.5.2: Verify _is_terminal_outcome_alert ignores transient `质检中` pickup/release while waking on real pass/fail."""
        import lark_watch_daemon as lwd

        # 1. Transient pickup/release where `返修状态` is still `返修完成` -> False (do NOT burn LLM tokens!)
        transient_al = {
            "task_id": "2001",
            "changes": [{"field": "静态质检状态", "old": "质检中", "new": ""}],
            "downloaded_reports": [],
        }
        st_pending = {"fields": {"返修状态": "返修完成", "静态质检结果": "不通过", "静态质检状态": ""}}
        self.assertFalse(lwd._is_terminal_outcome_alert(transient_al, st_pending))

        # 2. Newly PASSED -> True
        pass_al = {
            "task_id": "2001",
            "changes": [{"field": "静态质检结果", "old": "不通过", "new": "通过"}],
            "downloaded_reports": [],
        }
        self.assertTrue(lwd._is_terminal_outcome_alert(pass_al, {"fields": {"返修状态": "", "静态质检结果": "通过"}}))

        # 3. Newly FAILED with downloaded report -> True
        fail_al = {
            "task_id": "0823",
            "changes": [{"field": "静态质检附件", "old": "old#1", "new": "new#2"}],
            "downloaded_reports": [{"saved_path": "/tmp/rep.zip"}],
        }
        self.assertTrue(lwd._is_terminal_outcome_alert(fail_al, {"fields": {"返修状态": "", "静态质检结果": "不通过"}}))


if __name__ == "__main__":
    unittest.main()
