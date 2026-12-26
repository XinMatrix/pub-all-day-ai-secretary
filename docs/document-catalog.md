# S10 · 附件/文档按页检索目录（本地实验）

2026-12-25 深夜。对应 23 号清单 S10「微信/附件/PDF/多媒体的目录接入」。本轮只做**本地、离线、确定性**的页面目录与引用，不接微信导出、不读真实文件、不调用模型、不联网。

## 做了什么

- `phone/document_catalog.py`
  - `Page(owner, doc_id, title, page, at, text, locator)`：一页已抽取的文档文本，归属一个 owner；时间无时区本地时间；`cite()` 输出 `[doc/<id> · <标题> · 第N页 · 日期]`。
  - `DocumentCatalog(owner, pages, reader=None)`：只保留该 owner 的页；重复页指纹冲突拒绝；`reader(owner, doc_id, page)` 二次回读，指纹不符/缺页/异常即丢弃，不引用旧内容。
  - `search(question, grant, limit=3)`：中文双字词 + 字母数字编号；至少覆盖 25% 查询词或命中 2 个以上词才算候选（单个偶然双字词不回答页面题）；按覆盖率排序；最多 5 条。
  - `DocGrant(owner, doc_ids=None, start=None, end=None)`：按 owner、可选文档 id 集合、时间窗 `[start, end)` 过滤；跨 owner 授权直接 `denied`。
  - `answer(...)`：`answered`（每条带标题、页码、日期、摘录与引用）、`insufficient`（无页/无命中）、`denied`；最多 3 条默认、硬上限 5。
- `phone/document_ingest.py`
  - `parse_text(text, owner, doc_id, title, at)`：按换页符 `\f` 或 `--- page N ---` / `=== 第N页 ===` 标记切页；空页跳过。
  - `load_text_file(path, ...)`、`load_json(path, ...)`：显式指定文件，不扫描目录；JSON 形如 `{"title","at","pages":[{"page","text"}]}`。
  - **不做 PDF 解析/OCR**：产品 Python 没有 pypdf/fitz 等库；需由上游把 PDF/图片文字抽取成文本或 JSON 后再进入本目录。文件路径不进入 `locator`（仅 `doc/<id>/p<N>`）。
- **测试**：`test_document_catalog.py` 6 项（页级命中与引用、跨 owner/文档授权过滤、时间窗、reader 篡改/缺页失败关闭、非法参数与重复页、空目录/无命中）；`test_document_ingest.py` 3 项（换页符/标记切页、文本文件入目录检索、JSON 校验与缺文件）。全部通过。

## 追加：2026-12-26 凌晨 · PDF 文本页抽取（S10 第二步）

- 新增 `phone/pdf_ingest.py`：`extract_pages(path, password=None)` 用可选的 `pypdf` 读取显式给出的本地 PDF，逐页 `extract_text()`；`load_pdf(path, owner=..., doc_id=..., title=..., at=..., password=...)` 把有可抽取文字的页转成 `document_catalog.Page`（页码即 PDF 页号、`locator=doc/<id>/p<N>`，跳过无文本页并返回 `empty=True`，不崩溃）。
- 加密 PDF 需显式传 `password`；错误密码/损坏文件抛 `ValueError`；缺文件 `FileNotFoundError`。不做 OCR（扫描件无文本页会为空）、不渲染、不联网、不扫描目录、不调用模型。
- `pypdf` **没有 vendored 进仓库**：已装在私有目录 `F:\Android\Secretary80-Lab\pdfdeps`（pypdf 7.4.2），运行时需把该目录加入 `PYTHONPATH`（测试会自动加）；产品默认路径未依赖它。
- **测试** `test_pdf_ingest.py` 3 项：两页 PDF → Page 列表 → `DocumentCatalog` 按页命中并引用第 2 页；空白页为空列表、坏 PDF 抛 ValueError、缺文件；owner 隔离与自定义标题。全部通过（本机带 pypdf 环境）。
- 仍未接：真实微信导出/附件目录、图片 OCR、扫描件、PDF 目录持久化、以及把 PDF 页接入 `Research`/`ArchiveBridge` 默认路径。PDF 文件本身的读取仍由调用方显式传入。

