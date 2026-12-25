# 把当前配对设备的真实档案导出给只读 MCP（S11 部分）

2026-12-25 晚，接 [mcp-archive.md](mcp-archive.md)。`mcp_archive.py` 原本只读一份虚构 JSON 数据集；`archive_mcp_bridge.py` 增加了一步导出：把**当前配对设备**的 DayBook 语音条目/日记简介、有归属的 `MemoryStore` 记忆、有归属的 `Planner` 提醒，写成 `secretary-mcp-archive/1` 格式的数据集，再交给同一个只读 MCP 服务。

## 用法

```python
from archive_mcp_bridge import export_dataset

info = export_dataset(lab, owner, r"<私有目录>\mcp-dataset.json", days=7)
# info -> {"path", "records", "sources", "owner", "truncated"}
```

然后用现有服务端启动（数据集和审计文件都放私有目录，不入仓库）：

```powershell
& '<python>' -B -X utf8 phone/mcp_archive.py `
  --dataset <私有目录>\mcp-dataset.json `
  --owner <同一 owner> `
  --audit <私有目录>\mcp-audit.jsonl
```

- 导出只包含 `--owner` 对应的记录（DayBook 以配对手机 owner 为准；MemoryStore/Planner 按 owner 字段过滤）；其他设备/所有者的记录不会进入数据集。数据集是**明文**（与 `mcp_archive.py` 的虚构 demo 同格式），必须放在仅本机账户可读的私有目录，不能提交、不能发给别人。
- 每条记录带一条同文本的受控 `source` 快照与 SHA-256；`mcp_archive.py` 启动校验并在每次 `read_source` 时重核来源与指纹，跨 owner 的 ID 统一拒绝。工具仍只有 `search_archive` / `read_source` / `describe_scope`，无写、发、删、文件或命令能力。
- 文本上限：记录正文超过 4000 字符时截断（`truncated` 计数），record 与 source 用同一截断文本以保持指纹一致；`DayBook` 单条原始记录上限 8192 字节，长中文转写可能在写入阶段已受限。
- 导出是**快照**：之后真实档案变化需重新导出；`mcp_archive.py` 每次工具调用重读数据集字节并在变化时重建内存索引，但不会自动回源。
- **未做**：没有在真实 MCP 宿主（DSH/桌面客户端）中做工具调用演练；没有给 MCP 服务加设备认证/鉴权（`--owner` 仍是启动参数）；没有把导出接到线上 0.35 后台或手机入口；没有加密数据集。

## 验证

`phone/test_archive_mcp_bridge.py` 2 项：导出只含当前 owner（他人的记忆/提醒不出现）；导出 JSON 符合 `secretary-mcp-archive/1`；真实启动 `mcp_archive.py` 子进程完成 `initialize` → `search_archive("麻食")` → `read_source` 命中原文，并用他人 ID 调用 `read_source` 得到 `isError`；长文本截断到 4000 且重复导出一致。全部使用合成数据、临时目录，不联网。
