# S2 · 语音入口的本地日问法路由（0.36）

2026-12-26 凌晨。对应 23 号清单 S2：语音和文字入口统一到同一秘书内核。0.36 后台启用 `--archive-rag` 后：

- 语音唤醒后的 `daily(prompt, raw)`（`phone/bridge.py`）先看 `voice_local_router.local_intent(prompt)`：
  - 去掉唤醒词（马斯克/小智小智）和「请问/帮我/查一下/看看」等套话；
  - 命中 `archive_bridge.is_day_question` 的短问法（今天/昨天/前天的安排、日记简介/语音日记、我今天说了什么、待办/任务/提醒），且 `web_answer.plan(prompt)` 不识别的 → 直接调用 `research.answer(...)` 走 `ArchiveBridge`/`ArchiveIndex`，**不调用云端搜索、不调用模型**；
  - 回答进入正常 `daily()` 的回复路径（仍可写入日记、进入 `sources` 时间引用）。
- 文字入口 `ask/1` 原本就在 `Research.answer` 里对 `intent.kind == "local"` + `archive_rag=True` 走 `archive_bridge`，现在与语音共用同一 `ArchiveBridge` 内核与同一 `is_day_question` 判定。
- 默认参数不传 `--archive-rag` 时 `research` 为空，不走该分支，行为与 0.35 一致。
- **测试**：`phone/test_voice_local_router.py` 4 项（唤醒词/套话归一化、已知日问法为本地、普通/联网/提醒/计算不是本地、内部问题文本）；`test_bridge`、`test_voice_rounds` 等既有回归通过。

## 追加：2026-12-26 凌晨 · 更多自然问法

- `archive_bridge.py` 路由新增三类（都仍走同一 `_verify` 二次回读、owner 检查、证据上限）：
  - **吃饭记录**（`day_meal`）：`昨天晚餐吃什么` / `昨晚吃了什么` / `昨天午餐吃的什么` / `今天中午吃了什么` / `前天吃的什么` 等。只回答**过去**的吃饭记录；`今天吃什么`、`今天中午吃什么`、`晚上吃什么好` 这类建议/未来问句**不**拦截（`_meal_is_past`），继续走原来的模型路径。改口系列只显示最新一条；没记录就 `insufficient`，不编造。
  - **答应过什么**（`day_promise`）：`我昨天答应过什么` / `昨天答应过什么`；只取日记归为「承诺」主题的记录，不把普通计划/待定饭局当承诺。
  - **今天都干了什么**（`day_did`）：`今天都干了什么` / `昨天做了什么`；列出当天语音记录（不含取消）。
- `is_day_question` 相应扩展；`test_archive_bridge.py` 增补 `test_day_meal_promise_and_did_routes`、`test_meal_suggestion_questions_stay_online`、扩展 `test_day_question_detection`；`test_archive_bridge` 22 项通过；`test_bridge`+`test_voice_local_router`+`test_research`+`test_s5_revocation`+`test_archive_bridge` 63 项通过。
- 语音路径（`voice_local_router.local_intent`）与文字 `ask/1` 共用同一 `is_day_question`，所以这些新问法在两边都能走本地；仍需真机实测。

## 未做 / 边界

- 没有真机语音实测这条路由（需用户手机 0.36 实际说「马斯克，今天有什么安排」）；本机只验证了函数路由与回归，未在模拟器内注入真实转写。
- 当前路由只覆盖 `archive_bridge` 列出的少数日问法；更广的口语问法（「今天的事」「昨晚吃了什么」「这周有什么安排」等）仍走原有模型路径。
- 没有把手机「搜索与记忆」的 UI 提示文案改成新路由说明；未改手机包（仍 0.36）。

## 追加：2026-12-26 凌晨 · 未来日（明天/后天）计划与待办

- `archive_bridge.py` 新增 `_PLAN_FUTURE` / `_AGENDA_FUTURE`（`明天/明日/后天` + 安排/计划/日程/事/做什么/要做什么/待办/任务/提醒等）：`明天有什么安排`、`明天我要做什么`、`明天有哪些待办`、`明天有什么提醒`、`后天有什么安排`、`后天有哪些待办` 均走本地 `_route`，从 Planner 的 due 时间落到对应日期（`_day_records` 按 due 归日），带二次回读与到期引用。
- 只对**计划/待办**启用未来日；`明天日记简介`、`明天我说了什么`、`明天吃什么` 以及 `这周/下周有什么安排` 仍不拦截（走原路径）。未来日没有日记，因此不会回退到「日记简介」，而是如实 `day_plan` insufficient。
- `is_day_question` 同步；`test_archive_bridge` 新增 `test_future_day_plan_and_tasks_route_locally`（明天/后天任务命中、未来日日记/说/吃不本地、空日不编造）；`test_archive_bridge`+`test_voice_local_router` 28 项通过。

## 追加：2026-12-26 凌晨 · 明确日期问法（12月24日 / 上周五 / 周三）

