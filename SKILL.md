---
name: autoresearch-loop
description: AutoResearch 题包飞书自适应盯盘告警与四步闭环返修 Skill（v4.5.2 生产加固版）。任何人接手即可自动检测并支持在对话内一键扫码绑定个人飞书账号，由模型智能解析飞书文档定位提交表并部署静默后台告警监测（内置 `--wait` 零 Token 阻塞事件等待器与新领题目自动同步）；一旦质检或终检结单变动立即一次性唤醒模型对话框，并执行「1.多轮对比（自动时序排序 + 0.5.6-current.2 多检查项扇出根因聚合 + 主缺陷文件存量区分）定性新引入回归 -> 2.最优最小可行面修复 -> 3.行号偏移免疫的双轨硬闸门、行尾翻转守卫与冻结证据校验 -> 4.自适应超时洁净打包、前置回读防空包原子上传并标记返修完成」闭环。
---

# AutoResearch 飞书自适应盯盘与四步闭环返修（v4.5.2）

本 Skill 专职负责**题包提交后的飞书全生命周期盯盘、实时告警与精准返修闭环**（未提交题包的交付前深度自检与多包编排由姊妹 Skill `adversarial-engineering-qa` 提供底层闸门支撑，并在本 Skill 的验证环节自动联动调用）。

> **路径约定**：下文中的 `<LOOP_SKILL_DIR>` 指**当前这份 `SKILL.md` 所在的绝对目录**（通常为 `<workspace>/.agents/skills/autoresearch-loop` 或 `~/.agents/skills/autoresearch-loop`）。执行终端命令时请直接代入该真实路径，切勿在交互 Shell 中使用 `${BASH_SOURCE[0]}`。

---

## 全流程四大核心能力与执行协议

### 阶段一：开箱即检飞书绑定状态（支持对话内一键扫码绑定）

**任何人在新环境或新会话首次触发本 Skill 时，必须第一步运行：**

```bash
python3 "<LOOP_SKILL_DIR>/scripts/lark_onboard.py" --verify-live
```

- **若返回 `"bound": true`**：提取 `user_name` 与 `open_id`，同时检查未读后台告警：
  ```bash
  python3 "<LOOP_SKILL_DIR>/scripts/lark_watch_daemon.py" --workspace "$PWD" --pending-alerts
  ```
- **若返回 `"bound": false`（`AUTH_REQUIRED` / `TOKEN_REFRESH_FAILED`）**：
  1. 立即执行对话内非阻塞设备流授权初始化（免去用户切终端手敲命令）：
     ```bash
     python3 "<LOOP_SKILL_DIR>/scripts/lark_onboard.py" --start-login
     ```
  2. 将返回的 `verification_url`（及 `qr_ascii`）直接发送给用户，请其点击链接或用飞书扫码授权后回复「已授权」；
  3. 收到用户确认后，使用上一步返回的 `device_code` 完成绑定并核验身份：
     ```bash
     python3 "<LOOP_SKILL_DIR>/scripts/lark_onboard.py" --complete-login "<device_code>"
     ```

---

### 阶段二：模型智能寻址飞书提交表 & 部署本地静默告警

当当前工作区尚无 `.watch/watch_profile.json`（或用户提供了新的飞书文档/知识库/多维表链接）时：

1. **调用探查脚本解析文档与多维表结构**：
   ```bash
   python3 "<LOOP_SKILL_DIR>/scripts/lark_discover.py" inspect "<用户提供的飞书链接或base_token>"
   ```
2. **由模型进行语义判断与核对**（参考 `references/feishu-schema-heuristics.md`）：
   - 定位承载本人题目的提交子表（`table_id`）及本人题目行（`record_id -> task_id`）；
   - 精确区分**提交包附件列**（如 `完整提交包.zip`）与**超大包互斥链接列**（如 `完整提交包（附件无法上传时使用）`）；
   - 同时纳入**静态质检**与**动态终检**的状态列、不通过原因列、报告附件列及 `返修状态` 列。