## 边界

- 没有真实 PDF/OCR/微信导出接入；没有附件二进制、图片、音视频时间片段。
- 没有把文档目录接入 `Research` / `ArchiveBridge` 的默认路径（它是独立模块，后续可在 `ArchiveBridge` 增加文档来源后统一路由）。
- 词项是双字词规则，非语义/事实蕴含；页码来自调用方抽取结果，抽取质量由上游决定。
- 仅内存目录；没有持久化索引（可复用 S3 的 `IncrementalIndex` 思路，但页级文档尚未接）。

## 追加：2026-12-26 凌晨 · 文档页接入本地 Research（S10 第三步）

- 新增 `phone/document_source.py`：`load_documents(directory, owner)` 只读 `directory/<owner>/` 下**直接子级**的 `*.json`（`document_ingest.load_json`）与 `*.txt`（`load_text_file`，按换页/`--- page N ---` 切页）→ `DocumentCatalog`；所有页归属当前配对 owner（每 owner 一个子目录，另一 owner 看不到）；坏文件跳过并计入 `errors`；`answer_documents(catalog, question)` 返回 `(text, citations)` 或 None。
- `Research` 新增 `document_dir` 与 `document_answer(prompt)`；在 `archive_rag` 路径下：当 `ArchiveBridge` 返回 `answered` 时**仍以档案为准**；当档案 `insufficient`/无数据（None）且 `--document-dir` 已配置时，尝试文档页；有命中则以页级引用回答（`《标题》第N页 … [doc/…]`），否则沿用原弃答。`bridge.py` 新增 `--document-dir <私有目录>`（未传则行为不变）。
- **测试** `test_document_source.py` 6 项：只读当前 owner 子目录、坏文件/缺目录安全、跨 owner 隔离、文字 `ask/1`「查记忆 发票金额是多少」由文档页回答且不调 `lookup`、未配置时保持旧行为、档案有答案时不被文档覆盖。`test_research`+`test_archive_bridge`+`test_s5_revocation`+`test_document_source` 48 项通过。
- 仍未做：真实 PDF 自动抽取入目录（`pdf_ingest.py` 需调用方显式转换后放 `documents/<owner>/`）、微信导出/附件、图片 OCR、文档页进 MCP/RAG 索引、维护页显示文档计数；**尚未在正式后台配置 `--document-dir`**（当前无真实文档）。

## 追加：2026-12-26 凌晨 · PDF → 文档页一键转换（S10 第四步）

- 新增 `phone/pdf_to_documents.py`：`convert(pdf, owner, documents_dir, doc_id=..., title=..., password=..., now=...)` 用 `pdf_ingest.load_pdf` 抽取显式 PDF 的文本页，写成 `<documents_dir>/<owner>/<doc_id>.json`（`document_ingest.load_json` / `document_source.load_documents` 直接可读），之后本地 `Research` 文字问答即可按页引用。CLI：`--pdf --owner --dir [--doc-id --title --password]`。
- 仅读显式 PDF、不扫描目录、不联网、不 OCR；无文本页（扫描件）返回 `written=False` 且不写文件；坏 owner（含路径分隔/..）拒绝。`pypdf` 从私有 `F:\Android\Secretary80-Lab\pdfdeps` 自动加入 `sys.path`（未 vendored）。
- 测试 `test_pdf_to_documents.py` 4 项：两页 PDF → owner JSON → `DocumentCatalog` 第 2 页命中、另一 owner 看不到；空白 PDF 不写；坏 owner/缺文件；端到端 `Research.answer("查记忆 invoice total")` 由 PDF 页回答且不调 `lookup`。全部通过；CLI 实测把 2 页合成发票转为 247 字节 JSON。
- 仍未做：自动监视 PDF 目录/定时转换；真实 PDF/扫描件 OCR；手机端上传 PDF 入口；文档页进持久索引或 MCP。

