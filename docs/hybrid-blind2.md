# 混合记忆 blind-2：未见虚构盲测与可重建增量索引

本轮只使用 `phone/hybrid_blind2.py` 里写死的虚构语料和问题，不读取真实个人资料、网络、付费 API、串口或麦克风；模型只从本机目录加载，不入库。原有 `hybrid_memory.py`、`hybrid_sources.py` 和既有测试均未改动。新增文件：

- `phone/hybrid_incremental.py`：单所有者、SQLite 文件型的可重建增量索引。
- `phone/test_incremental_memory.py`：增量索引测试（无模型时模型用例自动跳过）。
- `phone/hybrid_blind2.py`：冻结的虚构盲测语料、86 条问题与三模式/增量对照入口。
- 本文件。

## 1. 盲测怎么设计

**先冻结，再首次运行。** `hybrid_blind2.py` 的语料、问题和评分口径在第一次跑出成绩之前写定；首次完整运行后没有改题、改记录、改阈值、改默认 `limit`/`minimum`，也没有换模型。运行前只修过脚本自身的校验断言（权限检查计数写错、重复键校验漏算修订、空查询校验过严），这些不改变任何记录、问题或检索行为。下面的数字就是首次完整运行的结果。

语料不是 `hybrid_demo.fixtures` 的改写，也没有复用 `hybrid_benchmark.py` 的 `BLIND`/`FINAL`：三台虚构设备、59 个唯一键、地点/项目/人物全部另起。

- 时钟固定在 2032-10-20 20:00（本地无时区），只用于构造时间、状态与元数据筛选问题。
- 三台设备即三个 `Scope` 与所有者，互不可见：

| 设备 | 所有者 | 可查类别 | 初始记录 | 后续记录 | 撤权 |
| --- | --- | --- | ---: | ---: | ---: |
| homepad（家庭） | `blind2-homepad-07` | diary / memory / task | 19 | 3 | 1 |
| workbook（工作室） | `blind2-workbook-19` | diary / memory / task | 19 | 3 | 1 |
| pocket（随身语音） | `blind2-pocket-44` | voice / task | 16 | 2 | 1 |

- 初始 54 条记录（`initial_records()`）；后续 8 条记录（`update_records()`）中 5 条是新键：2 条跨天改口（薄荷浇水、砂锅粥）、2 条更正并取消（露营、阅读节）、1 条仅改期（临川出差）；另 3 条是 tombstone（`state="deleted"`，修订号 2、正文为空）。
- 唯一键 59 个，最终授权 56 个（= 53 条可见 + 3 条 tombstone）；3 个键在 `REVOKED` 里从 `authorized` 集合移除：`t-insurance`、`l-bonus`、`p-parking`。它们仍留在调用方原始来源映射中，但索引必须撤权、清掉 FTS/向量、且永不再回读。
- 5 组 `series` 关系：`plant/mint`、`outing/songzhen`、`trip/linchuan`、`event/readfest`、`meal/atang`。`history=True` 只用于两道明确核查旧版本的题。
- 同名人物：**周宁**在 workbook 里同时是烘焙课老师和羽毛球教练，分属两条记录、两个事件系列；拒绝题库里另有一道“周宁的电话号码”。

**86 道题 = 47 道有答案 + 39 道应拒答**（`CASES`，题面、期望键、选项都在第一次运行前写定）。

| 设备 | 有答案 | 应拒答 | 合计 |
| --- | ---: | ---: | ---: |
| homepad | 15 | 16 | 31 |
| workbook | 17 | 11 | 28 |
| pocket | 15 | 12 | 27 |
| 合计 | 47 | 39 | 86 |

意图分布（一题可多标签，标签只用于统计覆盖，不参与打分）：

- 有答案 47 题：改口/更正 7（5 道取最新版本 + 2 道 `history=True` 核查旧版；其中 2 道以取消收尾）、跨天 5、同名人物 2、已取消状态 6（含 3 道元数据查询）、任务/待办 9、元数据按状态/到期/时间窗查询 8、明确字段题（日期 5、价格 3、姓名 2、型号 2、时长 1；部分与前面重叠）、近义改写/语义题 5、其余单跳事实与编码题。
- 应拒答 39 题（按主因不重不漏）：撤权记录 3、已删除记录 3、字段缺口 16（问价格/电话/营业时间/品牌/颜色/车牌等原文没有的字段；其中 1 题同时是同名人物、2 题同时涉及已取消记录）、完全不在语料中的事实 3、跨设备隔离 12（其中 3 题叠加 `kinds` 窄化、1 题叠加同名人物、1 题叠加改口，另含 2 道空查询到期时间窗）、无匹配的 `done` 状态 2。合计 3 + 3 + 16 + 3 + 12 + 2 = 39。

