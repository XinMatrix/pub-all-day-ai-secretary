# S8 · 真实联网查询冒烟（2026-12-26 凌晨）

对应 23 号清单 S8 的「真实公开资料少量实测」。此前 `web_memory_bench.py` 只有 23 个冻结纯函数用例（不联网、不调模型）。本轮补了一个**可选、手动运行**的真实联网冒烟脚本 `phone/web_lookup_live.py`：

- 走**线上生产路径** `web_answer.lookup`：DeepSeek 搜索 `/v1/tools/search` → 页面提取 `pages()` → `/chat/completions`（`deepseek-flash`，JSON 证据）→ `validate_answer`（引文核对、数字/币种/时效/冲突规则）。
- 用 5 个公开、非个人查询：长城有多长、中国首都是哪里、杭州西湖在哪里、RTX 5070 价格、今天 杭州 天气。
- 只打印每题的 `kind / 耗时 / 文本长度 / 出处长度 / web_search / web_fetch` 计数，不打印答案或出处正文；不接触任何私人档案或记忆。
- 需要 `--key-file`（本地私钥文件，不提交、不写日志），并消耗少量 API 额度；**不进单元测试套件**。

## 实测结果（2026-12-26 02:1x，本机网络）

| 查询 | 结果 | 耗时 | 出处长度 |
|---|---|---|---|
| 长城有多长 | answered | ~1.25 s | 261 |
| 中国首都是哪里 | answered | ~0.95 s | 150 |
| 杭州西湖在哪里 | answered | ~0.79 s | 190 |
| RTX 5070 价格 | answered | ~1.59 s | 161 |
| 今天 杭州 天气 | unknown（如实说没找到足够依据） | ~0.90 s | 0 |

汇总：5 题中 **4 answered、1 unknown（诚实弃答）**，无异常/超时/网络错误。`web_search` 每题 1 次、`web_fetch` 0 次（未用深度模式）。前两次运行里「长城有多长」「RTX 5070 价格」「今天 杭州 天气」曾出现「未通过核对」或 `unknown`，与上游搜索结果变化/模型引文有关；重试后为上述结果。**这不是稳定性保证**，只说明生产路径真实可通、校验规则在真实返回上生效。

## 仍未做

- 没有把 `web_memory_bench` 的冻结用例与真实联网结果自动比对（真实来源每天变）。
- 没有做「公开信息 + 本地记忆」的联合真实联网实测（本地记忆库目前为空）；联合判断仍靠冻结题库与 `Research.public_model` 的纯函数测试。
- 没有做多来源矛盾/过期的真实网页实测；没有覆盖深度模式（`web_fetch` 扩展）与公开链接读取的真实网页。
- 没有把 `web_lookup_live.py` 接到维护页或定时任务。

## 追加：2026-12-26 凌晨 · 深度模式与公开链接实测 + URL 片段修复

- 发现并修复：搜索接口返回的 URL 带引用片段（`...#1`、`...#2`）。`web_answer.pages()` 原先原样保留，导致深度模式（`Plan(..., deep=True)`）用带 `#` 的 URL 直接抓取时被 `safe_url(direct=True)` 拒绝（`web_fetch` 一直为 0），同一文章的多个片段也无法去重。现 `pages()` 去掉 `#<数字>` 结尾片段；`test_research.py` 新增 `test_pages_strip_search_citation_fragments`。
- `web_lookup_live.py` 新增 `--deep` 与 `--link <公开 https URL>`，输出增加 `mode/deep`；只打印计数。
- 真实联网实测（同一生产 `web_answer.lookup`，消耗少量额度）：
  - 深度模式：`国家文物局 长城 总长度` → answered，`web_search=1`、**`web_fetch=1`**（修复前为 0）；`长城有多长` 也 answered。
  - 公开链接读取：`https://api-docs.deepseek.com/zh-cn/news/news1226/` → answered（`web_fetch=1`、`web_search=0`）；`https://www.gov.cn/zhengce/`、`https://www.gov.cn/` 读取到内容但摘要校验为 unknown（如实弃答）。
- 仍未做：真实多来源矛盾/过期网页的专项实测；深度模式仍最多扩展 2 篇；没有把实时冒烟接维护页或定时任务。
