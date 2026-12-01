# 最优最小可行面修复与冻结红线实战手册（Minimal Viable Surface Playbook）

## 一、为什么返修最忌讳「大面积重构」？

在 38+ 份真实平台返修报告统计中，**超过 40% 的二轮/三轮打回并非原问题没修，而是上一轮修补动作过大引入了新回归错误**（例如：顺手格式化文件改坏了冻结 AST 哈希、改了 `grader.py` 阈值忘了同步改 `instruction.md`、或误把平台偶发网络失败当成 Dockerfile 错误改出了离线源签名故障）。

---

## 二、动刀前必列《三栏最小修复契约》

每当 `report_delta.py` 完成 Step 1 定性后，执行 Step 2 代码修改前必须先明确以下三栏：

1. **【改什么】最小根因面 + 关联副本全集**：
   - 若存在两个等价修复方向（如「在 `grader.py` 删掉超范围的 2 行目录拦截」vs「修改英文 `instruction.md` 题面并牵动校准论证」），**永远优先选择不触碰已验证科学协议、不破坏已固化校准证据、改动文件数最少的一侧**。
   - 涉及常数、路径、指标名或公式改动时，必须同步检索 `instruction.md`、`task.toml`、`tests/`、`solution/`、`supplement/` 五处副本，一次闭环。
2. **【绝不碰什么】冻结红线清单**：
   - 严禁篡改历史实跑轨迹（`trajectory*.json*`）与原始实验日志数值；
   - 严禁伪造未实际运行的 `reward.json` / `reward.txt` 分数或 SHA-256；
   - 严禁修改本次报告未报错且与根因无关的算法/依赖模块。
3. **【何时严禁改包】平台/环境侧故障分流**：
   - 当 `report_delta.py` 定性为 `PLATFORM_OR_INSPECTION_FAULT`（如 `responsibility == "platform" | "inspection"`，或内场拉取平台官方基础镜像瞬时超时、宿主机盘满）时，**保持原题包字节级不动**，直接向用户输出飞书申诉/申请重跑的标准说明。

---

## 三、飞书四步原子回写安全纪律

1. **绝不盲写**：首次执行 `publish_submission.py publish` 必须**不带** `--user-authorized` 输出预演摘要（目标表、记录 ID、新包大小与 SHA-256、拟移除旧附件 Token、拟写入状态），经用户在对话中明确授权后方可带 `--user-authorized` 写入。
2. **避让评测进行态**：线上状态含 `质检中` / `终检中` / `评测中` 时严禁上传替换附件。
3. **先传新包、再删旧包、后改状态、最终回读**：严格保证任何时刻单元格内不出现空包断档，且最终严格只剩 **1 个**最新 `.zip` 附件。
4. **本地预检 `.zip` 凭条硬锁（v4.5 铁律）**：
   - 任何返修包在打包上传前，必须通过 `local_preqa_pack.py prepare -> 模型填满底稿与 blast_radius_ledger -> finalize` 生成 `<task>_local_preqa_<ver>_<ts>.zip`；
   - `publish_submission.py publish --user-authorized` 强制校验 `--preqa-zip` 内嵌的 `local_preqa_gate_receipt.json` 与待上传 `.zip` 整包树 SHA-256 逐位一致且 `upload_ready == true`；改了哪怕 1 个字节未重新验卷，脚本直接阻断上传；
   - 本地预检包统一带 `local_preqa` 命名前缀与 `"is_official_platform_report": false` 标记，`report_delta.py` 严禁将其与飞书下载的平台官方质检报告混用。