**应拒答的定义**：`search` 返回空列表才算正确拒答；返回任意候选即误召回。有答案题按预设键判定 top1/top3；“误答合计” = 有答案题未进 top3 的数量 + 应拒答题返回非空的数量。

## 2. 首次完整运行结果

环境：Windows，Python 3.11.5，SQLite 3.45.3（FTS5），NumPy 1.26.4，onnxruntime 1.20.1，tokenizers 0.21.0；本地 BGE 中文小模型固定 ONNX 版（`retrieval32/model`，加载约 0.49 秒，CPU 两线程）。内存 `Index` 与增量索引使用同一编码器、同一题组、同一默认参数（`mode` 显式指定，`minimum=0.525`，`limit=3`，其余沿用）。耗时只含一次 `search` 调用（含查询编码、筛选、回读模拟来源），不含模型加载、建库、网络或语音。

建库：内存 Index 三台设备合计 0.32 秒；增量索引首次 `sync` 54 条 + 第二次 `sync` 8 条（同时撤权 3 个键）合计 0.42 秒，计数为 `seed changed=54`、`update changed=8`（其中 `tombstoned=3`）、`revoked=3`。第二次 `sync` 只含 8 条后续记录，未对任何未变更/未授权记录重算。

### 2.1 命中、拒答与耗时

| 索引/模式 | 有效题 | top1 | top3 | 未命中 | 应拒答题 | 正确拒答 | 误召回 | 误答合计 | 中位 ms | P95 ms | 最大回读 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 内存 lexical | 47 | 47/47 | 47/47 | 0/47 | 39 | 37/39 | 2/39 | 2 | 0.3 | 1.4 | 4 |
| 内存 semantic | 47 | 47/47 | 47/47 | 0/47 | 39 | 38/39 | 1/39 | 1 | 3.8 | 5.5 | 4 |
| 内存 hybrid | 47 | 47/47 | 47/47 | 0/47 | 39 | 37/39 | 2/39 | 2 | 4.3 | 5.8 | 4 |
| 增量 lexical | 47 | 47/47 | 47/47 | 0/47 | 39 | 37/39 | 2/39 | 2 | 0.5 | 0.7 | 4 |
| 增量 semantic | 47 | 47/47 | 47/47 | 0/47 | 39 | 38/39 | 1/39 | 1 | 4.0 | 5.5 | 4 |
| 增量 hybrid | 47 | 47/47 | 47/47 | 0/47 | 39 | 37/39 | 2/39 | 2 | 4.4 | 5.9 | 4 |

- **模式比较**：三种模式 top1/top3 完全相同（47/47）；区别只在拒答和候选取舍：semantic 把“临川出差住哪家酒店”挡在门外（38/39），lexical/hybrid 没挡住；lexical/hybrid 多召回了“松针谷露营取消了吗”对应的 `p-pottery`。47 道有答案题全部在 lexical 里已有命中；hybrid 的 47 个 top1 中 39 个同时带 `fts` 与 `vector` 通道、8 个为 `metadata`（8 道按状态/到期查的题）；semantic 模式下有 39 道有答案题出现 `vector` 命中。
- **增量索引 vs 内存 Index**：lexical / semantic / hybrid 三个模式均为 **86/86 题 top-k 有序键一致、86/86 题 channels 一致**（100%）。增量索引 lexical 中位 0.5 ms（文件型 SQLite 上多一次磁盘查询，仍为亚毫秒）；semantic/hybrid 中位与内存版相差约 0.1–0.2 ms，属于单次运行抖动。
- 表内为首次完整运行的数字；同一脚本在随后复跑中，命中和拒答计数、一致性均不变，耗时因机器负载约快 0.5–1 ms（例如内存 hybrid 中位 3.4 ms、增量 hybrid 3.4 ms），文档保留首次结果，不取更好看的一次。
- **按设备（hybrid）**：homepad 15/15 top1、16/16 正确拒答、误答 0、最大回读 4、中位 4.5 ms；workbook 17/17、10/11、误答 1、最大回读 3、中位 4.3 ms；pocket 15/15、11/12、误答 1、最大回读 2、中位 3.8 ms。两处误答分别对应第 3 节的字段缺口与跨设备样例。
- **权限前置**：跨所有者 `search` 12/12 抛 `PermissionError`，跨所有者 `sync` 6/6 抛 `PermissionError`；这些被拒操作期间 reader 调用数为 **0**。三种 `kinds` 窄化的隔离题全部返回空，没有越过 scope。

