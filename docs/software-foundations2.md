# 软件基础补强（二）：S12 任务统一与 S9 本地归档恢复演练

2026-12-25 晚，接 [software-foundations.md](software-foundations.md)。两个模块同样只用代码生成的虚构数据，不联网、不调用模型、不写真实档案，未接手机 UI 或线上 0.35 默认行为。

## S12 · 手机提醒与电脑待办统一视图 `phone/task_unify.py`

手机 `Reminder.java` 与电脑 `Planner` 各自保存提醒，0.29–0.30 只统一了展示。本模块是纯内存、确定性的合并层：

- `UnifiedTask(id, text, due, state, source, origin, note)`：统一状态 `open / done / cancelled / tentative`；`source` 为 `pc` 或 `phone`。
- `pc_tasks(planner_state, owner=None)`：从 `Planner` 的 `added`/`closed`/`later` 构造；`candidate` 行是 `tentative`，已关闭是 `done`，`later` 覆盖到期时间；可按 owner 过滤。
- `phone_tasks(reminders)`：从手机提醒快照（`id/text/due|at/done/cancelled/repeat`）构造；空文本忽略。
- `merge(pc, phone)`：按「规范化文本 + 到期分钟」去重（同文同时间只留一条，优先保留 PC 项并在 `note` 记 `alias:<手机id>`）；同文本不同时间不去重；按到期时间排序（无到期最后）。不靠模糊相似度猜匹配。
- `find(items, id)` 同时识别别名；`change(items, id, action, now=None)` 支持 `done / reopen / cancel / later`（+15 分钟）并返回新列表；未知 id 抛 `KeyError`，未知动作/`later` 缺 now 抛 `ValueError`。
- `pending(items, now)` 返回已到期的 open/tentative（按到期时间）；`brief(items, now)` 只返回计数与前 5 个标题，供展示，不用于静默写入。
- **测试** `phone/test_task_unify.py` 8 项：两来源合并与排序、同文同时间去重与别名、同文不同时不去重、owner 过滤与候选状态、closed/later 状态、四种变更动作与别名、到期与简报、非法状态/空文本/稳定去重键。
- **未做**：未接 `Reminder.java`、`Today.java` 或 `Agent` 的实际写入/同步；不发送任何手机请求；未做循环提醒展开、跨时区、冲突解决（两来源改同一事项时以调用方选择为准）；未改手机包或后台任务。

## S9 · 本地归档备份/恢复演练 `phone/archive_recovery.py`

`personal-archive-design.md` 要求先以合成资料演练目录/清单/版本/校验/恢复，再做真实 OBS。本模块做本机、离线、合成的那一半：

- `snapshot(sources, target_dir, version=..., now=...)`：把调用方给出的文件写入 `target_dir/blobs/<sha256>` 内容寻址副本和 `manifest.json`（format 1、version、created、entries: name/size/sha256/blob）；不覆盖已有清单；复制后校验哈希。
- `verify(target_dir)`：逐条核对清单格式、文件名合法性、blob 存在、大小与 SHA-256；返回 `(ok, problems)`，不在第一个坏项停下。
- `restore(target_dir, restore_dir)`：先完整 `verify`，通过后复制并逐文件再校验哈希；目标目录非空时拒绝，不静默覆盖。
- `drill(sources, work_dir, now=...)`：create → verify → 故意损坏一份副本 → verify 检出 → restore 拒绝损坏快照 → 从完好快照恢复并逐字节比对源 → 非空目标拒绝；返回 `ok`、`steps`、文件数、字节数、恢复字节数、版本。
- **测试** `phone/test_archive_recovery.py` 6 项：清单与哈希、重复快照拒绝、损坏/缺块检出、恢复与损坏拒绝、清单篡改/非法路径/坏 JSON、完整演练步骤与可重复性、空来源与缺源报错。
- **边界**：**不是加密，也不是异机恢复**。blob 与清单都在同一目录；没有独立恢复密钥、第二副本或 OBS 上传。`manifest.json` 里的文件名来自源文件 basename，恢复时拒绝含 `/`、`\\`、`..` 的名字。真实归档恢复还需：独立保管的密钥/恢复材料、离机副本、恢复后的索引重建（可接 `archive_index.rebuild`）与人工核对。

## 验证

- 新增 `test_task_unify.py` 8 项、`test_archive_recovery.py` 6 项，均通过；连同此前 S3/S6/S7 的 22 项和原有实验，`DSH-test.py experiments` 现含 7 个文件。
- 未改手机包、未改固件、未重启正式后台、未改线上 0.35 默认行为。
