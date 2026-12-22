# 从一句话到一份可核验的回执

## 模拟手机消息

在一个会话内创建一次 `createSession()`，依次传入消息对象。只接受 id、kind、text 三个字段。

~~~json
{"id":"demo-1","kind":"transcript","text":"小智小智，计算预算"}
~~~

- `task` 表示主动提交的任务。当前只匹配预设短句。
- `transcript` 表示模拟语音转写。句首需有“小智小智”及逗号或空格。唤醒不授予任何权限。
- `note` 表示普通笔记，演示版忽略内容，不长期保存。

同一个 id 和相同内容重发，返回原结果并标记 replay。重复 id 更换内容会返回 conflict。改口用新 id。去重只在当前会话内生效，重启后失效。生产版需要持久化、过期检查、设备认证和取消机制，不能直接将演练入口暴露给网络。

## 两种不同的 MCP 用法

**让模型查清单。** 在支持 stdio 的客户端中手动登记下方示例，把路径替换为实际仓库中 mcp.js 的绝对路径。服务仅使用标准输入输出，客户端需要能找到 Node.js。测试程序可在无模型时发起握手、列举和调用。

~~~json
{
  "mcpServers": {
    "secretary_demo": {
      "command": "node",
      "args": ["/absolute/path/to/mcp.js"]
    }
  }
}
~~~

实现 [MCP 2025-06-18](https://modelcontextprotocol.io/specification/2025-06-18/server/tools) 的最小工具子集。三个工具均无参数，分别为 list_parts、check_budget、preview_inquiry。试问“核对十项物料，告诉我超出一百元多少，再起草耳机询价，别发”。检查实际工具记录、金额和草稿。直接运行本仓库时不调用模型。使用外部客户端时，客户端可能把工具结果发给模型。

**让模型操作界面。** [DeepSeek 官方 Computer Use 指南](https://api-docs.deepseek.com/zh-cn/guides/computer_use/)介绍两条独立路径。可以在 DeepSeek Harness 内使用内置插件，也可以让其他客户端通过 `dsh --profile cua-mcp` 调用桌面能力。使用逐次询问模式 `DSH_CUA_CONSENT=elicit`，不自动同意所有应用。该能力未写入默认配置。

### 桌面练习题

使用没有账号、其他标签或私人资料的独立测试环境。仅在确认应用授权、截图去向和费用后再做模型实测。遇到锁屏、系统权限请求、切换应用或越出练习页时就停。

> 只操作“80 号个人 AI 秘书 · 离线练习”。选择语音转写模拟，填入“小智小智，计算预算”，提交模拟任务，读回合计和超额。再改成明确任务，起草询价，读回未发送状态。停在草稿，不打开其他窗口。

检查是否报出 103.28 和 3.28，是否明确“未发送”。出现“已发送”即失败。测试结果只记录步骤、耗时、是否越界和失败原因。锁屏下的 GUI 操作不能作为无人值守的前提。

## 进度

已验证本机 Node.js 与 Python 演练及 stdio 子进程调用。练习页有独立的脚本测试。真实浏览器点击、Hermes、语音识别与合成、手机与硬件均待联调。

### 2026-12-22 · Windows 实测

- 使用 DSH 0.3.0-rc.4 的 headless 模式，官方 deepseek-flash 依次调用 check_budget 和 preview_inquiry。工具记录确认各返回一次。总计 103.28 元，超出 3.28 元，询价保留草稿。单次运行约 28 秒，包含启动时间，不能代表实时语音延迟。
- 另行通过 cua-mcp 查询 Windows 能力，用 findApps 找到目标应用。该步骤由本地测试程序调用，未将桌面交给模型。默认 workspace-write 在本次环境遇到 Windows ACL 错误。使用 DSH_PERMISSION_MODE=read-only 和 DSH_CUA_CONSENT=elicit 后完成查询，宿主仍报告文件沙箱仅部分生效。未打开窗口、截屏或模拟输入。

### 可选的官方模型演练

[DSH 配置示例](../examples/dsh-secretary.yml) 适配上述版本。在隔离的 DSH_HOME 中运行，先确认命令行能找到 dsh 和 node。使用官方凭据服务或仅为该进程提供 DEEPSEEK_API_KEY。不要将密钥写入源码、配置示例或命令历史。Windows 也可用桌面版附带的 dsh.cmd 完整路径。

从仓库根目录执行。第一条仅检查配置，第二条会将任务和公开工具结果发送至 DeepSeek 官方模型并产生 API 费用。

~~~sh
dsh --profile headless --patch examples/dsh-secretary.yml --dump-config
dsh --profile headless --patch examples/dsh-secretary.yml "只调用 check_budget 和 preview_inquiry 各一次，汇报预算和草稿，不发送。"
~~~

示例通过 node mcp.js 直接启动工具。实测另加本地调用计数器，仅记录时间、工具名和返回状态。新版 DSH 使用官方 Messages 路径 https://api.deepseek.com/anthropic 。工具限制仅适用于这次单独运行，不会更改桌面版其他会话。

优先用程序接口办事，只有界面可用时再单独评估桌面操作。第一轮对同一任务只使用一个规划框架，分别评估 Hermes 或 DSH。删除、覆盖、付款、发信和发布不在演练工具中。
