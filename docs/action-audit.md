# S13 · 受限工具的提案/确认审计（本地实验）

2026-12-25 深夜。对应 23 号清单 S13「受限工具与本人确认回执的完整审计流程」。`phone/action_audit.py` + `skills80.Desk` 的可选审计钩子：只记元数据，不记草稿正文或用户原话，不改写、不发送、不删除任何资料。

## 做了什么

- `AuditLog(path)`：JSONL 追加；`record(action, outcome, ticket=None, reason="", extra=None)`：
  - `action` ∈ `calculate / storage / draft / confirm / phone / remember / recall / remind`，`outcome` ∈ `proposed / saved / expired / uncertain / rejected / result`；
  - `ticket` 只存 SHA-256 前 16 位，不存原始票据；`extra` 里 `text/body/ticket/prompt/question/content` 字段被忽略；
  - 写失败抛 `AuditError`（调用方据此失败关闭），不静默吞掉。
- `skills80.Desk(root, memory, audit=None)`：
  - `execute(draft)` 成功生成待确认草稿时记 `draft/proposed`（含 `body_chars`，不含正文）；无私有目录或待确认过多记 `draft/rejected`；`calculate/storage` 记 `result`；
  - `confirm(ticket)` 记 `confirm/saved`、`confirm/uncertain`（写失败）或 `confirm/expired`；**重复确认同一有效票据目前会再次写同一文件并记 saved**（现有行为未改，仍返回 SAVED）。
  - 未传 `audit` 时完全无副作用（默认 0.35/0.36 行为不变）。
- `bridge.py` 新增 `--action-audit <私有路径>`：启动时把 `AuditLog` 赋给 `lab.desk.audit`。未传则不写审计、行为不变。正式后台当前未传该参数（未启用）。
- **测试** `test_action_audit.py` 6 项：追加与读取、原始票据/正文不入日志、非法 action/outcome 拒绝、写失败抛 `AuditError`、Desk 的 draft→confirm→重复 confirm→expired 审计序列不含正文/票据、calculate/storage/no-folder 拒绝与未配置 audit 时无副作用。
- 回归：`test_skills80` 15 项、`test_action_audit` 6 项、`test_bridge` 17 项共 38 项通过。

## 未做

- 没有接手机端确认界面与回执的审计展示；没有把审计接到维护页/远程汇聚；没有签名链或防篡改；没有对 `phone`/`remember`/`recall`/`remind` 的审计（只在 Desk 的 `calculate/storage/draft/confirm` 上挂钩）。
- 审计路径由调用方给；本机后台已在 `电脑联调\demo23\background.py` 传 `--action-audit E:\Secretary80-Private\Audit\tools.jsonl`（2026-12-26 00:42 起），`/state maintenance.audit.enabled=true`，尚无工具调用故日志文件未生成；未做轮转、大小上限或保留期。

## 追加：2026-12-26 凌晨 · 0.43 手机回执 + 维护页审计结果（S13）

- 手机 `Tasks.java`：工具确认成功后显示「已存到电脑，未发送。回执 <前16位 hex>」，其中 `<前16位 hex>` 是 `SHA-256(票据)` 的前 16 位，与电脑 `action_audit.AuditLog.ticket_hash` **同一算法**，可在 `tools.jsonl` 里对照（日志仍不含正文/原始票据）。区分 `EXPIRED`（确认已过期，未保存）、`UNCERTAIN`（结果不确定，请到电脑核对草稿+回执）与其他失败。
- `phone/TaskReceiptTest.java`：独立用 Python hashlib 预算的 `sha256("a"*48)[:16]=97daac0ee9998dfc` 校验 Java 端回执算法一致；在 JVM 直接运行通过（不打包进 APK）。
- 维护页（`monitor.html`）：`/state maintenance.audit.outcomes` 的计数直接显示在页脚，如「审计 N 条（已保存 x · 待确认 y · 已过期 z…）」；只显示已有结果的非零项。
- 版本 **0.43**（versionCode 43），原签名，APK SHA-256 `CBE432DD555FA3DB927E327598373019F65B35511AE23834E64A950387E9F4FA`；模拟器确认菜单「当前版本 0.43」、Today 页可打开、无崩溃；**真机/联网未实际触发草稿确认流**。
- 未做：审计签名链/防篡改；不记录 phone/remember/recall/remind；手机仅显示摘要回执（不展示审计列表）。