### 2.2 题组构成与分项成绩（内存 hybrid）

| 标签 | 有答案题 | lexical top1 | semantic top1 | hybrid top1 | hybrid top3 | 应拒答题 | lexical 拒答 | semantic 拒答 | hybrid 拒答 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| correction（改口/更正） | 7 | 7 | 7 | 7 | 7 | 1 | 1 | 1 | 1 |
| cross_day（跨天） | 5 | 5 | 5 | 5 | 5 | 0 | — | — | — |
| same_name（同名周宁） | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| cancelled（已取消） | 6 | 6 | 6 | 6 | 6 | 2 | 2 | 2 | 2 |
| history（旧版核查） | 2 | 2 | 2 | 2 | 2 | 0 | — | — | — |
| tentative（未定） | 1 | 1 | 1 | 1 | 1 | 0 | — | — | — |
| task（待办） | 9 | 9 | 9 | 9 | 9 | 2 | 2 | 2 | 2 |
| semantic（近义改写） | 5 | 5 | 5 | 5 | 5 | 0 | — | — | — |
| detail_date（日期） | 5 | 5 | 5 | 5 | 5 | 0 | — | — | — |
| detail_price（价格） | 3 | 3 | 3 | 3 | 3 | 0 | — | — | — |
| detail_name（姓名） | 2 | 2 | 2 | 2 | 2 | 0 | — | — | — |
| model_code（型号/编码） | 2 | 2 | 2 | 2 | 2 | 0 | — | — | — |
| metadata（元数据筛选） | 8 | 8 | 8 | 8 | 8 | 4 | 4 | 4 | 4 |
| revoked（已撤权） | 0 | — | — | — | — | 3 | 3 | 3 | 3 |
| deleted（已删除） | 0 | — | — | — | — | 3 | 3 | 3 | 3 |
| detail_gap（字段缺口） | 0 | — | — | — | — | 16 | 16 | 16 | 16 |
| isolation（跨设备隔离） | 0 | — | — | — | — | 12 | 11 | 12 | 11 |
| kind_scope（`kinds` 窄化） | 0 | — | — | — | — | 3 | 3 | 3 | 3 |
| absent（语料没有的事实） | 0 | — | — | — | — | 3 | 2 | 2 | 2 |
| done（已完成状态） | 1 | 1 | 1 | 1 | 1 | 2 | 2 | 2 | 2 |
| overdue（已过期待办） | 2 | 2 | 2 | 2 | 2 | 0 | — | — | — |

（`cancelled` 的 2 道应拒答题都是字段缺口；`same_name` 的 2 道应拒答是“周宁电话”（字段缺口）和“周宁在 homepad 的课”（跨设备）。标签可重叠，各行不能相加。）

### 2.3 增量索引一致性汇总

| 模式 | top-k 有序 keys 一致 | channels 一致 | 说明 |
| --- | ---: | ---: | --- |
| lexical | 86/86 | 86/86 | 同一题组、同一来源、同一默认参数 |
| semantic | 86/86 | 86/86 | 同一本地编码器、同一向量精度（`<f4`） |
| hybrid | 86/86 | 86/86 | 含 FTS、向量、元数据三条通道合并顺序 |

一致性是本题组上的逐题断言（`search` 返回的键序列与 `Evidence.channels` 逐项相等），脚本里同时打印差异题数（0）。`hybrid_blind2.py --verbose` 可看全部失败/偏题。

## 3. 失败样例（首次运行原样）

有答案题 top1 不在答案上的为 0；失败集中在拒答侧：