## 追加：2026-12-26 凌晨 · 扫描件/图片 OCR（S10 第五步，Windows 内置 OCR）

- 新增 `phone/win_ocr.ps1` + `win_ocr.py`：调用 **Windows 自带** `Windows.Media.Ocr`（中文需系统装了 zh-Hans-CN OCR 语言包）与 `Windows.Data.Pdf` 渲染页面；不下载/安装第三方包、不联网。`ocr_pdf(pdf)` 每页渲染 1600px 宽→OCR→`[{"page","text"}]`；`ocr_image(image)` 单图一页；自动去掉中文 OCR 字间空格/标点旁空格、丢空行。
- `pdf_to_documents.convert(..., ocr=True)`：先走 pypdf 文本抽取，**只有文本抽不出的页**才用 OCR 补；新增 `convert_image(image, owner, documents_dir, ...)`；CLI 增加 `--ocr`、`--image <图片>`（与 `--pdf` 二选一，`--language` 可选）。仍是显式单文件、写入 `Documents/<owner>/<id>.json`，之后 `Research` 本地问答按页引用。
- **测试** `test_win_ocr.py` 2 项（Pillow 画中文图→OCR 读「三百元/财务部」且字间空格已归一；一张图片型 PDF 无文本→`ocr=False` 不写、`ocr=True` 写入且含「三百元」）；本机 Windows OCR 已有 zh-Hans-CN，2 项通过，耗时约 3 秒。
- **实测**：`pdf_to_documents.py --image ... --owner ...` 写中文便签；`--ocr` 把图片型 PDF 的 1 页写成 `{"text":"备用钥匙放在玄关抽屉里。"}`（175 字节 JSON）。
- 仍是 Windows 专属、依赖系统语言包；无 OCR 时 `ocr=True` 只记录 `ocr_error` 且不写空页；不是第三方 OCR，不处理手写/复杂版式；未接手机端上传。

## 追加：2026-12-26 凌晨 · 显式微信聊天导出 → 文档页（S10 第六步）

- 新增 `phone/wechat_export.py`：只读**用户自己显式导出的单个文件**（不登录微信、不读数据库、不扫盘、不联网、不调模型），支持三类来源：
  1. `{"title", "messages":[{"at","sender":"me"|"them"|名称,"text"}]}`；
  2. 旧版演示格式 `{"people":[...], "records":[{"kind":"wechat","person","day","time","sender","text"}]}`（`day` 相对 `base_date`，默认今天，按人物名标注）；
  3. 纯文本转录，一行一条 `[2026-12-25 14:30] 小明: 内容` / `2026-12-25 14:30 小明：内容`，续行并入上一条。
- `parse_messages` / `parse_text` / `build_pages` / `convert_export`；按最多 `--max-chars`（默认 1800）分页、**不拆断单条消息**；写 `<documents_dir>/<owner>/<doc_id>.json`，`document_source`/`Research` 即可按页引用；空导出不写文件；坏 owner 拒绝；跳过空消息并计数。CLI：`--input <导出文件> --owner --dir [--doc-id --title --max-chars]`。
- **测试** `test_wechat_export.py` 5 项：JSON 消息解析/文本续行、旧演示格式按天与人物、长消息不拆断与写入/另一 owner 隔离/第 1 页引用、空/坏导出不写，以及端到端 `Research.answer("查记忆 林知夏说周末去哪儿看展")` 由聊天页回答（含标题+第1页、不调 `lookup`）。**CLI 实测**：演示 JSON → 4 条消息/1 页（499 字节）；文本 → 2 条/1 页（262 字节）。
- 仍未做：真实微信数据库/PC 客户端导出格式适配；附件/图片/音视频时间片段；加密存储（`Documents/` 当前为普通私有文件）；手机端上传入口；不自动提取聊天中的待办/承诺。

## 追加：2026-12-26 凌晨 · 显式文档问法「查文档 / 查附件 / 查文件」（S10 第七步）

