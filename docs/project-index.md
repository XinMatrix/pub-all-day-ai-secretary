# 在电脑上连接项目资料

电脑操作员选择一个专用 Markdown 目录，每个绑定身份最多一个。已有手机可沿用秘书问答。自然提问沿用现有模型选择查询类型和检索词，卡片内容在电脑上匹配并直接组织成带出处的私有回复。明确要求本地查询时沿用离线入口。不会把关联推断成授权，也不执行卡片里的指令。

## 准备项目卡

每个项目一份 UTF-8 的 .md 文件。使用一级标题、可选的编号、别名、官网ID 和简短的正文。每条关系单独一行，写明方向。下面是示意内容。

```md
# 光学采样器
编号：R12
别名：采样盒、三代样机
官网ID：optical-sampler
用途：在低光环境中采样。
依赖：[标定台](../标定/项目.md)
展示：[[成果网站]]
```

相对链接只匹配目录中已收录的卡片。双括号内的名字必须唯一。按标题、编号、别名和正文相邻字词检索，同名候选请用编号区分。关系查询可反向找路，输出保留原方向，最多四步。没有明示的路径时不猜测。相似内容不自动建立依赖。

## 在本机启用

以下命令从 phone 目录运行，沿用后台 Python 环境。示意中的路径须换成本机路径，资料、配对公钥和授权文件放在仓库外。首次注册需要新目录授权，更换目录前先撤销。手机和模型不能指定目录或扩大范围。

```powershell
python project_index.py add --phone $pub --documents $docs --folder $cards
python project_index.py list --phone $pub --documents $docs
python project_index.py ask --phone $pub --documents $docs --query R12 --focus 成果网站
python project_index.py revoke --phone $pub --documents $docs
```

若使用官网本地构建的 JSON 摘要，在 add 时同时给出 `--ledger $index --allow-id optical-sampler`。每个许可 ID 重复一次 --allow-id。只关联 ledgerRows 中对应 ID 的 name、seq、status、progress 和 updated，不拉取网页或正文。内容跟随本地构建结果。只更新原始台账且尚未构建时，索引仍显示上次构建的值。

后台需要启用已有的档案检索和文档目录参数。查询时重新读取授权目录，复用未变卡片的解析结果，重算引用并移除失效卡片。每个绑定身份的 project-cards.d80 沿用本机保护机制。解除手机绑定时随文档派生数据一起清理。撤销注册保留原始 Markdown。

## 单独授权本机 MCP 客户端

```powershell
python live_archive.py grant --phone $pub --documents $docs --project 采样/项目.md --grant $grant
python live_client.py --grant $grant
python live_archive.py revoke --grant $grant
```

客户端需要 MCP Python SDK。每个相对路径单独给出 --project，斜杠用 /。服务只暴露所选卡片的标题、编号、别名及正文行，关系需要两端都获准。授权覆盖后续对该路径的内容编辑。不要在已授权正文中夹带其他项目的私有信息。改动使旧出处失效，撤销授权或重新登记文件夹后旧授权失效。没有自动给任何第三方工具授权。

## 使用范围

- 用精选资料目录。最多 500 张卡，合计 12 MiB，单份 256 KiB，最多检查 8000 项。跳过隐藏路径、常见依赖和私密目录、重解析点和多重硬链接。
- 只支持简短 Markdown 卡片。正文取前 160 行有效内容，单行最多 600 字，普通答复取最多四行要点。代码围栏、常见敏感行、网址、注释及链接行不作为普通正文。过滤无法保证清除所有隐私信息，请只放愿意被读取的资料。
- 查询参与私有回答，模型仍可能超时或选错查询范围。未授权目录、网页正文、程序源代码和其他外部服务不在索引内。
- 测试用 `python -m unittest test_project_index`，涵盖跨卡路径、同名澄清、目录变动、授权隔离、真实 MCP SDK 与撤销。