1. **workbook · “临川出差住的是哪家酒店”**（应拒答）→ 三种模式都返回 `l-trip-new`（lexical 仅 `fts`，semantic 仅 `vector`，hybrid `fts+vector`）。记录只写“临川出差改到十月二十六日，坐下午两点十分的高铁，从北站出发”，没有酒店；`supports_detail` 目前没有“住宿/酒店”的字段规则，主题词又高度重叠，于是被当成可回答。这是字段核对规则的已知缺口，不是阈值问题。
2. **pocket · “松针谷露营取消了吗”**（应拒答，事实属于 homepad）→ lexical 与 hybrid 返回 `p-pottery`（“周四晚上的陶艺体验课取消了……”）。这句话没有“有没有/是否”字样，因此走的是普通词面路径：查询词 8 个里只覆盖了“取消”“消了”2 个（25%），按 `len(covered)>=2 and fraction>=0.20` 的规则仍进了候选，且没有其他候选压过它；语义模式返回空（38/39 → 语义侧这里更好）。说明词面覆盖规则与跨设备无答案之间的交叉误召回。
3. **workbook · “原来坐哪趟班车去临川出差”**（`history=True`）→ 三种模式 top1 都是 `l-trip-old`，但 lexical/hybrid 还返回 `l-trip-new`，semantic 只返回 `l-trip-old`。top1、top3 判定不受影响，属于候选取舍差异，不是命中错误。

另外两类“看起来该答但没答”的情况需要明确：

- **已撤权/已删除的 6 道应拒答题全部正确拒答**，但这部分较容易被“删掉 FTS 行”本身满足；脚本另外断言了 3 个撤权键的 `revoked=1`、`vec IS NULL`、无 `terms` 行，3 条删除的 `state='deleted'` 且未被记作撤权，权限拒绝期间 reader 调用为 0。仅凭这 6 道题不能证明真实撤权链路已闭合。
- **被拒答但检索返回空**的有答案题 0 道；47 道有答案题中 5 道返回了不止 1 条证据（本题组上限 `limit=3`）。最大回读 4 次出现在空查询 + `due`/`status`/`limit=5` 的元数据题，4 条候选都通过核对；另有 1 道字段题回读 3 条只留下 1 条，其余被 `supports_detail` 淘汰。

## 4. 怎么复现

在仓库根目录下，PowerShell（把 `<python>` 换成本机 Python 3.11、把 `<模型目录>` 换成本地 BGE 目录、把 `<依赖目录>` 换成含 numpy/onnxruntime/tokenizers 的目录）：

```powershell
$env:PYTHONPATH='phone;<依赖目录>'
$env:SECRETARY_HYBRID_TEST_MODEL='<模型目录>'

# 冻结语料结构自检（不检索、不加载模型）
& '<python>' -B -X utf8 phone/hybrid_blind2.py --validate

# 完整盲测：词项 + 语义 + 混合，并对照增量索引
& '<python>' -B -X utf8 phone/hybrid_blind2.py --verbose

# 没有模型目录时：只跑词项，并显式打印“未评估语义/混合”
Remove-Item Env:SECRETARY_HYBRID_TEST_MODEL -ErrorAction SilentlyContinue
& '<python>' -B -X utf8 phone/hybrid_blind2.py --verbose
# 或用 --model 显式指定目录；--no-model 可忽略环境变量
```

增量索引测试（有/无 `SECRETARY_HYBRID_TEST_MODEL` 都能跑；有则多跑 2 个真实模型用例，无则跳过）：

```powershell
$env:PYTHONPATH='phone;<依赖目录>'
$env:SECRETARY_HYBRID_TEST_MODEL='<模型目录>'   # 可省略
& '<python>' -B -X utf8 -m unittest discover -s phone -p 'test_incremental_memory.py' -v
```

脚本只读取 `--model` 或 `SECRETARY_HYBRID_TEST_MODEL` 指向的目录；模型的两份文件仍由 `LocalEncoder` 做 SHA-256 校验，不下载、不复制进仓库。所有 SQLite 文件都建在 `tempfile.TemporaryDirectory()` 里（系统临时目录），关闭连接后清理，不写仓库内或用户资料目录。

## 5. 增量索引（`phone/hybrid_incremental.py`）要点

