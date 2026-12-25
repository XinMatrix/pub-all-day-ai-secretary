# 软件基础补强：S3 持久增量索引、S6 记忆更正/遗忘、S7 人物与物品关系

2026-12-25 晚，承接 [archive-rag.md](archive-rag.md) 的真实档案适配层。三个模块都**只用代码生成的虚构数据测试**，不联网、不调用模型、不写真实档案，也未接入线上 0.35 默认行为；它们是后续把手机入口、真实资料与提醒任务接起来的基础件。

## S3 · 持久增量索引 `phone/archive_index.py`

`ArchiveBridge` 每次提问都从 `DayBook`/`MemoryStore`/`Planner` 现读一遍并重建内存目录。`ArchiveIndex` 把同一批 `ArchiveRecord` 映射成 `hybrid_memory.Record`，写入每个所有者一个 SQLite 文件（`hybrid_incremental.IncrementalIndex`），让重复查询走增量索引而不是每次重建。

- **API**：`ArchiveIndex(lab, owner, path, *, days=7, encoder=None)`；`archive_index(lab, owner, private_dir, ...)` 给出 `archive-<owner前16位>.sqlite3` 的默认路径；`sync(now)` 返回增量计数（`changed/unchanged/revoked/...`）；`rebuild(now)` 从授权来源原子重建；`search(question, now=..., mode=..., limit=..., start/end/due/status)`；`close()` / `with`。
- **权限与回读**：`Scope` 绑定 owner；`IncrementalIndex` 的 reader 再调 `ArchiveBridge._read` 做二次回读与指纹核验；`sync` 传入当前授权键集合，删除、撤权或不再归属的记录会被撤下（`revoked`）并清掉 FTS/向量；换 owner 打开文件抛 `PermissionError`；损坏文件打开即 `CorruptIndexError`，不会返回旧结果。
- **测试** `phone/test_archive_index.py` 6 项：同步→重复同步零变更→新增一条只变更一条；关闭重开 generation 保留；删记忆后索引撤销、旧副本不复活；重建与增量结果一致；损坏文件失败关闭；他人 owner 记录不进入索引；`Scope` 越权拒绝；带本地 BGE 的混合检索（模型用例）。
- **未做**：未接入 `Research` 默认路径（仍是显式 `--archive-rag` 的按次内存目录）；索引文件在调用方指定的私有目录，未接手机/同步协议，未做多进程写和加密存储；schema/编码器版本变更需 `rebuild`。

## S6 · 记忆更正、遗忘与保留期 `phone/memory_governance.py`

0.29–0.30 的记忆只有「新增/更新/删除」的底层存储，缺少明确的用户治理流程。本模块把已有能力收拢成可审计、显式确认的四个动作：

- `correct(store, item_id, new_text, owner=..., now=...)`：同 id 生成 `revision+1` 的新版本，保留原 `source`，`confirmed` 更新为确认时刻；先校验 owner 与文本非空，删除后的记录不能复活（要新建）；调用 `MemoryStore.save` 并确认返回 `UPDATED/SAVED`。
- `forget(store, item_id, owner=...)`：校验归属后写墓碑；幂等；旧版本/旧副本再保存会得到 `DELETED`，不会复活。
- `forget_owner(store, owner)`：撤销一台设备/所有者时批量遗忘其记忆（只动该 owner）。
- `retention(store, keep_days, sources=..., owner=..., now=...)`：按来源与确认时间清理过期记忆，返回被遗忘的 id 列表；`sources=None` 全部来源；`owner` 给定时只处理该 owner。
- `audit(store, path, action, item_id, owner=...)`：JSONL 追加，只记时间、动作、id 哈希与 owner，不写正文；路径由调用方提供。
- **测试** `phone/test_memory_governance.py` 7 项：更正生成新修订并保留 id/source；拒绝空文本、不存在、跨 owner、已删除复活；遗忘为墓碑且阻止旧副本；`forget_owner` 只动该 owner；保留期按来源/时间/owner 过滤且不误删；审计不含正文与原始 id。
- **未做**：未接手机 UI 的「更正/忘掉这条」按钮，未接语音意图（模型提取的候选仍需本人确认才调用本模块），未做自动过期任务调度；保留期策略与审计目录由上层决定。

## S7 · 人物别名与物品位置 `phone/knowledge_relations.py`

`10-后续设想` 里的人物/物品关系需要明确结构，并区分「本人确认」与推测。本模块是一个确定性关系集（不抽取、不调模型、不联网）：

