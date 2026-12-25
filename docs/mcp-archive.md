# 独立只读档案 MCP：离线虚构库的检索与出处核对

**状态：独立、离线、只用虚构数据的实验服务端，未接入线上正式库、手机权限、OSS、真实 MCP 宿主或真实个人资料。**

根目录的 `mcp.js` 只演练物料、预算与询价草稿（见 [integration.md](integration.md)）。本轮补的是另一个缺口：让支持 stdio 的 MCP 客户端按当前主体范围**只读检索档案并逐条回读出处**，同时验证初始化、工具列举、参数校验、跨设备拒绝、来源篡改时失败关闭和审计。两者互不替代，`mcp.js` 未改。

## 新增文件

| 文件 | 用途 |
| --- | --- |
| `phone/mcp_archive.py` | 可直接用 stdin/stdout 运行的独立 Python stdio MCP 服务端；仅标准库，检索/权限/指纹复用 `phone/hybrid_memory.py` |
| `phone/test_mcp_archive.py` | 真实子进程端到端测试（37 项，可选模型用例自动跳过） |
| `phone/mcp_archive_demo.json` | 演示数据集：`synthetic-A` 9 条、`synthetic-B` 5 条，覆盖四类记录、同系列更正、已删除墓碑，全部虚构 |
| `docs/mcp-archive.md` | 本说明 |

没有修改 `firmware/`、`phone/hybrid_memory.py`、`mcp.js`、`README.md`、`docs/integration.md` 或其他既有文件；没有 `git add`/`commit`/`push`。测试只使用 `tempfile.TemporaryDirectory` 里的临时数据集与审计文件，不联网、不接触串口、麦克风、付费模型或真实档案。

## 启动

在仓库根目录：

```powershell
& '<python>' -B -X utf8 phone/mcp_archive.py `
  --dataset phone/mcp_archive_demo.json `
  --owner synthetic-A `
  --audit .cache/mcp-archive-audit.jsonl