在不动 `hybrid_memory.Index` 的前提下，新增单所有者的 SQLite 文件型索引。每台设备一个文件，`owner` 在打开时校验；不匹配抛 `PermissionError`，损坏/非本格式文件抛 `CorruptIndexError`（打开时做 `PRAGMA quick_check`、表结构校验、`owner/schema` 校验和 FTS5 内建 `integrity-check`），不会静默返回结果。

- 表：`catalog(id, ref UNIQUE, kind, stamp, due, state, rev, series, digest, vec, revoked)` + 索引 `by_date / by_series / by_due / by_revoked` + FTS5 `terms(tokens)`（与 `Index` 相同的 CJK 双字词/字母数字词与 `expand` 类目词）。`catalog` 不存原文和标签，只存摘要、元数据与向量；`reader(scope, key)` 在回读时再次核对 owner、kind、key、`fingerprint`。
- `sync(scope, records, *, authorized=None)`：把输入物化为列表；先做撤权遍（`authorized` 中不在集合内的 scope 内现存记录置 `revoked=1`、清 `terms` 和 `vec`，保留 `rev/state/series/digest`），再做增量 upsert；撤权优先于输入（同批里未授权的键记 `denied`，不会刷新版本，也不会新建行）。未变或旧修订计 `unchanged/stale`；同版本不同内容、删除后的新版本等抛 `ValueError`；整批（含撤权与编码）在一个事务内，失败全部回滚、`generation` 不变。只对 changed 的 live 记录按 16 条一批重算 embedding。
- `revoke(keys)`：按不透明键撤权，立即清 FTS/向量并把 `revoked=1`；幂等，重复撤权不涨 `generation`。已撤权的行不会被“不带 `authorized` 的旧版本/新版本”隐式复活，只有显式 `authorized` 包含该键且修订号严格更大时才接受新版本。撤权或删除当前更正记录不会让同系列的旧计划重新变成 current（系列“最新”判定包含已撤权/已删除行；`history=True` 只展示未删除、未撤权的旧修订）。
- `rebuild(cls_or_function, path, owner, reader, encoder, scope, records, authorized=None)`：在目标目录新建临时文件，按授权集合灌入并在发布前做 `quick_check`、FTS `integrity-check` 和一次公开构造器重开校验，然后 `os.replace` 原子替换；任何失败清掉临时文件、保留旧文件。未授权键不会进入新文件（不是记成 revoked），已授权的 `deleted` 记录保留 tombstone。目标文件若仍被其他连接占用，Windows 上会抛 `PermissionError` 且旧文件仍可用；损坏/非索引文件可被重建覆盖，健在但 owner 不同的文件不会被覆盖。
- `generation`：提交到磁盘的单调变更计数，重开恢复，同文件第二连接可见；`close()` 幂等，关闭后再操作抛 `RuntimeError`。
- `search(...)`：复制并适配当前 `Index.search` 的筛选、FTS、向量与融合逻辑（`sync` 也沿用 `fingerprint`/`expand`/`topic_hint`/`words` 等公共函数），不 monkeypatch 现有类；额外在 `allowed` 过滤里排除 `revoked=1`。`first_time` 也跳过撤权/删除行。默认参数、`limit<=5`、`minimum` 语义、`supports_detail` 门控与 `Index` 一致。
- 存储与撤权：`PRAGMA journal_mode=WAL`、`synchronous=NORMAL`、`secure_delete=ON`。`secure_delete` 只是让 SQLite 尽量覆写已释放页，**不是取证级擦除**；WAL 旧快照、备份、文件系统副本、换走的磁盘不在本模块控制内。索引文件未加密（与内存版一致，落盘文件本身应视为敏感数据，依赖操作系统账户与磁盘保护）。

### 5.1 测试覆盖与结果

`phone/test_incremental_memory.py` 共 43 项测试（41 项增量索引行为 + 2 项盲测语料防改校验）：

