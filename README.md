# autoresearch-loop (`v4.5.2` · 飞书自适应盯盘与四步闭环返修 Skill)

面向已提交 AutoResearch / Harbor 论文评测题包的**飞书账号对话内一键绑定、智能寻表盯盘、低打扰本地告警与四步最小可行面闭环返修 Skill**。

> - 旧版 `v2.x ~ v3.x` 已归档至 `legacy/v3-archive` 分支。
> - 未提交题包的交付前深度质检与多包编排由姊妹仓库 [`adversarial-engineering-qa`](https://github.com/baimocn/adversarial-engineering-qa)（`v4.6.1` 强制底稿验卷与双轨泛化闸门版）提供，并在本仓库 `scripts/verify_minimal_fix.py` 中自动联动调用；其 `local_preqa_pack.py` 产出的哈希绑定凭条是本仓库真实上传的**强制准入凭证**。

---

## 核心特性

1. **对话内非阻塞设备流扫码绑定**（`scripts/lark_onboard.py`）：自动检测 `lark-cli` 绑定与 Token 活性；未绑定时通过 `--start-login` / `--complete-login` 在对话内直接给出授权链接与二维码，无需切终端手敲登录命令。
2. **智能寻表与动态同步新领题目**（`scripts/lark_discover.py`、`scripts/lark_watch_daemon.py`）：解析飞书 Wiki / Docx / Base 链接，精准识别提交表、个人题目记录、附件列与超大包互斥链接列，并支持 `--sync-records` 随时纳入新领题目。
3. **零刷屏本地静默守护与防 Zip-Slip 下载**：支持 `systemd --user` 后台定时轮询、桌面弹窗提醒与 `.watch/pending_alerts.jsonl` 对话队列；下载解压报告内置路径穿越（Zip-Slip）防护。
4. **四步最小可行面闭环返修引擎**：
   - **Step 1 · 多轮对比定性回归**（`scripts/report_delta.py`）：原生直读未解压飞书 `.zip` 报告、已解压目录或 `report.json`，按内嵌时间戳/mtime **自动时序升序重排多份 `--prior` 历史报告**（支持 `--preserve-order` 显式顺序），结合 `source_manifest` SHA-256 输出四象限定性（`REGRESSION_NEWLY_INTRODUCED` / `CARRYOVER_INCOMPLETE_FIX` / `NEWLY_EXPOSED_LEGACY` / `PLATFORM_OR_INSPECTION_FAULT`）；
   - **Step 2 · 最小可行面修复**：依据 `references/minimal-repair-playbook.md` 锁定最小根因集、关联副本与冻结红线；
   - **Step 3 · 双重闭环重验**（`scripts/verify_minimal_fix.py`）：校验最小文件白名单 Diff、冻结轨迹零篡改、无 `.pyc`/CRLF/多余 `task.toml`、语法全过，并自动联动 `adversarial-engineering-qa` 双轨硬闸门验证零回归；传入 `--preqa-zip` 时同步核验本地预检凭条与待传包哈希绑定；
   - **Step 4 · 洁净打包与受控原子发布**（`scripts/publish_submission.py`）：`bsdtar` 洁净打包（强制 LF 行尾与 `.sh` 可执行位校验）、评测进行态避让锁、强制 Dry-Run 预演与用户授权门禁，**真实上传强制要求 `--preqa-zip` 本地预检凭条且哈希绑定一致、`upload_ready == true`**，获批后原子执行「上传新包 → 移除旧附件 → 标记返修完成 → 线上回读核验」。

---

## 核心脚本与目录结构

- `SKILL.md` — Skill 主控协议（阶段一绑定 → 阶段二寻表盯盘 → 阶段三四步闭环返修）
- `scripts/lark_onboard.py` — 飞书 CLI / Token 活性检查与对话内 Device Flow 登录初始化/完成
- `scripts/lark_discover.py` — 飞书文档/多维表结构探查与 `.watch/watch_profile.json` 落盘
- `scripts/lark_watch_daemon.py` — 后台增量监测守护、新领题目动态同步（`--sync-records`）与未读告警队列
- `scripts/report_delta.py` — **Step 1**：多轮质检报告（自动按时间排序）与包清单 SHA-256 回归定性引擎
- `scripts/verify_minimal_fix.py` — **Step 3**：最小可行面白名单 Diff、冻结面守卫与 `adversarial-engineering-qa` 联审
- `scripts/publish_submission.py` — **Step 4**：`bsdtar` 洁净打包、Dry-Run 预演与 `--user-authorized` 四步原子发布器
- `references/` — 飞书表字段启发式映射 `feishu-schema-heuristics.md` 与最小修复手册 `minimal-repair-playbook.md`
- `tests/` — 返修流水线回归单测套件 `test_repair_pipeline.py`（涵盖乱序历史报告自排序、原装 `.zip` 解析、CRLF/冻结面拦截与 Zip-Slip 防护）

---

## 快速开始

```bash
# 1. 检测个人飞书绑定状态与未读后台告警
python3 scripts/lark_onboard.py --verify-live
python3 scripts/lark_watch_daemon.py --workspace "$PWD" --pending-alerts

# 2. 探查飞书提交表并部署静默后台守护（每 3 分钟轮询一次）
python3 scripts/lark_discover.py inspect "<飞书文档或Base链接>"
python3 scripts/lark_watch_daemon.py --workspace "$PWD" --install-systemd --interval 180

# 3. Step 1：对比最新报告与多轮历史报告（自动按时间排序，支持直接传 .zip）
python3 scripts/report_delta.py /path/to/new_report.zip \
  --prior /path/to/r1_report.zip /path/to/r2_report.zip \
  --prev-zip /path/to/prev.zip --curr-zip /path/to/curr.zip \
  --out-dir ./reports/_delta_current

# 4. Step 3：最小可行面与双轨硬闸门联审（--preqa-zip 同步核验本地预检凭条）
python3 scripts/verify_minimal_fix.py /path/to/repaired_dir \
  --prev-bundle /path/to/curr.zip \
  --allowed-files workspace/harbor_task/tests/grader.py \
  --preqa-zip ./reports/_local_preqa/<task>_local_preqa_<ver>_<ts>.zip \
  --out-dir ./reports/_verify_current

# 5. Step 4：洁净打包 -> Dry-Run 预演 -> 用户确认后原子发布（真实上传必须附带 --preqa-zip）
python3 scripts/publish_submission.py pack /path/to/repaired_dir ./submissions/task-vN.zip
python3 scripts/publish_submission.py publish --workspace "$PWD" --task-id <task> --zip ./submissions/task-vN.zip \
  --preqa-zip ./reports/_local_preqa/<task>_local_preqa_<ver>_<ts>.zip
# 获用户明确同意后追加 --user-authorized 执行写入；缺少凭条或哈希不一致会被直接阻断

# 6. 运行返修流水线单元测试
python3 tests/test_repair_pipeline.py -v
```

---

## 版本演进

- **`v4.5.2`**：**原生内置 `--wait` 零 Token 对话值守阻塞等待器**（`scripts/lark_watch_daemon.py --wait --interval 60`）——替代高频唤醒大模型的定时 Cron：在纯 Python 后台循环轮询并自动容忍瞬时网络超时，自动过滤 `质检中` 及未清除 `返修完成`/无新报告的队列瞬态释放重试（全程 **0 模型 Token 消耗**），仅在真实新 `通过` 或新 `不通过` 报告落盘时退出并一次性唤醒 Agent 执行后续闭环。
- **`v4.5.1`**：① **精准化 `report_delta.py` 回归定性（消除假新回归告警）**：未提供上轮题包清单（`--prev-zip`）时不再伪造 `REGRESSION_NEWLY_INTRODUCED`，而是归为 `NEWLY_EXPOSED_LEGACY`；有清单对比时进一步识别报告首句指名的主缺陷实现文件（如 `starter/evaluate.py`）是否真在上轮改动过，避免仅因参照文件改过无关行而将历史双端漂移误标为新回归；② **非脚本文件整篇行尾翻转噪音守卫**：`verify_minimal_fix.py` 新增 `diff.line_ending_warnings`，自动提示修改 `.md`/`.json`/`.py` 时意外将 `CRLF <-> LF` 全篇翻转造成的百行 diff 噪音；配套新增 `v4.5.1` 回归单测。
- **`v4.5.0`**：① **修复大附件上传静默丢包致空单元格误标「返修完成」的高危缺陷**（`publish_submission.py` 新增 Step A.1 上传后立即回读门禁：未确认新 `file_token` 与文件名真实落表前，严禁执行 Step B 删旧附件与 Step C 标 `返修完成`；Step D 最终 `verified_ok == false` 时强制返回非零退出码 `3`，杜绝静默 `rc=0`）；② **`pack` 通用容器打包规范对齐 rev 819**：自动将全包 `.dockerignore` 权限归一化为 `0644`（防止 `0444` 导致 BuildKit 构建失败），将 `workspace/harbor_task/` 全部活跃 `.sh`/`.bash` 归一化为 `0755` LF，并在 Python `zipfile` 打包分支写入确定性时间戳与 POSIX 权限位；③ `verify_minimal_fix.py` 同步透传 `static_056` / `rollout_rev689` 双轨独立裁决与计数；④ 新增 `test_v450_publish_pre_delete_readback_guard_exit_code_and_dockerignore_perms` 回归单测。
- **`v4.4.0`**：① `report_delta.py` 新增 `0.5.6-current.2` 多 `check_id` 扇出同根因（相同 `code + reason`）自动聚合；② `verify_minimal_fix.py` 采用去行号多重集（`Counter`）签名比对，彻底消除文件增删行引发的既有告警行号偏移假回归，并将 `train.log` / `run.log` / `result.json` 纳入冻结证据保护；③ `publish_submission.py` 支持按包体积自适应上传超时保护；④ **上传准入凭条门禁**：`publish --user-authorized` 强制要求 `--preqa-zip <task>_local_preqa_*.zip`（由姊妹仓库 `adversarial-engineering-qa v4.5` 的 `local_preqa_pack.py` 生成），经 `verify-receipt` 核验整包树 SHA-256 绑定一致、`inspection_complete == true`、双轨 `P0 == 0`、`upload_ready == true` 后方可上传，杜绝未审透漏项的隧道视野式返修反复打回；`verify_minimal_fix.py --preqa-zip` 同步接入该核验。
- **`v4.3`**：`report_delta.py` 新增多份 `--prior` 历史报告按 JSON 时间戳 / mtime 自动时序升序重排（及 `--preserve-order` 开关），彻底避免手工乱序传参颠倒「新引入回归」与「历史残留」定性；配套更新回归单测。
- **`v4.1`**：新增对话内 Device Flow 飞书登录、`--sync-records` 新领题目动态同步、原装 `.zip` 报告直读、Zip-Slip 路径防护与打包前 CRLF/可执行位校验。
- **`v4.0`**：Clean-slate 重构，与 `adversarial-engineering-qa` 解耦并建立四步闭环返修流水线。
