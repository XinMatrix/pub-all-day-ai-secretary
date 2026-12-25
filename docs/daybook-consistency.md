# S4 · 晚到 AI 整理与日记目录一致性检查（本地实验）

2026-12-25 深夜。对应 23 号清单 S4「AI 整理后的目录与 RAG 一致性」。`phone/daybook_consistency.py` 是**只读检查器**：不修改 DayBook、不调用模型、不联网。

## 检查内容

- `stale_annotations(rows, raw_by_uid)`：`source == "AI"` 的行，其 `title` 必须是该行原始转写（`raw_by_uid[uid]`）的子串；不是则报告 `title_not_in_raw`（例如目录被改写、模型回了别段文本）。没有原始转写时不臆断。
- `late_plan_overwrite(rows)`：AI 标注的 `安排/待定/待确认` 行，如果后面还有更晚的、非 AI 的同主题行（`安排/待定/待确认/取消`），则报告 `older_ai_plan_after_later_human`——晚到的旧标注不能盖过后来的人工安排。
- `overview_consistent(rows)`：`overview()` 生成的简介必须包含最近至多 3 条 AI `日常` 标题（即目录确实反映了这些 AI 条目）。
- `check(rows, raw_by_uid, now)`：汇总 `ok`、`stale`、`late_plan`、`overview_ok`、`overview_issues`、`current`（当前各餐/日程 uid）与检查时间。

## 与现有 `DayBook.annotate` 的关系

现有 `annotate` 只改 `row.tags`、把 `source` 标为 `AI`，且只在 `row.source == "听到"` 时生效（已被标注的行不会再次被改），旧安排被后来的人工行覆盖由 `current()` 按 offset 取最新保证。本检查器用于**验证/监控**晚到整理后的目录状态，供维护页或离线审计调用；当前**未接入**线上 `enqueue_index`/`annotate` 的写入路径，也没有自动修复。

## 验证

`phone/test_daybook_consistency.py` 6 项：AI 标题不在原文报 stale；晚到 AI 计划落后于更晚人工安排报 late_plan 且 `current()` 仍是人工行；无人工后续时不报；overview 含 AI 日常标题；干净用例 `ok=True`；`classify` 冒烟不变。全部通过。未改 `day_book.py` 或线上行为。

## 追加：2026-12-26 凌晨 · 把 S4 检查接到写入路径（`DayBook.annotate_guarded`）

- 之前 S4 只是只读检查（`/consistency` + 维护页），后台 `enqueue_index` 仍直接 `DayBook.annotate`，晚到的坏 AI 整理仍可能写进目录。现在：
  - `DayBook.annotate_guarded(date, uid, info)`：在写之前做同样检查——① AI 标题必须出现在该条原文中（否则 `title_not_in_raw` 拒绝）；② 晚到 AI 计划（安排/待定/待确认）若同主题已有**更晚的人工记录**（安排/待定/待确认/取消）则拒绝（`late_plan`），以更晚人工为准；已是 AI 或未找到的跳过。返回 `{applied, reason}`，不含正文。
  - `bridge.py enqueue_index()` 现在调用 `annotate_guarded`；被拒绝时记一条事件「日记整理被 S4 校验拒绝 · …」（只记原因，不含正文）。旧 `annotate` 保留，测试仍可用。
- `phone/daybook_apply.py`：批量应用入口 `apply_annotations(day, date, candidates, write=True)`（返回计数，不含正文）+ 操作者 CLI `--archive-dir --phone-file --date --annotations <json> [--apply]`，**默认预览**，`--apply` 才写。
- 测试：`test_day_book.py` 新增 `test_guarded_annotation_rejects_late_plan_and_ungrounded_title`；`test_day_book.py` 的后台任务测试改为断言 `annotate_guarded`；新增 `test_daybook_apply.py` 6 项、`test_daybook_apply_cli.py` 3 项。`test_day_book`+`test_daybook_apply`+`test_daybook_apply_cli`+`test_daybook_consistency` 30 项通过。
- 未做：真实 AI 整理（后台 `enqueue_index`）的晚到场景真机复测；无「拒绝原因计数」进 `/state`；无自动重试或人工改标题的界面。