```

`--audit` 可省略；省略时没有任何审计落盘副作用。`--model` 可省略，此时仍可用词项检索（FTS5 中文双字词 + 英文数字词）；也可用环境变量 `SECRETARY_HYBRID_TEST_MODEL` 指向本地 BGE 目录（`tokenizer.json` 与 `model_quantized.onnx`，沿用 `LocalEncoder` 的 SHA-256 校验，不下载）。若环境变量指向的模型不可用，stderr 说明后回退词项检索；显式 `--model` 不可用则是启动错误（非零退出）。

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| `--dataset <json>` | 是 | 唯一的虚构档案快照文件；不允许其他数据源或通过工具参数指定文件 |
| `--owner <设备/用户归属>` | 是 | 当前 MCP 客户端代表谁；进程启动后固定，工具参数不能改写 |
| `--audit <jsonl>` | 否 | 追加写入的审计文件；不能与数据集是同一文件，所在目录必须存在 |
| `--model <目录>` | 否 | 可选本地 BGE 目录（`LocalEncoder`）；需要 numpy、onnxruntime、tokenizers 可导入 |
| `--kinds <a,b>` | 否 | 可选，本进程获准的记录种类，默认 `voice,diary,memory,task`；用于在同一份数据集上收窄服务端权限 |

启动时读取并校验整份数据集，只为 `--owner` 的、`--kinds` 内的、来源可信且未删除的记录建**内存**索引。配置错误（缺少必填参数、数据集不存在/非 UTF-8/超 4 MiB/结构不合约、未知种类、模型目录损坏等）只在 stderr 报错并以非零码退出；stdout 不输出任何错误文本。启动成功后 stdout 只允许每行一条 JSON-RPC 协议消息，日志与启动错误只到 stderr。

### 客户端配置示例

在支持 stdio MCP 的客户端里登记（JSON 中 Windows 反斜杠需写成 `\\`，或改用正斜杠）：

```json
{
  "mcpServers": {
    "secretary_archive": {
      "command": "<python>",
      "args": [
        "-B",
        "-X",
        "utf8",
        "<repo>\\phone\\mcp_archive.py",
        "--dataset",
        "<repo>\\phone\\mcp_archive_demo.json",
        "--owner",
        "synthetic-A"
      ]
    }
  }
}
```

需要审计时在 `args` 末尾加 `"--audit", "<repo>\\audit.jsonl"`；需要混合检索时加 `"--model", "<模型目录>"`，并让客户端环境里的 `PYTHONPATH` 能找到检索依赖。**未在真实 MCP 宿主中实测**：本文只证明真实子进程上的 stdio 协议往返，宿主是否自动补 `notifications/initialized`、是否读取 `structuredContent`、输出长度限制等均未验证。实际接入请把 `<repo>`、`<python>`、`<模型目录>` 换成自己的绝对路径并先手动跑通测试。

## 协议

按行分隔 JSON-RPC 2.0：stdin 每行一个请求（UTF-8，单行最多 65536 字节），stdout 每行一个响应；通知不产生响应。实现 MCP `2025-06-18` 的最小工具子集：

| 方法 | 行为 |
| --- | --- |
| `initialize` | 仅 `new` 状态可用；要求 `params.protocolVersion` 为非空字符串，可选 `capabilities`/`clientInfo` 为对象。返回 `protocolVersion: "2025-06-18"`、`serverInfo: {name: "secretary-mcp-archive", version: "0.1.0"}`、`capabilities: {tools: {listChanged: false}}`、`instructions` |
| `notifications/initialized` | 无 id 的通知；把 `starting` 转为 `ready`。此前调用 `tools/list` 或 `tools/call` 返回 `-32002` |
| `ping` | 返回 `{}`；允许在初始化前及尚未发 `initialized` 通知时使用，不暴露工具 |
| `tools/list` | `ready` 后返回三个只读工具定义 |
| `tools/call` | `ready` 后按工具名执行。参数不合 schema、未知工具返回 JSON-RPC `-32602`；工具执行期的语义拒绝/不可用按 MCP 规范返回 `result.isError: true` |

错误约定：

- `-32700`：坏 JSON 行、空行、非法 UTF-8；`id` 为 `null`。
- `-32600`：非对象/非 JSON-RPC 2.0/缺方法/非法 id（只接受整数或至多 128 字符字符串，布尔不算整数）；重复 `initialize`；超过 65536 字节的行（丢弃该行剩余到换行，下一条请求仍可处理）；数组批量请求不支持。
- `-32602`：工具参数错误（类型、缺失必填、超 240 字 query、limit 不在 1..5、额外的未知字段、尝试超出 `--kinds` 服务端范围、非法日期、`read_source` 带路径/URL/owner 等附加字段、`kinds` 重复/为空等）、`tools/call` 外层结构错误、未知工具、带 id 的 `notifications/*`（按无效请求）。
- `-32002`：尚未完成初始化（已接受 `initialize` 但未收到 `notifications/initialized` 也算）。
- `-32601`：未知方法（如 `resources/list`、`prompts/list`）。
- `-32603`：内部错误，或 `--audit` 写入失败（审计写不进去就不返回档案内容）。
- 已实现的 `notifications/cancelled` 等未知通知安静忽略；无 id 的未知通知也不产生响应。

单进程串行处理：读一行、答一行。测试覆盖了坏 JSON/坏 UTF-8/超大帧/深层嵌套后协议循环继续存活。

## 工具与 schema

三个工具都是**只读**，`annotations` 均为 `readOnlyHint: true`、`destructiveHint: false`、`idempotentHint: true`、`openWorldHint: false`；`inputSchema.additionalProperties: false`。没有文件、shell/exec、命令、网络、写入、发送、删除、上传、桌面控制工具，也没有 `list_parts`/`check_budget`/`preview_inquiry`。

### 1. `search_archive`

参数（对象，必填只有 `query`）：

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| `query` | string | 必填，1..240 字符，不能为空白 |
| `kinds` | string[] | 可选；`voice`/`diary`/`memory`/`task` 的非空无重复子集，且必须是 `--kinds` 的子集，不能借工具放宽服务端范围 |
| `start` | string | 可选；`YYYY-MM-DD` 或本地无时区 ISO 日期时间（`YYYY-MM-DDTHH:MM[:SS[.ffffff]]` 或空格分隔）；包含该时刻 |
| `end` | string | 可选；同格式；半开区间，不包含该时刻；`start >= end` 为参数错误 |
| `limit` | integer | 可选，1..5，默认 3；超出、浮点、字符串、布尔都拒绝 |
| `mode` | string | 可选，`hybrid`（默认）或 `lexical`。无模型时 `hybrid` 也实际只走词项并在结果 `mode` 中标明 |

权限先于检索：只对当前 `--owner`、`--kinds` 与 `kinds` 交集、`state != deleted`、来源可信的记录建索引和查询。底层用 `hybrid_memory.Index`（FTS5 参数化 SQL；用户 query 只是 MATCH 参数，不是 SQL 片段），并沿用其既有规则：同系列取最新版本（旧计划不参与当前检索）、`supports_detail` 证据字段核对、`limit <= 5`。搜索命中后还会再核一次范围、删除态与来源。无命中返回 `count: 0, hits: []`，不编造。

返回 `content[0].text`（UTF-8 JSON 字符串）与同样的 `structuredContent`：

```json
{
  "count": 2,
  "hits": [
    {
      "id": "a-voice-parcel",
      "kind": "voice",
      "at": "2032-06-13T09:12:00",
      "state": "confirmed",
      "revision": 1,
      "series": "",
      "tags": "寄件 取件",
      "due": null,
      "excerpt": "周六上午十点去松石驿站取纸箱，带上取件码。",
      "excerptTruncated": false,
      "channels": ["fts"],
      "sourceRef": "src-a-voice-parcel"
    }
  ],
  "mode": "lexical",
  "kinds": ["diary", "memory", "task", "voice"],
  "limit": 2
}
```

`excerpt` 为空白折叠后的原文摘录，最多 120 字符加省略号，不返回整段长文；`id` 是后续 `read_source` 的不透明引用，`sourceRef` 是来源快照引用。`channels` 为 `fts`/`vector`/`metadata` 的命中通道。

### 2. `read_source`

参数只有 `id`（string，1..128 字符，按普通字符串精确匹配）。不接受 `path`、`url`、`owner`、`file` 等任何其他字段（带了返回 `-32602`）；路径穿越或 URL 字符串只是一个普通的不存在 ID，按工具失败返回统一拒绝。

流程：参数校验 → 读取当前数据集快照（文件字节变化则重新校验并重建索引）→ 在当前 owner 的条目里查 `id` → 再核 `state != deleted`、`kind` 在服务端与当前调用范围、`source` 与记录同一 owner 且 `kind/at/revision/text` 逐字一致、`sha256 == source_digest(source)`。每次回读都重新做这些判断，不缓存“已验证”结论，也不依赖启动时的旧索引。不存在、其他 owner、`--kinds` 外、已删除、来源缺失或不一致，统一返回：

```json
{"content":[{"type":"text","text":"{\"error\":\"source_unavailable\",\"message\":\"没有可用的来源。\"}"}],"isError":true}
```

不返回 `structuredContent`；不区分“不存在”与“无权/已删除/被篡改”，不泄露正文、其他 owner 的 ID 或存在性。运行期整个快照不可读/不合约（文件被删、JSON 损坏、schema 不合约）时，三个工具都失败关闭，返回 `isError: true` 与 `{"error":"snapshot_unavailable",...}`（`read_source` 同样是统一文案），进程不退出；文件恢复合法后可继续使用。这类拒绝原因只在审计文件里区分，不发给客户端。

成功时 `content[0].text` 与 `structuredContent` 都是：

```json
{
  "id": "a-memory-tea",
  "kind": "memory",
  "at": "2032-06-10T08:05:00",
  "state": "confirmed",
  "revision": 1,
  "series": "",
  "tags": "口味",
  "due": null,
  "recordText": "我喜欢茉莉花茶，不加糖；虚构口令是蓝莓纸鹤。",
  "recordTextTruncated": false,
  "source": {
    "ref": "src-a-memory-tea",
    "kind": "memory",
    "at": "2032-06-10T08:05:00",
    "revision": 1,
    "fingerprint": "37ac157c87b391ec44ceb2bd9b8279f3965a2a90003590001833df843e9a7a6d",
    "text": "我喜欢茉莉花茶，不加糖；虚构口令是蓝莓纸鹤。",
    "textLength": 22,
    "truncated": false
  }
}
```

`recordText` 与 `source.text` 各最多 2000 字符（按 Python 字符计），超出置对应 truncated 标记；`textLength` 是截断前长度。返回里有记录类型、记录时间、修订号与状态；被同系列新版取代但自身未删除的旧记录仍可按 ID 读回（显式历史核对），已删除/撤下的一律拒绝。

### 3. `describe_scope`（可选工具，已实现）

无参数（对象，空 properties，`additionalProperties: false`）。返回当前固定 owner、获准种类、各获准种类中可信且未删除的可见条数与合计，例如 `{"owner":"synthetic-A","kinds":["diary","memory","task","voice"],"counts":{"diary":2,"memory":1,"task":2,"voice":3},"total":8}`。不含其他 owner 的任何计数。

## 本服务采用的权限、数据与审计设计

### 数据集 JSON（`format: "secretary-mcp-archive/1"`）

顶层对象只允许 `format`、`description?`、`records`、`sources` 四个字段；`records`/`sources` 为数组（分别最多 5000/5000 条）；整文件不超过 4 MiB。顶层、记录、来源中任何未知字段都会使启动失败（防止把路径、URL 等塞进数据集期待被读取）。

```json
{
  "format": "secretary-mcp-archive/1",
  "description": "全部为代码生成的虚构档案。",
  "records": [
    {"id": "a-voice-parcel", "owner": "synthetic-A", "kind": "voice",
     "at": "2032-06-13T09:12:00", "text": "周六上午十点去松石驿站取纸箱，带上取件码。",
     "state": "confirmed", "revision": 1, "series": "", "tags": "寄件 取件",
     "due": null, "source": "src-a-voice-parcel"}
  ],
  "sources": [
    {"id": "src-a-voice-parcel", "owner": "synthetic-A", "kind": "voice",
     "at": "2032-06-13T09:12:00", "revision": 1,
     "text": "周六上午十点去松石驿站取纸箱，带上取件码。",
     "sha256": "<source_digest 的 64 位十六进制>"}
  ]
}
```

- 记录：`id` 为 1..80 位 `[A-Za-z0-9_-]`，同一 owner 内唯一（不同 owner 可同名 ID，但按 owner 隔离）；`owner` 1..80 个可打印字符且无首尾空白；`kind ∈ {voice, diary, memory, task}`；`at` 为无时区 ISO 日期/日期时间；`text` 非空且 ≤4000 字符（`state=deleted` 时允许空串）；`state` 默认 `observed`，取自 `confirmed/tentative/cancelled/open/done/observed/deleted`；`revision` 默认 1，正整数（拒绝布尔）；`series` ≤80 字符；`tags` ≤200 字符；`due` 可空，无时区 ISO 日期/时间；`source` 必填并指向 `sources` 中同 owner 的来源 ID。
- 来源：`id`、`owner`、`kind`、`at`、`revision`、`text`（非空，≤8000 字符）、`sha256`（64 位小写十六进制）。它是**受控的内嵌原文快照**，不是路径、文件句柄或 URL；服务端不解析来源中的任何路径，也不按引用去打开文件。整份 `--dataset` 是唯一读取的文件（另有 `--audit` 追加写）。
- 指纹：`source_digest(source)` = 对 `{id, owner, kind, at(规范化无时区 ISO), revision, text}` 做 `json.dumps(ensure_ascii=False, sort_keys=True, separators=(",", ":"))` 的 UTF-8 字节求 SHA-256。源码 `mcp_archive.source_digest` 与测试里独立实现各算一次，互相校验。
- 一致性：一条记录必须是其来源快照的逐字条目——`owner/kind/at/revision/text` 五项相同、`sha256` 匹配，才允许检索与回读；任何一项漂移（改来源正文、改记录正文、改修订号/时间、换错来源、改指纹）都会让该条从索引消失、回读统一拒绝，并在审计记为 `source_mismatch` 或 `fingerprint_mismatch`。`deleted` 墓碑不信任其来源、不参与检索与回读。测试演示：运行中的服务在文件字节变化后立即重读，不继续使用旧快照；恢复原文件后又能正常服务。
- 其他 owner 的记录在加载时完整校验结构、ID 唯一性和来源引用存在/归属一致，但不读取其来源正文、不进索引、不进 `describe_scope` 计数。`--owner` 没有对应的记录是合法的空范围。`--kinds` 是服务端额外收窄的权限，工具 `kinds` 只能在它里面再选，不能扩大。

### 权限边界（本实验能做到什么）

- 身份 = 启动时的 `--owner`；没有 token、OAuth、设备认证、账号绑定或跨进程身份协商。谁能启动这个进程并给数据集就代表谁，操作系统与启动配置负责隔离。
- 两道门：加载阶段只把当前 owner 的可见记录送进 `Index`；`Index` 的 `reader(scope, key)` 回调与 `read_source` 每次回读时再核 owner、kind、state、revision、来源指纹。跨 owner 的 `search_archive` 查询查不到内容，`read_source` 拿对方真实 ID 与拿一个随机不存在 ID 的协议结果完全相同（有测试逐字节比较 `result`）；审计文件里才区分 `outside_scope` 与 `not_found`，且不写被查 ID 原文。
- owner 只能整个进程固定；没有“切换到别人”的工具或参数。要服务另一个设备，需另起一个带相应 `--owner` 的进程（或下一阶段接入真正的认证/授权服务）。
- 只读：不写数据集、不写索引文件（内存 SQLite，进程退出即消失）。唯一写入是显式 `--audit` 的追加。
- 输入边界：单行 65536 字节；query ≤240 字符；`read_source` 的 ID ≤128 字符并原样精确查找；结果最多 5 条命中、摘要 ≤120 字符、回读正文 ≤2000 字符；数据集 4 MiB / 5000 条；没有正则、URL、shell、动态导入或路径参数。`mode` 在无模型时强制实际走 `lexical`。
- 查询原文作为 FTS5 MATCH 参数传入，表名与筛选列来自内部常量和白名单，不拼接用户输入；`") OR *; DROP TABLE catalog; --`、`" OR 1=1 --` 等注入串在测试中不制造跨 owner 结果，之后索引照常工作。hybrid 模式下 `supports_detail` 仍沿用既有规则（字段缺口不据此编造答案）。

### 审计（`--audit` 追加 JSONL）

每次收到 `tools/call`（包括未知工具、参数被拒、权限拒绝、运行期快照不可用）成功或写审计失败前，尝试追加一行；每行字段稳定：

```json
{"ts":"2026-12-25T13:08:02.554Z","owner":"synthetic-A","tool":"search_archive","ok":true,"resultCount":2,"reason":"ok","params":{"argumentCount":2,"queryChars":2,"querySha256":"bb247e68…","limit":2,"rangeGiven":false}}
{"ts":"2026-12-25T13:08:02.6xxZ","owner":"synthetic-A","tool":"read_source","ok":false,"resultCount":0,"reason":"outside_scope","params":{"argumentCount":1,"idChars":11,"idSha256":"9e18dbcc…"}}
```

- `ts` 为 UTC ISO 时间（毫秒）；`owner` 是当前固定主体；`tool` 是工具名（未知/非法名称记为 `<invalid>` 或原样仅当匹配 `[A-Za-z_][A-Za-z0-9_.-]{0,63}`）；`ok` 仅 `reason=="ok"` 为真；`resultCount` 成功搜索为命中数、成功回读为 1、`describe_scope` 为当前可见总数、其余为 0；`reason` 取 `ok`、`unknown_tool`、`invalid_arguments`、`not_found`、`outside_scope`、`deleted`、`source_missing`、`source_mismatch`、`fingerprint_mismatch`、`snapshot_unavailable`、`internal_error`。
- `params` 只含摘要：搜索记录 `queryChars` 与 `querySha256`、请求的合法 `kinds`、合法 `limit`、合法 `mode`、`rangeGiven`；回读记录 `idChars` 与 `idSha256`。**不写 query 原文、ID 原文、正文、摘录、来源正文、结果对象**。审计文本是纯 ASCII（中文只以哈希/长度出现，避免编码问题）；测试断言虚构敏感词与查询词不出现在审计里，只以长度和 SHA-256 出现。
- 追加语义：`open(..., "a")` 每行 flush；重启不会截断旧行（测试比较重启前字节前缀）。`--audit` 文件不可写、是目录、或与数据集同一文件时会失败：启动前检查并拒绝启动；运行中审计写入失败则本次调用返回 `-32603` 且**不返回档案内容**，协议循环继续存活。不带 `--audit` 不创建任何审计文件。
- 审计不是防篡改日志：没有签名链、哈希链、远程汇聚、防删除、轮转/大小上限或保留策略。短查询/ID 的 SHA-256 并非匿名化（枚举空间小，可被猜测），审计文件本身应视为敏感数据并由操作系统权限保护。

## 运行测试

在仓库根目录，按本机环境设置依赖后运行（把 `<python>`、`<模型目录>`、`<依赖目录>` 换成本机路径）：

```powershell
$env:PYTHONPATH='phone;<依赖目录>'
$env:SECRETARY_HYBRID_TEST_MODEL='<模型目录>'
& '<python>' -B -X utf8 -m unittest discover -s phone -p 'test_mcp_archive.py' -v
```

无模型/无检索依赖也能跑核心用例；`SECRETARY_HYBRID_TEST_MODEL` 未设置或为空时，`LocalModel` 用例 1 项按 `skipUnless` 跳过。子进程由 `subprocess.Popen(..., stdin=PIPE, stdout=PIPE, stderr=PIPE, text=True, encoding="utf-8", bufsize=1)` 启动，逐行写入/读取，所有清理在 `addCleanup` 中 `close → wait → kill → wait`；测试文件的 `clean_env` 保留调用者 `PYTHONPATH` 中除 `phone/` 外的检索依赖、移除代理变量与模型变量、把本仓库 `phone/` 放在最前，以便模型用例仍能导入 numpy/onnxruntime/tokenizers。服务端启动时也把自身所在目录插到 `sys.path`，因此从任意 cwd、无 `PYTHONPATH` 也能 import `hybrid_memory`（有专门用例）。

### 实际测试结果（2026-12-25，Windows，Python 3.11.5）

| 运行 | 结果 |
| --- | --- |
| `python -B -X utf8 -m unittest discover -s phone -p 'test_mcp_archive.py' -v`，**带模型**（上面的完整环境，`SECRETARY_HYBRID_TEST_MODEL=<模型目录>`） | **Ran 37 tests in 29.7s — OK**（37 项全部通过，含 1 项模型/混合检索） |
| 同上，**不带模型**（只设 `PYTHONPATH=phone`，清空 `SECRETARY_HYBRID_TEST_MODEL`、不设 `SECRETARY_OPUS_DLL`） | **Ran 37 tests in 28.9s — OK (skipped=1)**：36 项通过，1 项跳过 |
| 既有 `voice` 基线（交接目录的 `DSH-test.py voice`，未修改该脚本） | **Ran 45 tests in 1.35s — OK** |
| 既有 `memory` 基线（`DSH-test.py memory`：`test_hybrid_memory`、`test_research`、`test_memory`） | **Ran 41 tests in 9.22s — OK** |

说明：早期运行有过开发期失败，均已在新增文件内修复并以上面两次完整重跑为准；没有改旧基线文件。另做了一次演示数据集端到端 smoke（不依赖测试框架）：`initialize` → `notifications/initialized` → `tools/list` → `describe_scope` → `search_archive("纸箱")` 命中 `a-voice-parcel`、`a-plan-new` → `read_source("a-memory-tea")` 返回原文与指纹 → `read_source("b-voice-key")` 统一拒绝 → `limit=6` 得 `-32602`，进程正常退出 rc=0、stderr 为空、审计 5 行（成功 3、越权 1、参数被拒 1）。

37 项覆盖：

- **协议（5）**：`initialize` 结果/版本/能力、`tools/list` 工具名与只读标注、无危险工具名、`ping`、未初始化与 `initialized` 通知门槛、重复初始化、未知方法、会前/会后通知、错误 id/坏 JSON 行、空行、数组批量、坏 UTF-8、超大帧、深层嵌套 JSON、孤立代理项 query 不崩溃、超长不回显、stdout 干净与 stderr 安静、EOF 无换行、任意 cwd 且无 `PYTHONPATH` 启动。
- **检索（7）**：命中带摘录/种类/时间/修订/ID/来源引用/通道；`kinds`/日期半开区间/`limit`/空结果不编造；服务端 `--kinds` 不可被工具放宽；注入串无效；`hybrid_memory` 系列更正只展示当前版本；来源漂移/删除后失败关闭；回读长度截断。
- **回读（含在上述检索 7 项中）**：按 ID 核对原文、时间、修订号、来源种类、SHA-256 指纹一致；已删除/不存在/大小写不同 ID 统一拒绝；同系列旧版可按 ID 核对历史；回读长度截断。
- **隔离（3）**：跨 owner（双向）搜不到、读被统一拒绝、响应无正文、与随机不存在 ID 结果相同；`describe_scope` 不泄露他人计数；空 owner 合法；owner 参数不可改；审计里 `outside_scope` 与 `not_found` 仅在私有日志区分。
- **失败关闭（5）**：运行中改来源正文、改记录正文、改 `sha256`、改成删除墓碑或运行期删文件/破坏 JSON，均不返回陈旧或未授权内容，协议仍存活，恢复合法文件后可用；审计原因只在审计里体现。
- **参数（6）**：未知工具、query 空/超 240/非字符串、limit 0/6/负数/浮点/字符串/布尔/超大、kinds 空/重复/未知/超范围、start/end 非法格式/时区/倒序、mode 非法、额外字段（path/url/owner/sql/constructor）；`read_source` 只有 `id`；路径穿越/URL/文件 URL 等作为普通 ID 统一拒绝；`tools/call` 外层结构错误。
- **审计（4）**：每次 `tools/call` 一行、工具名/成功失败/结果数/原因/参数摘要；query、ID、正文与虚构敏感词不以明文或十六进制出现；重启追加保留旧字节；不带 `--audit` 不创建文件；坏审计路径/与数据集同文件拒绝启动；运行中审计不可写时 `-32603` 且不泄内容。
- **启动配置（6）**：缺/错参数、不存在/目录/缺失 owner、空或含换行 owner、未知 `--kinds`、坏数据集 schema（非 JSON、未知 kind/state/字段、坏 id、重复 id、缺来源、跨 owner 来源、带时区时间、超长正文、布尔 revision、坏指纹、错 format 等）非零退出且 stdout 为空、stderr 有明确报错；显式坏 `--model` 拒绝启动、环境模型不可用仅回退词法；正常退出码 0。
- **模型（1，可选）**：真实子进程传 `--model`，改写问法“带猫打预防针的地方”走 `hybrid` 并由 `vector` 通道命中 `a-diary-vet`，`lexical` 同问法不命中；加载模型后跨 owner 仍拒绝、回读重新核指纹；`mode` 字段为 `hybrid`。

## 已知局限与未做项

- **只用虚构数据**。演示集 14 条、测试集 12 条，规模很小且为作者自编，不能代表真实口语转写、长期档案、模糊时间表达或大规模检索质量。未读取真实手机/电脑档案、OSS、数据库或真实个人资料。
- **没有接真实产品**：没有接 `Session`、手机端、同步协议、真实来源适配器、加密存储、设备认证、账户体系、OSS 或线上正式库；`--owner` 是调用方自报的启动参数，不是经过验证的身份。写入、发送、删除、修改、重新授权另需本人确认与专门设计，本服务一概不提供。
- **未在真实 MCP 宿主中实测**（如 DSH 或其它桌面/IDE 客户端）。只验证了真实子进程上的 stdio JSON-RPC 往返与自写客户端脚本。服务端自报的 `2025-06-18` 是最小工具子集兼容，不包含 resources、prompts、sampling、roots、elicitation、logging、progress、取消语义、分页、通知 `listChanged` 等。
- **来源是内嵌快照，不是文件/OSS 读取**：`sources` 与记录必须逐字相同，不能由摘要生成；不提供“按来源路径回读”的能力，因此“来源”只证明与同一数据集中受控快照一致，不证明真实世界来源、签名来源或外部原始文件未被替换。数据集文件本身被有权限者整体替换时，本服务无法察觉（没有外部信任锚）。
- **运行期重载**：每次工具调用都重读整份数据集并比较字节；字节变了就整体重建内存索引，不是增量更新。大文件/每次模型重编码会有开销；这里仅支持小型虚构库。重载不是原子的跨请求事务：并发外部写可能被读成半成品并导致本次失败关闭；只在单进程串行调用下测试。
- **审计**非防篡改、无轮转/上限/远端汇聚；哈希不是匿名化；`--audit` 写失败时返回 JSON-RPC `-32603`，没有另设高可用日志或降级队列。没有调用级限流；行/大小上限只降低滥用面，不等于完整 DoS 防护。Windows 文件共享/权限隔离依赖操作系统配置。
- **模型可选**：`--model` 依赖外部可导入的 numpy/onnxruntime/tokenizers 与校验过的本地 BGE 文件；未传模型只有词项检索，`hybrid` 名不副实（结果会标 `mode: "lexical"`）。模型输入截断到 256 token、向量精确扫描，沿用 `hybrid_memory.Index` 的既有上限与 `supports_detail` 启发式；无生成式回答，工具结果只是结构化证据，客户端仍自行决定是否交给模型。
- **未做**：真实 MCP 宿主兼容矩阵、真实模型工具调用循环、写入/发送/删除工具与本人确认流程、默认开启桌面控制（不需要，也未开启）、手机权限、网络、OSS。下一步若要产品化：接入真实认证与设备绑定 → 用增量/加密存储替换内存虚构快照 → 在隔离宿主中做只读工具调用演练并记录调用器证据 → 另行评审写操作确认与审计汇聚。
