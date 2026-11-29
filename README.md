# autoresearch-loop (v4.0 Clean-Slate Feishu Watch & Repair Skill)

面向已提交 AutoResearch / Harbor 题包的**飞书账号自适应绑定、智能寻表盯盘、实时对话框告警与四步闭环返修 Skill**。

> 旧版 `v2.x ~ v3.x` 代码已完整归档至 `legacy/v3-archive` 分支。交付前未提交题包的深度自检与多题包编排由配套仓库 `adversarial-engineering-qa` (v4.0) 提供，并在本仓库 `verify_minimal_fix.py` 中自动联动调用。

## 核心脚本一览

- `scripts/lark_onboard.py` — 检测 `lark-cli` 与个人飞书绑定状态，未绑定时生成交互引导
- `scripts/lark_discover.py` — 解析飞书 Wiki / Docx / Base 链接，自动识别提交表、本人题目记录与质检/终检列，保存 `.watch/watch_profile.json`
- `scripts/lark_watch_daemon.py` — 本地轻量增量监测守护，自动拉取解压新质检报告并向模型对话框主动告警（支持 Antigravity `schedule` 与 `systemd --user` 定时器）
- `scripts/report_delta.py` — **Step 1**：多轮质检报告与 `source_manifest` SHA-256 对比，精准定性「新引入回归错误」vs「未修净残留」vs「新暴露存量」vs「平台侧故障」
- `scripts/verify_minimal_fix.py` — **Step 3**：最小可行面文件白名单 diff、冻结轨迹保护、语法检查与 `adversarial-engineering-qa` 硬闸门零回归联审
- `scripts/publish_submission.py` — **Step 4**：`bsdtar` 洁净打包、评测进行态避让锁、用户授权门禁与「传新包 -> 删旧包 -> 标返修完成 -> 线上回读确认」原子发布器