## 追加：2026-12-26 凌晨 · 维护页显示最近工具回执（0.43 回执 hash 可对照）

- 为便于在电脑上核对手机 0.43 显示的 `回执 <hash>`，`maintenance.recent_audit(path, limit=10)` 返回 `tools.jsonl` 里**最近若干条**经白名单过滤的元数据：`ts/action/outcome/ticket/reason/chars/body_chars`（未知字段一律丢弃，绝不返回正文/原始票据/问题文本）；`/state maintenance.audit_recent` 提供最近 10 条；维护页页脚在审计计数下方列出「最近工具回执：HH:MM:SS action/outcome 回执 <16-hex>」，直接与手机显示对照。
- 测试 `test_audit_recent.py` 4 项：白名单字段、不含草稿正文/原始票据、未知字段丢弃、limit 取最新且按时间顺序、缺失/禁用返回空、summary 含 audit_recent。`test_maintenance`+`test_audit_recent`+`test_action_audit` 13 项通过。
- 真实后台：05:22:17 重启为 PID **36136**，`/state maintenance.audit={enabled:true,exists:false,lines:0}`、`audit_recent=[]`（尚无工具调用）；维护页含「最近工具回执」文本。仍未做审计签名链/防篡改、轮转或保留期。

## 追加：2026-12-26 凌晨 · 手机代执行意图也记审计（`delegated_to_phone`）

- 之前审计只覆盖 Desk 内的 calculate/storage/draft/confirm；`remember`/`recall`/`remind`/`phone`/`agenda` 由手机执行，没有电脑侧记录。现在 `bridge.run_task()` 在把这几类交给手机后，用现有 `desk.audit` 追加 `{action, outcome:"result", reason:"delegated_to_phone"}`（只元数据，不含文本/查询/标题/票据）；`calculate/storage/draft` 仍由 Desk 记，不重复。未配置 `--action-audit` 时行为不变；审计写失败只记事件，不阻断已交给手机的任务。
- `action_audit.ACTIONS` 增加 `agenda`。测试 `test_action_audit.py` 新增 `DelegatedTaskAuditTest` 2 项（5 类委托各一条、无正文泄漏；未配置审计时不变），`test_action_audit` 8 项、`test_action_audit`+`test_audit_recent`+`test_maintenance`+`test_skills80` 30 项通过。
- 真实后台：05:42:45 重启为 PID **40668**；`/state maintenance.audit={enabled:true,exists:false}`、`audit_recent=[]`（尚未发生委托）。手机回执仅对 draft/confirm 显示；委托类只进维护页最近回执列表。

## 追加：2026-12-26 凌晨 · 审计 JSONL 防篡改哈希链（S13）

- `AuditLog.record` 现在在每条记录里加 `prev`（上一条的 `hash`，首条为空）与 `hash = SHA-256(去掉 hash 字段后按 key 排序的紧凑 JSON)`；写入在锁内完成，读取上一条哈希来自文件末尾（重开进程也能接上）。仍不含正文/原始票据；`extra` 里出现 `prev`/`hash` 会被丢弃。
- `verify_chain(path)` 逐行校验 prev 链接与 hash，返回 `{ok, lines, chained, legacy, broken, reason}`（只计数）；能检出**改字段 / 删行 / 断链 / 非法 JSON**。旧的无链记录（没有 `hash` 字段）计入 `legacy` 不判失败；新记录在其后从空 prev 重新起链（旧文件首次接入时兼容）。
- `maintenance.audit_chain` 暴露校验结果，维护页页脚显示「审计链完整 / 为空 / 异常：原因 第N条」。
- 测试 `test_action_audit.py` 新增 `AuditChainTest` 5 项（链接验证、改字段/删行检出、旧记录兼容并续链、缺失/坏 JSON、4 线程并发 100 条仍验证通过）；`test_maintenance.py` 增断言；`test_action_audit` 13 项、`test_action_audit`+`test_audit_recent`+`test_maintenance` 20 项通过。
- 真实后台：06:21:40 重启为 PID **18488**；`/state maintenance.audit_chain={enabled:true,ok:true,lines:0,chained:0,legacy:0}`（尚无工具调用）。**不是**外部签名/时间戳锚定：能防本机普通改行，不能防拥有整文件写权限者重算整条链；未接远程锚定或轮转。