- 之前档案有数据时，文档页只在档案无证据时才被使用；用户想明确查文档（如「查文档 发票金额是多少」）没有入口。现新增 `web_answer.DOCUMENT` 前缀（`查文档/搜文档/查附件/搜附件/查文件/查资料/…`），`plan()` 返回 `kind="local"` 且去掉前缀；`Research.answer()` 当 `document_dir` 已配置且问句带该前缀时，**先用文档页回答**（页级引用、不联网）；文档无证据再走原本地档案/记忆判断。
- 未配置 `--document-dir` 时前缀仍本地路由但不编造（回退本地判断）；`查文档` 只有明确前缀才优先文档，普通「查记忆 …」仍档案优先、文档兜底，原有行为不变。
- 测试 `test_document_source.py` 新增 2 项：三种前缀都由文档页回答且不调 `lookup`；无文档目录时正常回退且不编造。`test_document_source` 8 项；`test_research`+`test_archive_bridge`+`test_voice_local_router`+`test_document_source`+`test_wechat_export`+`test_pdf_to_documents`+`test_web_memory_bench` 65 项通过。

## 追加：2026-12-26 凌晨 · Word `.docx` 文本抽取（S10 第八步）

- 新增 `phone/docx_ingest.py`：**只用标准库**（`zipfile` + `xml.etree`），只读显式指定的 `.docx` 文件（不扫目录、不联网、不需要 python-docx）。抽取 `word/document.xml` 的段落文本、表格（按行 `单元格 | 单元格` 展平）；在 `w:br type=page` / `lastRenderedPageBreak` / `pageBreakBefore` 处以及 `Heading1/2` 前后**分页**；单页上限约 4000 字符，超长段按 3000 字符切；空页跳过。
- `load_docx(path, owner, doc_id, title, at)` → `Page` 记录；`convert_docx(docx, owner, documents_dir, doc_id, title, now)` 写 `Documents/<owner>/<doc_id>.json`（与 `document_source` 同格式，随后可用 `查文档 …` 按页引用）；CLI `--docx --owner --dir [--doc-id --title]`。坏 zip / 非 docx / 无 `word/document.xml` 都拒绝；空文档不写；坏 owner 拒绝。
- **测试** `test_docx_ingest.py` 5 项：段落/标题/表格/分页抽取、写入 owner JSON 与跨 owner 隔离 + 页级命中、坏输入/空文档/路径穿越、Unicode、端到端 `Research.answer("查文档 发票金额")` 由 Word 页回答且不调 `lookup`。全部通过。**CLI 实测** 合成的 2 页采购合同 → 2 页 JSON（2 页：价款/管辖）。
- 仍未做：`.doc` 旧格式、扫描版 docx 内图片 OCR、`.xlsx/.pptx`、页眉页脚/批注/脚注。

## 追加：2026-12-26 凌晨 · Excel `.xlsx` 文本抽取（S10 第九步）

- 新增 `phone/xlsx_ingest.py`：**只用标准库**（zipfile + xml.etree，不需要 openpyxl），只读显式 `.xlsx`。每个工作表成一个文档页（长表每 200 行/页分页），每行按列用 ` | ` 连接；支持 inlineStr、sharedStrings、布尔、公式缓存值（无缓存值则显示 `=FORMULA`）；合并单元格读左上值。
- `load_xlsx(path, owner, doc_id, title, at)` → `Page`（正文前缀 `[表名]\n`）；`convert_xlsx(...)` 写 `Documents/<owner>/<doc_id>.json`（同 `document_source` 格式，`查文档 …` 可按页引用）；CLI `--xlsx --owner --dir [--doc-id --title]`。坏 zip/非 xlsx/空表拒绝或不写；坏 owner 拒绝。
- **测试** `test_xlsx_ingest.py` 6 项：多工作表行列、写入+owner 隔离+页级命中、坏输入/空表、长表分页、sharedStrings+公式、端到端「查文档 设计费」由 Excel 页回答且不调 `lookup`。全部通过。**CLI 实测**：openpyxl 生成的 2 工作表预算表 → 2 页 JSON（预算表 3 行 + 备注）。
- 仍未做：旧 `.xls`、图表/图片、公式求值（只显示缓存值）、日期格式转为可读日期、`.pptx`、页眉页脚。

