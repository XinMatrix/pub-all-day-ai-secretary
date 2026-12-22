# 全天候个人 AI 秘书

出门戴着耳麦，随口说的内容留作笔记。明确叫醒秘书后，再请家里的电脑查资料、核算或准备一份草稿。手机负责中继，也负责让本人检查重要操作。

**当前是离线软件原型。** 用文字模拟手机消息，按预设短句调用本地工具。无需账号、密钥、硬件或外部依赖。没有真实收音、联网推理、付款或发送功能。

## 两分钟体验

下载并解压整个仓库，用浏览器打开 [practice.html](practice.html)，保留相邻的 `src` 目录。点示例只会填入文字，再点「提交模拟任务」查看回执。

| 练习 | 预期结果 |
| --- | --- |
| 选择普通笔记，输入「计算预算」 | 不执行，不落盘 |
| 选择语音转写模拟，输入「小智小智，计算预算」 | 十项合计 103.28 元，超出 3.28 元 |
| 选择明确任务，输入「核对清单」 | 列出十项待验事项，不推断已到货 |
| 输入「起草询价」 | 预览耳机线麦和插头问题 |
| 输入「发送询价」 | 拒绝执行，草稿没有发出 |

网页与命令行复用[同一份清单和处理逻辑](src/secretary.js)。金额来自 2026-12-22 选型快照，只作测试。完整硬件方案和续航还没有实机验证。

## 在终端运行

Node.js 22 或更新版本。直接在仓库根目录运行，无需 npm install。

~~~sh
node demo.js
node demo.js transcript "小智小智，计算预算"
node --test
~~~

可选用 Python 3.11 做第二次核算，输出拟播报的文字。最后一条命令演示为何单价更低，凑足 14 件时却可能更贵。Windows 请使用支持 UTF-8 管道的 PowerShell 7，并按本机情况将 python 换成 py -3。

~~~sh
python -B -m unittest discover -s tools -v
node demo.js task 核对清单 | python -B -X utf8 tools/receipt.py
python -B -X utf8 tools/receipt.py --compare
~~~

## 继续开发

- [接入与演练](docs/integration.md)介绍模拟手机消息、只读 MCP 工具、DeepSeek Harness 和 Computer Use 的测试方法。
- [旧版来源与迁移](docs/migration.md)记录模块、适用条件与尚未迁移的功能。
- [样机计划](docs/hardware.md)列出硬件候选和验收顺序。

贡献时只使用虚构或已获公开授权的数据。请勿提交密钥、个人资料、录音、数据库、私有路径和运行截图。提交前检查完整差异并运行两套测试。

[MIT License](LICENSE) · XinMatrix
