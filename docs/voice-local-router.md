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