- 无 `SECRETARY_HYBRID_TEST_MODEL`：**43 项运行，41 通过，2 跳过**（`LocalModel` 两项按 `skipUnless` 跳过），2.2 秒左右。
- 有模型：**43 项全部通过**，约 3.5 秒。
- 覆盖：schema 与“catalog 不存原文”；`CASES` 全部 41 道固定 demo 题在 lexical 下与 `Index` 的 top-k、channels、回读次数一致（无模型）；参数校验、注入字符串、双字词/全角/编号；按 owner/kind/日期/到期/状态/`history` 过滤；`supports_detail` 的 10 组字段缺口；源文本漂移与缺源 fail-closed；原始回读预算（`limit<=5`，实际 reader 调用次数与 `Index` 相等）；版本冲突整批回滚、删除 final、tombstone 跨重开；生成器输入、显式 tombstone；撤权清 FTS/向量、幂等、撤权优先、重授权需严格更新版本、撤权当前更正不恢复旧计划；多连接 `generation`；owner 不匹配/损坏/截断/外来 SQLite 文件；重建与增量状态逐题一致、重建失败保留旧文件、损坏文件恢复；假编码器验证只编码 changed live 记录且每批 16 条、语义与 hybrid 通道对齐；真实模型下三模式 parity、重开、撤权、重建（模型用例需设置 `SECRETARY_HYBRID_TEST_MODEL`）。

与现有实现的一个已知边界：`search` 是复制适配而不是共享同一函数，当前与 `Index` 逐题一致；若日后 `Index.search` 调整而未同步这里，两者可能漂移，需要重新跑一致性测试。另外，持久化文件不记录编码器身份；更换模型维度/版本时应 `rebuild`，不要直接复用旧文件。

## 6. 局限与未做项

- **这是同一位作者写的虚构语料和问题，不是用户真实资料。** 86 题、59 个键、3 台设备规模很小；很多问题与记录共享专名、地点、日期、金额，导致 lexical 47/47、hybrid 47/47 的天花板。这既不说明真实长期档案能达到同样命中率，也不能代表真实口语转写、错别字、长语音、多说话人、时间表达的泛化。没有独立的第三人出题，也没有对真实资料做任何读取。
- **没有调参后复测。** 首次即最终；参数为 `Index` 既有默认值。由于题组是冻结的，之后任何修复都应视为“看过题后的改动”，需另建未见题组重测，不能拿本成绩当未见泛化。
- 失败主要是**拒答侧的两类误召回**（字段缺口无规则、存在性问法的词面巧合）和一类**第二候选取舍差异**（semantic 更保守）。`supports_detail` 仍是有限规则；未做通用事实蕴含、数字归属或同音/别字处理。
- **撤权/删除清理解释有限**：FTS 行与向量立即从逻辑视图消失，回读前再核对；但 `secure_delete` 不能保证物理介质/备份/WAL 历史副本零残留，文件型索引也未加密、未按手机安全存储接密钥。
- **增量索引未接入产品**：没有接 `Session`、手机端、同步协议或真实来源适配；`hybrid_sources` 的适配器、真实鉴权/变更订阅/多设备同步均未接线。`rebuild` 只是从调用方给出的“授权来源快照”重建，没有访问任何真实档案库。
- 副本并发假设单写者；WAL 下的多连接读可见，但多设备并发写、崩溃恢复、迁移 schema、长期磁盘增长未做压测。`rebuild` 时如目标仍被打开，Windows 上会安全失败，需要上层先关旧句柄。持锁/崩溃窗口的自动修复未实现。
- 编码器只对 `changed` 记录重算，未做 embedding 模型版本管理；更换模型要重建。向量检索仍是精确扫描范围内全部向量，只限制了原文回读条数。
- 计时是单次机器上的短查询样本（86 次/模式），未做重复预热统计与置信区间；内存/增量两版的亚毫秒差异只能作为数量级参考。
- 未做：真实数据回放、网络检索、生成式回答、voice 模型端到端、长期数据库迁移、加密恢复、多进程写、限流/DoS、审计日志、敏感数据脱敏。

## 7. 回归核对

- `DSH-test.py voice`：45 项通过；`DSH-test.py memory`：41 项通过（现有 `test_hybrid_memory`、`test_research`、`test_memory`；后者需要 `TEMP/TMP` 不在任何仓库祖先目录下，本机 `%TEMP%` 下有无关 `.git`，`DSH-test.py` 已使用独立临时目录）。
- 旧文件未改：仅新增 `phone/hybrid_incremental.py`、`phone/test_incremental_memory.py`、`phone/hybrid_blind2.py`、`docs/hybrid-blind2.md`。没有 `git add/commit/push`，没有写仓库外临时文件（模型目录只读；测试数据库在系统临时目录的 `TemporaryDirectory` 中）。