## 追加：2026-12-26 凌晨 · PowerPoint `.pptx` 文本抽取（S10 第十步）

- 新增 `phone/pptx_ingest.py`：**只用标准库**（zipfile + xml.etree，不需要 python-pptx），只读显式 `.pptx`。**每张幻灯片一页**，按 `ppt/presentation.xml` 的 `sldIdLst` 关系顺序（不是文件名顺序）取页；收集所有形状/表格/组合内的 `a:t` 段落（一段一行），有演讲者备注时在页末追加「备注：」段（去掉纯数字页码占位）。不读图表/图片，不 OCR。
- `load_pptx`/`convert_pptx` 写 `Documents/<owner>/<doc_id>.json`（同 `document_source` 格式，`查文档 …` 可按页引用）；CLI `--pptx --owner --dir [--doc-id --title]`。坏 zip/非 pptx/空演示拒绝或不写；坏 owner 拒绝。
- **测试** `test_pptx_ingest.py` 4 项：按演示顺序抽取并含备注、写入+owner 隔离+第1页命中、坏输入/空演示、端到端「查文档 预算」由幻灯片页回答且不调 `lookup`。全部通过。**CLI 实测** python-pptx 生成的 2 页评审稿 → 2 页 JSON（含标题/两条要点）。
- 仍未做：旧 `.ppt`、图表数据、图片/SmartArt 文字、备注以外的批注、`.doc`/`.xls`；生成的 JSON 仍为私有目录明文。

## 追加：2026-12-26 凌晨 · 统一「一个文件」转文档页入口（S10 收束）

- 之前 PDF/Word/Excel/PowerPoint/聊天/OCR 各有 CLI，格式多时要记多个参数。新增 `phone/documents_cli.py`：`convert_file(file, owner, documents_dir, doc_id, title, now, ocr=False)` 按扩展名自动选抽取器，统一写 `<documents_dir>/<owner>/<doc_id>.json`：
  - `.pdf` → `pdf_to_documents.convert`（`--ocr` 才用 Windows OCR）；`.docx`/`.xlsx`/`.pptx` → 各自标准库抽取器；`.txt` → 换页/页标记文本；`.json` → `pages` 抽取文档或聊天导出（`messages`/旧 `records`）；图片（png/jpg/jpeg/bmp/gif/tif/tiff）→ Windows OCR；`.doc/.xls/.ppt` 等未知类型拒绝。
- CLI：`python -B -X utf8 phone/documents_cli.py --file <文件> --owner <owner> --dir <私有目录> [--doc-id --title --ocr]`；输出 `[kind] 已写入 N 页 → 路径`，空文件/无文字返回 2；坏 owner 拒绝。
- **测试** `test_documents_cli.py` 4 项（txt 两页与第2页引用、xlsx/docx 分派与 owner 隔离、聊天 JSON 按形状识别、坏输入/未知类型/坏 owner）。全部通过。**实测**三个真实样本（docx/xlsx/pptx）统一入口分别写 2 页。
- 仍未做：没有 `--recursive` 批量目录（保持显式单文件）、没有转换后的自动文档索引/手机上传；`.doc/.xls/.ppt` 旧格式、图表/图片型演示文稿文字未支持。

## 追加：2026-12-26 凌晨 · 字幕 `.srt` / `.vtt` 文本抽取（S10 第十一步）

