# 旧版来源与迁移

参考 [XinMatrix / pub-ai-assistant 的固定版本](https://github.com/XinMatrix/pub-ai-assistant/tree/a05471bb200ca7dae6d9e299cf9aba2954505ffb)，MIT，Copyright (c) 2026 XinMatrix。保留[许可声明](../LICENSE)。新仓库只引入可独立核对的文件，不继承原工程历史、数据库或配置。

| 旧版模块 | 当前处理 |
| --- | --- |
| [calculator.py](https://github.com/XinMatrix/pub-ai-assistant/blob/a05471bb200ca7dae6d9e299cf9aba2954505ffb/app/calculator.py) | 原样迁入 tools，十进制复算预算，比较不同包装的单价和总价 |
| [spoken_text.py](https://github.com/XinMatrix/pub-ai-assistant/blob/a05471bb200ca7dae6d9e299cf9aba2954505ffb/app/spoken_text.py) | 原样迁入 tools，保留屏幕信息，将播报内容缩短到完整短句。不能用来替代隐私过滤 |
| mobile_sim.py、feedback.py | 沿用模拟与真实回执分离的思路。新建消息入口，当前不写旧数据库 |
| pc_agent.py、pc_files.py、tool_schema.py | 参考工具参数检查。首轮仅开放三个无参数工具，不读取用户文件，不运行旧规划循环 |
| wake_audio.py、wake_prefix.py、audio.py、asr.py、echo.py | 保留句首唤醒约定。模型、录音和回声处理等待硬件专项验证 |
| interaction.py、time_math.py | 后续验证改口、提醒时间与取消机制，当前没有迁入 |

[receipt.py](../tools/receipt.py) 是新增的衔接示例。它将清单里的每项整数分值交给旧版计算器再次求和，再用旧版短句模块生成文字回执。旧版桌面程序仍可单独使用。
