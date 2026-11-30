# autoresearch-loop (`v4.3` · 飞书自适应盯盘与四步闭环返修 Skill)

面向已提交 AutoResearch / Harbor 论文评测题包的**飞书账号对话内一键绑定、智能寻表盯盘、低打扰本地告警与四步最小可行面闭环返修 Skill**。

> - 旧版 `v2.x ~ v3.x` 已归档至 `legacy/v3-archive` 分支。
> - 未提交题包的交付前深度质检与多包编排由姊妹仓库 [`adversarial-engineering-qa`](https://github.com/baimocn/adversarial-engineering-qa)（`v4.3.1` 双轨版）提供，并在本仓库 `scripts/verify_minimal_fix.py` 中自动联动调用。

---

## 核心特性

1. **对话内非阻塞设备流扫码绑定**（`scripts/lark_onboard.py`）：自动检测 `lark-cli` 绑定与 Token 活性；未绑定时通过 `--start-login` / `--complete-login` 在对话内直接给出授权链接与二维码，无需切终端手敲登录命令。
2. **智能寻表与动态同步新领题目**（`scripts/lark_discover.py`、`scripts/lark_watch_daemon.py`）：解析飞书 Wiki / Docx / Base 链接，精准识别提交表、个人题目记录、附件列与超大包互斥链接列，并支持 `--sync-records` 随时纳入新领题目。
3. **零刷屏本地静默守护与防 Zip-Slip 下载**：支持 `systemd --user` 后台定时轮询、桌面弹窗提醒与 `.watch/pending_alerts.jsonl` 对话队列；下载解压报告内置路径穿越（Zip-Slip）防护。
4. **四步最小可行面闭环返修引擎**：
   - **Step 1 · 多轮对比定性回归**（`scripts/report_delta.py`）：原生直读未解压飞书 `.zip` 报告、已解压目录或 `report.json`，按内嵌时间戳/mtime **自动时序升序重排多份 `--prior` 历史报告**（支持 `--preserve-order` 显式顺序），结合 `source_manifest` SHA-256 输出四象限定性（`REGRESSION_NEWLY_INTRODUCED` / `CARRYOVER_INCOMPLETE_FIX` / `NEWLY_EXPOSED_LEGACY` / `PLATFORM_OR_INSPECTION_FAULT`）；
   - **Step 2 · 最小可行面修复**：依据 `references/minimal-repair-playbook.md` 锁定最小根因集、关联副本与冻结红线；
   - **Step 3 · 双重闭环重验**（`scripts/verify_minimal_fix.py`）：校验最小文件白名单 Diff、冻结轨迹零篡改、无 `.pyc`/CRLF/多余 `task.toml`、语法全过，并自动联动 `adversarial-engineering-qa` 双轨硬闸门验证零回归；
   - **Step 4 · 洁净打包与受控原子发布**（`scripts/publish_submission.py`）：`bsdtar` 洁净打包（强制 LF 行尾与 `.sh` 可执行位校验）、评测进行态避让锁、强制 Dry-Run 预演与用户授权门禁，获批后原子执行「上传新包 → 移除旧附件 → 标记返修完成 → 线上回读核验」。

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

# 4. Step 3：最小可行面与双轨硬闸门联审
python3 scripts/verify_minimal_fix.py /path/to/repaired_dir \
  --prev-bundle /path/to/curr.zip \
  --allowed-files workspace/harbor_task/tests/grader.py \
  --out-dir ./reports/_verify_current

# 5. Step 4：洁净打包 -> Dry-Run 预演 -> 用户确认后原子发布
python3 scripts/publish_submission.py pack /path/to/repaired_dir ./submissions/task-vN.zip
python3 scripts/publish_submission.py publish --workspace "$PWD" --task-id <task> --zip ./submissions/task-vN.zip
# 获用户明确同意后追加 --user-authorized 执行写入

# 6. 运行返修流水线单元测试
python3 tests/test_repair_pipeline.py -v
```

---

## 版本演进

- **`v4.3`**：`report_delta.py` 新增多份 `--prior` 历史报告按 JSON 时间戳 / mtime 自动时序升序重排（及 `--preserve-order` 开关），彻底避免手工乱序传参颠倒「新引入回归」与「历史残留」定性；配套更新回归单测。
- **`v4.1`**：新增对话内 Device Flow 飞书登录、`--sync-records` 新领题目动态同步、原装 `.zip` 报告直读、Zip-Slip 路径防护与打包前 CRLF/可执行位校验。
- **`v4.0`**：Clean-slate 重构，与 `adversarial-engineering-qa` 解耦并建立四步闭环返修流水线。