- `archive_bridge.py` 新增 `_explicit_date`：识别 `12月24日…`、`2026年12月24日…`、`2026-12-24…`、`上周五/这周三/下周一/星期X…`，把日期后的句子交给同一套 day 问法（安排/待办/日记/说了什么/做了什么/吃饭（过去）/承诺）。`is_day_question` 同步，因此语音 `voice_local_router` 与文字 `Research` 都自动命中。
- 明确日期可越过 7 天默认回看窗口加载**那一天**（最多 1 天、仍限 180 天内、仍走 owner/二次回读/指纹）；`ArchiveBridge._extra_dates` 与 `ArchiveIndex.ask` 均已接。未来日期只接受安排/待办问法（`12月27日有什么安排`），`12月27日日记简介` 等仍不本地拦截。
- 日期后若不是本地问法（`上周五天气怎么样`、`12月24日提醒我`）不拦截，仍走原模型路径。
- 测试：`test_archive_bridge.py` 新增 `test_explicit_date_questions_route_to_that_date`（上周五/12月18日/2026年12月18日/上周三/12月16日/周三；天气/提醒/写诗不拦截；未来日期只路由安排）；`test_archive_index.py` 新增 `test_explicit_older_date_routes_through_persistent_index`；`test_voice_local_router.py` 增 3 个明确日期用例。`test_archive_index`+`test_archive_bridge`+`test_research`+`test_voice_local_router` 52 项通过（1 跳过：可选 BGE）。
- **真实归档验证**：`12月24日有什么安排` → answered（12月24日的安排：晚上吃火锅；`voice/voice-20261224-…`）；`12月25日说了什么` → answered 2 条（18:52）；`昨天有什么安排`/`昨天说了什么` 仍 answered；`上周五有什么安排` 今天无记录 → insufficient；`12月24日吃什么` 未过去匹配 → no_evidence（不编造）。

## 追加：2026-12-26 凌晨 · 按一天中的时段追问（上午/下午/晚上）

- `archive_bridge.py` 新增 `_PERIOD_PREFIX` / `_PERIOD_WINDOWS`：`今天上午有什么安排`、`今天下午做了什么`、`昨天下午说了什么`、`12月24日晚上有什么安排`、`明天上午有什么安排` 等，在**同一天**的日期问法上再按记录本地时间收窄（上午 5–12、中午 11–14、下午 12–18、晚上 18–24、凌晨 0–6、早上 5–10、傍晚 17–20、夜里 20–24）；标签变成「今天上午的安排：…」；`is_day_question` 同步，语音/文字入口自动命中。上述问法仍走本地、二次回读、owner 隔离。
- 非日问法的带时段句不拦截：`今天上午天气怎么样`、`今天上午吃什么`（建议类）仍走原路径。整天问法（`今天有什么安排`）不受影响，仍显示当天全部。
- 测试：`test_archive_bridge.py` 新增 `test_time_of_day_question_narrows_to_that_window`（只出现该时段记录、整天三条都出现、天气/吃什么不拦截），`test_voice_local_router.py` 增 2 例；`test_archive_bridge`+`test_archive_index`+`test_research`+`test_voice_local_router`+`test_s5_revocation` 58 项通过（1 跳过：可选 BGE）。
- **真实归档验证**：`12月24日有什么安排` →「晚上吃火锅」（16:19）；`12月24日下午有什么安排` 同样命中该条（16:19 属下午窗口）；`12月25日上午有什么安排` → insufficient（25 日两条记录在 18:52）；`12月25日说了什么` → answered 2 条。

## 追加：2026-12-26 凌晨 · 按周追问（这周/本周/下周/上周）

- `archive_bridge.py` 新增 `_week_range` / `_week_result`：`这周有什么安排`、`本周有什么计划`、`下周有哪些待办`、`上周做了什么`、`这周说了什么` 等，按自然周（周一 00:00 至下周一 00:00）筛选当周记录；安排含 voice 计划（确认/待定/取消/待办）与 Planner 任务、待办只列任务、说/做列当周语音并按时间引用（含日期）；`is_day_question` 同步，语音/文字自动命中。
- 周问法可加载当周 7 天（含越过默认 7 天窗口的上周），仍限 180 天内；`ArchiveBridge._extra_dates` 返回整周日期，`ArchiveIndex.ask` 同样生效。非本地周问法（`这周天气怎么样`、`下周吃什么`、`这周日记简介`）不拦截。
- 测试：`test_archive_bridge.py` 新增 `test_week_questions_span_the_week`（本周含周一/周五与周三任务、排除上周与下周；下周任务；上周说；空周不借别周），并更新旧断言（`这周/下周有什么安排` 现在为本地）；`test_voice_local_router.py` 增 3 例。`test_archive_bridge`+`test_archive_index`+`test_research`+`test_voice_local_router` 55 项通过（1 跳过：可选 BGE）。
- **真实归档验证**：`这周有什么安排` → answered（「这周的安排：12月24日 16:19 晚上吃火锅」）；`这周说了什么` → 3 条（12/24–12/25）；`上周做了什么`、`下周有哪些待办` → insufficient（无记录，不借别周）。**注意**：`这周/下周有什么安排` 从本轮起会走本地，不再交给模型。