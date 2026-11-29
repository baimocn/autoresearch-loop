---
name: autoresearch-loop
description: AutoResearch 题包飞书自适应盯盘告警与四步闭环返修 Skill（v4.0 从零重构版）。任何人接手即可自动检测并引导绑定个人飞书账号，由模型智能解析飞书文档定位放置完整提交包的多维表并部署本地告警监测；一旦质检或终检变动立即向模型对话框告警，并执行「1.多轮对比定性新引入回归 -> 2.最优最小可行面修复 -> 3.内外层硬闸门重验 -> 4.洁净打包上传并标记返修完成」闭环。
---

# AutoResearch 飞书自适应盯盘与四步闭环返修（v4.0）

本 Skill 专职负责**题包提交后的飞书全生命周期盯盘、实时告警与精准返修闭环**（未提交题包的交付前深度自检与多包编排由姊妹 Skill `adversarial-engineering-qa` 提供底层闸门支撑，并在本 Skill 的验证环节自动联动调用）。

---

## 全流程四大核心能力与执行协议

### 阶段一：开箱即检飞书绑定状态（未绑定时主动引导）

**任何人在新环境或新会话首次触发本 Skill 时，必须第一步运行：**

```bash
SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python3 "$SKILL_DIR/scripts/lark_onboard.py" --verify-live
```

- **若返回 `"bound": true`**：提取当前用户名 `user_name` 与 `open_id`，直接进入下一阶段（同时检查 `<workspace>/.watch/pending_alerts.jsonl` 是否有未读告警：`python3 "$SKILL_DIR/scripts/lark_watch_daemon.py" --workspace "$PWD" --pending-alerts`）。
- **若返回 `"bound": false`（`CLI_MISSING` / `AUTH_REQUIRED` / `TOKEN_REFRESH_FAILED`）**：
  - 立即停止后续操作，按脚本输出的 `guide` 清晰引导用户在终端执行 `~/.local/bin/lark-cli auth login` 扫码授权绑定其本人飞书账号；
  - 待用户告知扫码完成后，重新运行 `lark_onboard.py --verify-live` 确认身份就绪。

---

### 阶段二：模型智能寻址飞书提交表 & 部署本地实时告警

当当前工作区尚无 `.watch/watch_profile.json`（或用户给出了新的飞书知识库/文档/多维表链接）时：

1. **调用探查脚本解析文档与多维表结构**：
   ```bash
   python3 "$SKILL_DIR/scripts/lark_discover.py" inspect "<用户提供的飞书链接或base_token>"
   ```
2. **由模型进行语义判断与核对**（参考 `references/feishu-schema-heuristics.md`）：
   - 从输出中定位承载本人题目的提交子表（`table_id`）、本人负责的题目行（`record_id -> task_id`）；
   - 精确区分**提交包附件列**（如 `完整提交包.zip`）与**超大包互斥链接列**（如 `完整提交包（附件无法上传时使用）`）；
   - 完整纳入**静态质检**与**动态终检**的状态列、不通过原因列、报告附件列及 `返修状态` 列。
3. **向用户展示映射摘要确认后落盘并建立基线**：
   ```bash
   python3 "$SKILL_DIR/scripts/lark_discover.py" save-profile --workspace "$PWD" --profile-json '@/tmp/confirmed_profile.json'
   python3 "$SKILL_DIR/scripts/lark_watch_daemon.py" --workspace "$PWD" --init
   ```
4. **启动直达模型对话框的实时告警监听（双通道）**：
   - **对话内原生实时唤醒（Antigravity 首选）**：调用内置 `schedule` 工具设置每 3 分钟（`CronExpression="*/3 * * * *"`，`IsDaemon=true`）后台唤醒任务，提示词设为运行 `python3 "$SKILL_DIR/scripts/lark_watch_daemon.py" --workspace "$PWD" --once`——无变化静默结束，一旦输出 `[DIALOG_ALERT]` 立即在当前对话框向用户拉响告警并自动进入阶段三！
   - **系统级持久化守护（跨会话/关机重启不丢）**：按需执行 `python3 "$SKILL_DIR/scripts/lark_watch_daemon.py" --workspace "$PWD" --install-systemd --interval 180`。

