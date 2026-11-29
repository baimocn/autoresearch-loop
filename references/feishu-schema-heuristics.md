# 飞书提交表模型智能寻址指南（Schema Heuristics）

当用户拿到本 Skill 并给出一个飞书文档、知识库（Wiki）或多维表格（Base）链接时，不同批次/项目组的表名和列名可能存在差异。模型须先运行 `scripts/lark_discover.py inspect "<url>"`，再按下表语义复核并组装 `watch_profile.json`：

## 一、`watch_profile.json` 标准结构

```json
{
  "base_token": "IPcOb7OlSadbxAsjUMvcZc3Wn1a",
  "owner": {
    "user_name": "傅铭胜",
    "open_id": "ou_f07842e37250cc424b9701edc6811707"
  },
  "poll_interval_seconds": 180,
  "tables": [
    {
      "table_id": "tblHNtQNFPVwuKiP",
      "table_name": "三期领题表",
      "records": {
        "recvwAHDHqUKJ0": "0340",
        "recvwCzQqh1beR": "2001",
        "recvxeP2AYB9GI": "2768"
      },
      "roles": {
        "task_id_field": "题号",
        "owner_field": "标注专家",
        "package_attachment_field": "完整提交包.zip",
        "aidp_link_field": "完整提交包（附件无法上传时使用）",
        "repair_status_field": "返修状态",
        "watch_status_fields": ["静态质检结果", "静态质检状态", "终检结果", "最佳质检结果"],
        "watch_reason_fields": ["静态质检未通过理由", "终检不通过原因"],
        "watch_attachment_fields": ["静态质检附件"]
      }
    }
  ]
}
```

## 二、关键字段辨析坑点（模型必读）

1. **区分「附件列」与「超大包备用链接列」**：
   - 多维表中经常同时存在 `完整提交包.zip`（`attachment` 类型，存放 `<= 2GB` 的 `.zip` 实体）与 `完整提交包（附件无法上传时使用）` / `完整提交包（附件太大时使用）`（`text/url` 类型，存放 `aidp` 链接）。
   - **平台铁律**：这两列严格互斥！`package_attachment_field` 必须绑定**附件列**，`aidp_link_field` 绑定**备用链接列**。
2. **行级高级权限（`advperm`）下的字段可见性**：
   - 飞书开启高级行权限后，`+field-list` 中无权查看的管理列会显示为 `无权限访问字段`（`not_support`），同时 `+table-list` 的 `records_count` 直接反映**当前登录用户名下可见的记录条数**。
   - `lark_discover.py` 已自动合并 `+record-list` 返回的真实可见列头；若某张子表 `records_count == 0`，说明用户在该表无领题，直接跳过即可。
3. **同时盯住静态质检与动态终检**：
   - 题包通过静态质检后进入内场构建与 Rollout 终检，`watch_status_fields` 与 `watch_reason_fields` 必须同时纳入 `静态质检*` 与 `终检*` 相关列，避免漏报终检打回。
