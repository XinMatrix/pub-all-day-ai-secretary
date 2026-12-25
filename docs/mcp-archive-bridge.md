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

## 追加：2026-12-26 凌晨 · 导出操作者 CLI（S11）

- `archive_mcp_bridge.py` 现在可直接作为 **CLI** 运行（无需手写 Python）：

```powershell
python -B -X utf8 phone/archive_mcp_bridge.py `
  --archive-dir E:\Secretary80-Private\Audio --phone-file <配对 phone.pub> `
  --memory-dir E:\Secretary80-Private\Memory [--plan-dir <含 plan.d80 的目录>] `
  --out <私有目录>\dataset.json [--days 7]
```

- 仍只读当前 owner 的 DayBook/Memory/Planner（`plan-dir` 可选，提供提醒）；输出到**调用者给的私有路径**且是**明文**；只打印条数/来源数/截断数，不打印正文。不自动接后台或手机，需显式运行。
- **真实数据实测**：导出得到 5 条记录 / 5 来源（3,139 字节），与已有 `E:\Secretary80-Private\McpExport\dataset.json` 的 id、文本与 source SHA-256 **逐条一致**；再用官方 MCP Python SDK 宿主检查该导出：`initialize=true`、3 个工具、`search_archive("火锅") count=2`、`read_ok=true`、`foreign_refused=true`、`describe_scope_ok=true`、`ok=true`。
- 测试 `test_archive_mcp_cli.py` 2 项（当前 owner 的 voice/memory/task 都导出、无正文泄漏到输出；坏 phone 文件拒绝且不写）。
- 仍未做：真实 MCP 宿主应用（只有官方 SDK stdio 客户端）；`--owner` 仍是启动参数不是认证；数据集明文、无自动轮换/加密。

## 验证

`phone/test_archive_mcp_bridge.py` 2 项：导出只含当前 owner（他人的记忆/提醒不出现）；导出 JSON 符合 `secretary-mcp-archive/1`；真实启动 `mcp_archive.py` 子进程完成 `initialize` → `search_archive("麻食")` → `read_source` 命中原文，并用他人 ID 调用 `read_source` 得到 `isError`；长文本截断到 4000 且重复导出一致。全部使用合成数据、临时目录，不联网。

## 追加：2026-12-26 凌晨 · 官方 MCP SDK 宿主验证（S11）

- 用 **官方 MCP Python SDK 2.4.1**（`mcp`，装在私有目录 `F:\Android\Secretary80-Lab\mcpdeps`，未 vendored 进仓库）作为真实宿主客户端，通过 stdio 启动仓库的 `mcp_archive.py` 只读服务：`initialize` → `tools/list`（`describe_scope`/`read_source`/`search_archive`）→ `tools/call` 搜索 → 读取命中的 `read_source` → 越权 id 拒绝 → `describe_scope`。
- `phone/mcp_host_check.py`：命令行宿主检查，只打印状态/计数（不含正文）；`test_mcp_host_sdk.py` 1 项（合成数据集，无真实资料；SDK 不在时跳过）。
- **真实数据**：对 `E:\Secretary80-Private\McpExport\dataset.json`（当前配对 owner 的 7 天真实档案导出，5 条记录 diary/voice，3,139 字节）运行 SDK 宿主检查：`initialize=true`、tools 三个、`search_archive("火锅") count=2`、`read_source` id 匹配（recordText 6 字符、source 6 字符）、越权 id `isError=true`、`describe_scope` 正常，`ok=true`。
- 说明：SDK 客户端与仓库手写客户端/服务器同为本地 stdio，无网络；这验证了**官方 SDK 的协议互操作**，不是第三方桌面 MCP 宿主应用。数据集为明文快照，仍放私有目录；`--owner` 仍是启动参数（不是认证）；只读、无写/发/删。
- 审计：`mcp_host_check.py --audit <私有路径>` 可让服务端记录每次工具调用；真实运行 4 次调用（search/read/越权 read/describe_scope）写入 `E:\Secretary80-Private\Audit\mcp.jsonl` 4 行，`params` 只含 `argumentCount`、长度与 SHA-256（无查询词/正文；确认不含「火锅」），越权读取记为 `ok=false reason=not_found`。审计写失败时服务端不返回档案内容。

## 追加：2026-12-26 凌晨 · 维护页一键导出只读 MCP 数据集

- `bridge.py` 新增 `POST /mcp-export`（需 `X-Mcp-Export: yes`、仅 loopback、未启用/忙 409）：把当前配对 owner 的 7 天归档导出到 `--mcp-export-dir` 下的 `dataset.json`（明文、私有目录；**只**当前 owner），成功返回 `{records, sources, truncated}`（只计数）并记事件「MCP 只读数据集已导出」。
- `--mcp-export-dir <私有目录>` 显式开启；`maintenance.mcp_export`（enabled/exists/records/sources/bytes）进 `/state`；`monitor.html` 新增「**导出只读 MCP 数据集**」按钮（确认后调用，显示条数）。
- 真实后台实测：06:28:33 重启为 PID **47108**；`/state maintenance.mcp_export={enabled:true,exists:true,records:5,sources:5,bytes:3139}`；`POST /mcp-export` 返回 `{"records":5,"sources":5,"truncated":0}`，事件「MCP 只读数据集已导出」；数据集与之前 CLI 导出一致（5 条、3,139 字节）。
- 测试 `test_mcp_export_endpoint.py` 3 项（loopback/header、未启用/忙 409、写入含「火锅」的数据集且 `/state` 只报计数）；`test_mcp_export_endpoint` 3 项通过。仍是**明文**数据集、`--owner` 为启动参数不是认证、无自动轮换/加密；接入真实桌面 MCP 宿主仍未做。