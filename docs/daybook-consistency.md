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
