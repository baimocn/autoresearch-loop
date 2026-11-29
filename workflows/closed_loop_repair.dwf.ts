/**
 * ZCode Deterministic Workflow (.dwf.ts): Feishu Alert -> 4-Step Closed-Loop Repair
 */
export default {
  name: "autoresearch-feishu-closed-loop-repair",
  version: "4.0.0",
  description:
    "飞书提交包实时盯盘告警与四步闭环返修流水线：账号核验 -> 增量报告对比定性 -> 最小可行面修复 -> 双重闸门重验 -> 授权洁净打包上传标完成。",
  inputs: {
    workspace: { type: "string", default: "." },
    taskId: { type: "string", required: true, description: "题号（如 0340 / 0823）" },
    newReport: { type: "string", required: true, description: "最新质检报告路径或目录" },
    priorReports: { type: "string[]", default: [], description: "历史质检报告路径列表" },
    prevZip: { type: "string", required: true, description: "上一版已提交题包 .zip 路径" },
  },
  steps: [
    {
      id: "step1_delta_regression",
      type: "shell",
      title: "Step 1 · 多轮质检报告对比与新引入回归定性",
      command:
        'python3 "$(dirname "$0")/../scripts/report_delta.py" "{{newReport}}" --prior {{priorReports}} --prev-zip "{{prevZip}}" --out-dir "{{workspace}}/reports/_delta_{{taskId}}"',
    },
    {
      id: "step2_minimal_repair",
      type: "agent",
      title: "Step 2 · 制定《三栏最小修复契约》并执行最小可行面修复",
      modelTier: "strong",
      prompt: [
        "阅读 {{workspace}}/reports/_delta_{{taskId}}/delta_analysis.md 与 references/minimal-repair-playbook.md。",
        "严格区分新引入回归、前轮残留与平台侧故障；对作者责任项实施最小可行面修复并联动全部关联副本，严禁触碰冻结轨迹。",
        "修复后调用 scripts/verify_minimal_fix.py 与 scripts/publish_submission.py pack 生成新包与 dry-run 上传预案，向用户请求上传授权。",
      ].join("\n"),
    },
  ],
};