3. **经用户确认映射无误后落盘并建立基线**：
   ```bash
   python3 "<LOOP_SKILL_DIR>/scripts/lark_discover.py" save-profile --workspace "$PWD" --profile-json '@/tmp/confirmed_profile.json'
   python3 "<LOOP_SKILL_DIR>/scripts/lark_watch_daemon.py" --workspace "$PWD" --init
   ```
4. **启动低打扰本地监测与告警通道（分级推荐）**：
   - **默认推荐（零刷屏 · 系统后台守护 + 桌面弹窗 + 对话自动读队列）**：
     ```bash
     python3 "<LOOP_SKILL_DIR>/scripts/lark_watch_daemon.py" --workspace "$PWD" --install-systemd --interval 180
     ```
     后台每 3 分钟静默轮询一次，**无变化完全不打扰**；一旦有变即自动安全下载解压报告（防 Zip-Slip）、弹桌面通知并写入 `.watch/pending_alerts.jsonl` 供随时切入对话框处理。
   - **新领题目动态同步**：若用户在飞书表新领了题目，随时运行 `--sync-records` 自动纳入监控：
     ```bash
     python3 "<LOOP_SKILL_DIR>/scripts/lark_watch_daemon.py" --workspace "$PWD" --sync-records
     ```
   - **对话内实时值守模式（推荐用 `--wait` 后台阻塞脚本，严禁高频 LLM Cron 白烧 Token！）**：
     当用户要求在当前会话实时等结果并自动返修时，以后台异步命令启动 `--wait`（排队、`质检中` 及未结单队列瞬态释放期间纯 Python 循环 **0 模型 Token 消耗**，仅当真实新 `通过` 或新 `不通过`/新报告落盘时脚本才 `exit 0` 一次性唤醒模型）：
     ```bash
     PYTHONDONTWRITEBYTECODE=1 python3 -B "<LOOP_SKILL_DIR>/scripts/lark_watch_daemon.py" --workspace "$PWD" --wait --interval 60
     ```

---

### 阶段三：收到变动告警后的「四步闭环返修引擎」

每当监测脚本捕获到质检报告更新或状态/原因变动，严格按以下 4 步推进，**严禁跳步**：

#### Step 1 · 对比前几轮报告，精准定性是否为新引入的回归错误
```bash
python3 "<LOOP_SKILL_DIR>/scripts/report_delta.py" \
  /path/to/new_report_or_zip \
  --prior /path/to/round1_report /path/to/round2_report \
  --prev-zip /path/to/prev_submitted.zip \
  --curr-zip /path/to/curr_submitted.zip \
  --out-dir ./reports/_delta_current
```
*(原生支持直接传入未解压的飞书 `.zip` 报告附件、已解压目录或 `report.json`；多份 `--prior` 历史报告默认按内嵌时间戳/mtime 自动升序重排，如需按传入顺序请显式附加 `--preserve-order`)*
- 审阅四象限定性结果：🔴 `REGRESSION_NEWLY_INTRODUCED`（上轮改动新引入回归）｜🟠 `CARRYOVER_INCOMPLETE_FIX`（前轮未修透/副本遗漏）｜🟡 `NEWLY_EXPOSED_LEGACY`（评审深挖存量项）｜🔵 `PLATFORM_OR_INSPECTION_FAULT`（平台侧故障，**严禁盲目改包**）。

#### Step 2 · 实施最优的最小可行面修复（Minimal Viable Surface）
- 严格遵循 `references/minimal-repair-playbook.md` 列出《三栏最小修复契约》（必改最小根因集 + 全关联副本清单 + 冻结红线清单）；
- 由主力强模型执行最小化精准修改，严禁篡改冻结历史轨迹或原始实验分数。

#### Step 3 · 上传前强制底稿验卷、波及对账与本地预检 `.zip` 报告锁死（严禁仅跑静态脚本直接上传！）
1. **生成返修波及半径对账单与空白预检考卷（`local_preqa_pack.py prepare`）**：
   ```bash
   PYTHONDONTWRITEBYTECODE=1 python3 -B "<QA_SKILL_DIR>/scripts/local_preqa_pack.py" prepare \
     /path/to/repaired_bundle_dir \
     --prev-bundle /path/to/curr_submitted.zip \
     --out-dir /tmp/preqa_repair
   ```