---

### 阶段三：收到变动告警后的「四步闭环返修引擎」

每当监测脚本捕获到质检报告更新或状态/原因变动（已自动将新报告下载解压至 `reports/<YYYY-MM-DD>/`），严格按以下 4 步推进，**严禁跳步**：

#### Step 1 · 对比前几轮报告，精准定性是否为新引入的回归错误
```bash
python3 "$SKILL_DIR/scripts/report_delta.py" \
  /path/to/new_report_dir_or_json \
  --prior /path/to/round1_report /path/to/round2_report \
  --prev-zip /path/to/prev_submitted.zip \
  --curr-zip /path/to/curr_submitted.zip \
  --out-dir ./reports/_delta_current
```
- 逐条审阅输出的四类定性：
  - 🔴 `REGRESSION_NEWLY_INTRODUCED`（上轮通过、本轮因上轮修改文件引发的新回归错误）-> 最高优先级回溯上轮补丁副作用；
  - 🟠 `CARRYOVER_INCOMPLETE_FIX`（前轮未修净或漏改关联副本）-> 查全量副本；
  - 🟡 `NEWLY_EXPOSED_LEGACY`（评审深挖或 `0.5.6` 标准升级暴露的历史存量问题）-> 精准定点修复；
  - 🔵 `PLATFORM_OR_INSPECTION_FAULT`（平台/环境侧瞬态故障）-> **严禁盲改合规题包**，输出标准复核/重跑说明交由用户反馈平台。

#### Step 2 · 实施最优的最小可行面修复（Minimal Viable Surface）
- 严格遵循 `references/minimal-repair-playbook.md` 列出《三栏最小修复契约》（必改最小根因集 + 全关联副本清单 + 严禁触碰的冻结红线清单）；
- 由主力强模型直接操刀代码与文档同步修改，确保不破坏任何已固化实验轨迹与校准原始数据。

#### Step 3 · 上传前双重闭环验证（语法 + 白名单 Diff + 质检内外层硬闸门）
```bash
python3 "$SKILL_DIR/scripts/verify_minimal_fix.py" \
  /path/to/repaired_bundle_dir \
  --prev-bundle /path/to/curr_submitted.zip \
  --allowed-files workspace/harbor_task/tests/grader.py \
  --out-dir ./reports/_verify_current
```
- 必须同时满足：① 修改文件 100% 在最小白名单内且无冻结文件被篡改；② 无 `.pyc`/`__pycache__`/多余 `task.toml`；③ 全量语法校验通过；④ 自动联动运行 `adversarial-engineering-qa` 内外层硬闸门 `P0 == 0` 且 **`new_gate_regressions == 0`**（并按需对变更面补做 L2 强模型对抗复核）。

#### Step 4 · 洁净打包、受控上传替换与标记「返修完成」
1. **洁净重打包并生成 Dry-Run 上传预案**：
   ```bash
   python3 "$SKILL_DIR/scripts/publish_submission.py" pack /path/to/repaired_bundle_dir ./submissions/<task>-完整提交包-v<N+1>.zip
   python3 "$SKILL_DIR/scripts/publish_submission.py" publish --workspace "$PWD" --task-id <task> --zip ./submissions/<task>-完整提交包-v<N+1>.zip
   ```
2. **向用户展示预演摘要并请求明确授权**（绝不未经确认私自写飞书！）。
3. **获用户明确同意后，执行四步原子写回与回读核验**：
   ```bash
   python3 "$SKILL_DIR/scripts/publish_submission.py" publish --workspace "$PWD" --task-id <task> --zip ./submissions/<task>-完整提交包-v<N+1>.zip --user-authorized
   ```
   *(自动完成：核验非 `质检中` 且互斥链接列为空 -> 上传新 zip -> 移除旧附件 Token -> 更新 `返修状态=返修完成` -> 线上回读确认唯一附件与状态 -> 刷新本地盯盘基线)*

---

## 参考文档
- `references/feishu-schema-heuristics.md`：飞书多维表字段语义映射与权限边界指南
- `references/minimal-repair-playbook.md`：最小可行面修复法则、冻结红线与上传安全纪律