- `Relations`：`add_person(name, aliases, note, confirmed_at, source)`、`resolve(text)`（全名优先于被包含的短名）、`disambiguate(text)`（重名返回多候选而非猜一个）；别名冲突拒绝。
- 物品：`add_item(name, location, aliases, tags, confirmed_at, source)`、`move_item(name, location, ...)`（旧位置进入 `history`，`where()` 返回最新位置与旧位置列表）、`find_items(text)`、`warm_items(text)`（只按显式 tags 匹配「耳朵冷、能保暖」这类需求，不从物品名猜测）、`answer_where(name)`（最新确认优先，并说明旧位置）、`forget_item(name)`；`save(path)` / `load(path)` JSON 往返。
- **测试** `phone/test_knowledge_relations.py` 9 项：别名解析与全名优先；重名返回两候选不猜；别名冲突拒绝；位置更新覆盖旧值并保留历史；多次移动保留全部旧位置；别名/标签检索与遗忘；缺失/空位置不编造；保存重开往返；缺失文件空集。
- **未做**：未接真实联系人/微信导入，未接手机「联系人」数据，未接语音/文字入口自动写入（写入须由上层确认）；未做模糊匹配、同音字、跨来源时间合并；`save` 为明文 JSON，产品化前应放加密目录或改 `pc_archive.protect`。

## 验证

- 新增：`test_archive_index.py` 6 项、`test_memory_governance.py` 7 项、`test_knowledge_relations.py` 9 项，均通过（带本地 BGE 时模型用例通过）。
- 原有：voice 45、memory 41、`test_research`/`test_bridge`/`test_archive_bridge` 全过；全量 `DSH-test.py all` 通过（见 [README](../README.md) 与接续文档）。
- 未改手机包、未改固件、未重启正式后台、未改线上 0.35 默认行为。

## 追加：2026-12-26 凌晨 · 人物/物品关系接入加密存储与本地问答（S7 接线）

- `phone/relations_source.py`：`RelationsStore(root, owner)` 每个配对 owner 一个 DPAPI 加密文件 `<root>/<owner[:24]>/relations.json.enc`（写后回读校验；另一 owner 看不到）；`add_item/move_item/forget_item/add_person` 立即持久化并保留位置历史；CLI 可显式录入（`add-item`/`add-person`/`move`/`forget`/`list`/`ask`），不自动从语音提取事实、不调用模型。
- 本地问答：`Research.answer` 在 `--relations-dir` 启用时，先识别两类窄问法（`relations_source.looks_like_question`）：物品位置（「备用钥匙在哪/放在哪里/我的…放哪了」）与按显式标签的保暖物品（「耳朵冷有什么能保暖的」）；命中返回文本 + `[relation/<name>]` 出处，不调云端；多个候选时列出候选不猜；没有记录则回退原路径（不编造）。`bridge.py` 加 `--relations-dir`，在 hybrid 重建 `Research` 后同样保留。
- **测试** `test_relations_source.py` 9 项：加密往返与 owner 隔离、移动持久化与历史、位置问法引用、未知/无位置不编造、按标签找保暖物品、多候选列出不猜、问法识别与物品名提取、seed 历史、以及 `Research` 接线（本地回答不调 `lookup`、未启用时保持旧行为、未命中回退）。`test_research`+`test_archive_bridge`+`test_s5_revocation`+`test_document_source`+`test_relations_source` 57 项通过。
- **未做**：没有把关系数据接到手机 UI/语音写入（只读本地问答 + CLI 显式录入）；没有接真实联系人或微信导入；没有关系数据的维护页计数；正式后台已加 `--relations-dir E:\Secretary80-Private\Relations`（当前目录为空，尚无关系数据）。

## 追加：2026-12-26 凌晨 · 电脑侧记忆管理 CLI（S6）

`phone/memory_cli.py` 是电脑端操作者的记忆管理入口（手机 0.38 的「电脑记忆」页覆盖 list/correct/forget，本 CLI 另加 retention 与预览）：

```
python phone/memory_cli.py --memory-dir <私有 Memory> --owner <owner> [--audit <jsonl>] list [--limit N] [--show-text]
... retention --days 30 [--source voice ...] [--apply]
... forget <id> [--apply]
... correct <id> <新文本>
```

- `retention` / `forget` **默认 dry-run**（只打印将影响条数与预览，必须加 `--apply` 才执行）；`correct` 直接生成新修订。
- owner 必填，绝不触碰其他 owner；`--audit` 给定时每次 apply 追加一条（只含 id 哈希/action/owner，不含正文）。
- 输出默认截断正文；`list --show-text` 为操作者显式要求时显示全文。
- 测试 `test_memory_cli.py` 6 项：只列当前 owner、retention 预览不删/apply 只删选定 owner+来源、forget 他人 id 拒绝且预览不删、correct 新修订、缺目录。全部通过。真实私有库当前 0 条记忆（`list` 显示 0 条，retention 预览 0 条）。
- 未做：没有把 retention 接到维护页按钮或定时策略；CLI 需手动给 owner；没有撤销保留期。