2. **模型逐项填满 `/tmp/preqa_repair/preqa_worksheet.json` 并通过程序验卷打包（`finalize`）**：
   - 必须逐条处置 `blast_radius_ledger.items`（所有被替换旧字面量如旧卡型、旧 UID、旧参数在全包的残留命中），并填满 6 工程组 + 6 合同组 + `0.5.6-current.2` + `rev 727` + 41 核心检查项的正向 `summary` 与真实 `path:start-end` 证据；
   ```bash
   PYTHONDONTWRITEBYTECODE=1 python3 -B "<QA_SKILL_DIR>/scripts/local_preqa_pack.py" finalize \
     /path/to/repaired_bundle_dir \
     --worksheet /tmp/preqa_repair/preqa_worksheet.json \
     --out-dir ./reports/_local_preqa
   ```
   *(产出与官方严格区分命名的 `./reports/_local_preqa/<task>_local_preqa_<ver>_<ts>.zip` 报告压缩包及内嵌 `local_preqa_gate_receipt.json` 凭条)*
3. **执行最小可行面 Diff + 冻结红线 + 双轨闸门 + 预检凭条联合核验**：
   ```bash
   PYTHONDONTWRITEBYTECODE=1 python3 -B "<LOOP_SKILL_DIR>/scripts/verify_minimal_fix.py" \
     /path/to/repaired_bundle_dir \
     --prev-bundle /path/to/curr_submitted.zip \
     --allowed-files workspace/harbor_task/tests/grader.py \
     --require-preqa \
     --preqa-zip ./reports/_local_preqa/<task>_local_preqa_<ver>_<ts>.zip \
     --out-dir ./reports/_verify_current
   ```
   - 必须全部通过：① 修改文件 100% 落在最小白名单且未触碰冻结历史证据；② 无 `.pyc`/`__pycache__`/CRLF/多余 `task.toml`；③ 语法全过；④ `P0 == 0` 且 `new_gate_regressions == 0`；⑤ `local_preqa_gate_receipt` 哈希与待传包完全一致且 `upload_ready == true`。

#### Step 4 · 洁净打包、凭条绑定上传与标记「返修完成」
1. **洁净重打包并生成附带 `--preqa-zip` 凭条核验的 Dry-Run 上传预案**：
   ```bash
   PYTHONDONTWRITEBYTECODE=1 python3 -B "<LOOP_SKILL_DIR>/scripts/publish_submission.py" pack /path/to/repaired_bundle_dir ./submissions/<task>-完整提交包-v<N+1>.zip
   PYTHONDONTWRITEBYTECODE=1 python3 -B "<LOOP_SKILL_DIR>/scripts/publish_submission.py" publish \
     --workspace "$PWD" \
     --task-id <task> \
     --zip ./submissions/<task>-完整提交包-v<N+1>.zip \
     --preqa-zip ./reports/_local_preqa/<task>_local_preqa_<ver>_<ts>.zip
   ```
2. **向用户展示预演摘要及本地预检 `.zip` 报告结论，请求明确授权**（未经确认绝不写飞书！）。
3. **获用户明确同意后，执行四步原子写回与线上回读核验**（未传有效 `--preqa-zip` 将被脚本硬拦截 `exit(2)`）：
   ```bash
   PYTHONDONTWRITEBYTECODE=1 python3 -B "<LOOP_SKILL_DIR>/scripts/publish_submission.py" publish \
     --workspace "$PWD" \
     --task-id <task> \
     --zip ./submissions/<task>-完整提交包-v<N+1>.zip \
     --preqa-zip ./reports/_local_preqa/<task>_local_preqa_<ver>_<ts>.zip \
     --user-authorized
   ```
   *(自动完成：校验线上非 `质检中` 且互斥链接列为空 -> 上传新 zip -> 移除旧附件 Token -> 更新 `返修状态=返修完成` -> 回读确认唯一附件与状态 -> 记入 `.watch/publish_history.jsonl`)*

---

## 参考文档
- `references/feishu-schema-heuristics.md`：飞书多维表字段语义映射与权限边界指南
- `references/minimal-repair-playbook.md`：最小可行面修复法则、冻结红线与上传安全纪律
