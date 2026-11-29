/**
 * ZCode Deterministic Workflow (.dwf.ts): Feishu Alert -> 4-Step Closed-Loop Repair (v4.1)
 */
export default {
  name: "autoresearch-feishu-closed-loop-repair",
  version: "4.1.0",
  description:
    "飞书提交包实时盯盘告警与四步闭环返修流水线：账号核验 -> 增量报告对比定性 -> 最小可行面修复 -> 双重闸门重验 -> 授权洁净打包上传标完成。",
  inputs: {
    workspace: { type: "string", default: "." },
    taskId: { type: "string", required: true, description: "题号（如 0340 / 0823）" },
    newReport: { type: "string", required: true, description: "最新质检报告路径（支持 .zip / 目录 / report.json）" },
    priorReports: { type: "string[]", default: [], description: "历史质检报告路径列表" },
    prevZip: { type: "string", required: true, description: "上一版已提交题包 .zip 路径" },
    skillDir: {
      type: "string",
      default: ".agents/skills/autoresearch-loop",
      description: "autoresearch-loop 安装目录（支持环境变量 AUTORESEARCH_LOOP_DIR 覆盖）",
    },
  },
  steps: [
    {
      id: "step1_delta_regression",
      type: "shell",
      title: "Step 1 · 多轮质检报告对比与新引入回归定性",
      command:
        'SKILL_DIR="${AUTORESEARCH_LOOP_DIR:-{{skillDir}}}"; [ -d "$SKILL_DIR" ] || SKILL_DIR="$HOME/.agents/skills/autoresearch-loop"; python3 "$SKILL_DIR/scripts/report_delta.py" "{{newReport}}" --prior {{priorReports}} --prev-zip "{{prevZip}}" --out-dir "{{workspace}}/reports/_delta_{{taskId}}"',
    },
    {
      id: "step2_minimal_repair",
      type: "agent",
      title: "Step 2 · 制定《三栏最小修复契约》并执行最小可行面修复",
      modelTier: "strong",
      prompt: [
        "阅读 {{workspace}}/reports/_delta_{{taskId}}/delta_analysis.md 与 autoresearch-loop Skill 的 references/minimal-repair-playbook.md。",
        "严格区分新引入回归、前轮残留与平台侧故障；对作者责任项实施最小可行面修复并联动全部关联副本，严禁触碰冻结轨迹与原始分数。",
        "修复后调用 scripts/verify_minimal_fix.py 与 scripts/publish_submission.py pack 生成新包与 dry-run 上传预案，向用户请求上传授权。",
      ].join("\n"),
    },
  ],
};
