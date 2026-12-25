# S15 · 本机维护页只读摘要（本地实验）

2026-12-25 深夜。对应 23 号清单 S15「维护页可视化」的第一块。`phone/maintenance.py` 汇总**只读计数**，不输出任何原文、问题或草稿正文：

- `summary(lab, index_dir=None, audit=None, now=None)` 返回：
  - `archive_daily`：`Daily/` 下 `.txt` 文件数与总字节；
  - `archive_files`：归档根目录文件数与总字节；
  - `memory_db`：记忆库 sqlite 文件是否存在/大小；
  - `index`：每个 `archive-*.sqlite3` 的文件名、大小、可见记录数与按类别计数（只读打开）；损坏文件标 `unreadable` 不影响其他项；
  - `audit`：审计 JSONL 行数与按 outcome 计数（不返回条目正文）。
- 新增 `ArchiveIndex.stats()`（维护页可直接调用）：owner 前缀、可见记录数、按类别计数、文件字节。
- **测试** `test_maintenance.py` 3 项：摘要只含计数不含正文/记忆文本、索引/审计计数正确；未启用/缺路径优雅返回；损坏索引文件只标 `unreadable` 不抛异常。
- **未做**：未接到 `monitor.html` 或 `/state`（当前 `/state` 只加了两行 `archive_rag`/`archive_index` 开关状态）；没有前端重建/撤权操作按钮；没有做 `/state` 的完整摘要接口。