- 新增 `phone/subtitle_ingest.py`（纯标准库）：只读显式字幕文件。支持 `.srt`（序号 + `00:00:01,000 --> …` + 文本行）、`.vtt`（`WEBVTT` 头、可选 cue id/设置，忽略 `NOTE`/`STYLE` 块）、以及纯文本 `[HH:MM:SS] 说话人: 内容` 兜底；去掉 `<i>`/`<font>`/`<v>` 等标签，保留原文标点；每条字幕前加 `[HH:MM:SS]`，按约 60 行 / 1800 字分页且不拆断一条字幕。
- `load_subtitles`/`convert_subtitles` 写 `Documents/<owner>/<doc_id>.json`；`documents_cli.py` 的扩展名分派新增 `.srt`/`.vtt`（`kind=subtitle`）；独立 CLI `--subtitle --owner --dir [--doc-id --title]`。空字幕不写、坏 owner 拒绝、缺失文件报错。
- **测试** `test_subtitle_ingest.py` 7 项：SRT 时间/多行/标签、VTT 头/注释/设置、纯文本兜底、长字幕分页+写入+第129条命中+owner 隔离、空/坏 owner/缺失、`documents_cli` 分派 srt、端到端「查文档 预算」由字幕页回答。全部通过。**CLI 实测** 2 条字幕 → 1 页 JSON（`[00:00:01] 会议改到周四下午…`）。
- 仍未做：`.ass/.ssa`、音视频时间片/媒体本体、自动转写字幕；字幕时间戳只是文字里的定位标记（不进 `locator` 结构）。

## 追加：2026-12-26 凌晨 · 文档 CLI 的查看/移除（S10 收尾）

- `documents_cli.py` 新增 `list_owner_documents(documents_dir, owner)`（只读复用 `document_source.list_documents`，只标题/页数/日期，不含正文）与 `remove_document(documents_dir, owner, doc_id)`（只删 `<dir>/<owner>/<doc_id>.json`，owner 与 doc_id 白名单校验，拒绝 `../`/斜杠/超长；不存在返回 None）。
- CLI 新增 `--list`（打印当前 owner 文档清单：id/页数/时间/标题）与 `--remove <doc_id>`；`--file` 仍是转换。实测转换 → `--list` 1 份/2 页 → `--remove` → `--list` 0 份。
- 测试 `test_documents_cli.py` 新增 `test_list_and_remove_owner_documents`（另一 owner 不能列/删；坏 id/穿越被拒；删除幂等）。**注意**：移除只删已抽取的 JSON 文档页（`Documents/<owner>/` 下），不删原始 PDF/Word 源文件，也不动档案/记忆。

## 追加：2026-12-26 早晨 · 语音问「电脑里有哪些文档」（S2/S10，手机不加按钮）

- 0.49 手机菜单恢复纯净后，「电脑文档」清单页没有入口了。为了让这件事仍能直接用嘴问，新增本地意图 `DOC_LIST`（`web_answer.py`）：`电脑里有哪些文档`、`我有哪些文档`、`电脑上存了哪些文件`、`文档列表`、`文档清单`、`电脑文档`（以及前面带「查记忆 / 查文档 / 帮我」的变体）。
- `document_source.document_list_answer(dir, owner)` 只返回当前 owner 的**标题/页数/日期**（用 `list_documents`），不返回正文；空目录时明确说「电脑上还没有当前手机可查的文档。把文件转进文档目录后再问我。」；`Research.answer` 在任何档案/网页路径之前处理它（本地、不调 `lookup`、不调模型）；`voice_local_router` 也把它当本地意图，语音路径不因 `plan()` 返回 None 而漏掉。
- 测试：`test_document_source.py` 新增 `test_voice_document_list_questions_answer_titles_only`（7 种问法、只含标题不含正文、来源含 `doc/invoice`、空目录说还没有、另一 owner 看不到）；`test_voice_local_router.py` 增「电脑里有哪些文档」「文档列表」2 例；相关 62 项通过。
- **真实后台**（08:50:08 重启 PID 9644）：Documents 目录当前为空，`电脑里有哪些文档`/`我有哪些文档`/`文档列表` 均本地回答「电脑上还没有当前手机可查的文档。把文件转进文档目录后再问我。」，`lookup` 未被调用；临时合成文档里回答过「电脑上有 1 份可查的文档：《预算表》1 页」。
- 仍未做：语音「删除某份文档」、语音改名；文档清单一次最多列 20 份（其余提示还有 N 份）。