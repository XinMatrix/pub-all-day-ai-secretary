# 0.3.0 · 耳麦板上的 Opus 通道

主板负责采集、编解码、缓冲和 BLE。手机负责中继，手机与电脑后台仍为 0.32，尚未接这套协议。USB 桌测阶段，Windows 工具承担中心设备角色。主板不需要热点、家庭 Wi-Fi 或服务器密钥。参阅[架构](architecture.md)、[实测记录](hardware-log.md)和[接线边界](hardware.md)。

## 可复现构建

使用 [Xiph libopus 1.6.1](https://opus-codec.org/release/stable/2026/01/14/libopus-1_6_1.html) 官方源码。按[上游摘要](https://opus-codec.org/downloads/)核验压缩包。仓库保留[许可](../firmware/components/xm_opus/COPYING)、[准备脚本](../firmware/tools/prepare_opus.py)和[组件配置](../firmware/components/xm_opus/CMakeLists.txt)，不提交依赖源码树和固件二进制。再分发时一并保留上游许可。使用定点代码、单声道、低复杂度，不启用训练模型。主机使用 Python 3.12 的独立环境，ESP-IDF 5.5 另用 SDK 环境。

在 firmware 目录，使用环境变量指向仓库外的缓存和工具根目录。首次运行后，后续构建只需设置 XM80_OPUS_DIR。为避免覆盖本地改动，准备脚本拒绝替换已有源码目录。

```powershell
python tools/prepare_opus.py --cache $env:XM80_CACHE --tools $env:XM80_TOOLS
$env:XM80_OPUS_DIR = Join-Path $env:XM80_TOOLS 'opus-1.6.1'
pio run -e voice03
```

或在导出 ESP-IDF 环境后使用[原生方式与应用升级](../firmware/README.md)。保留既有的单应用分区。OTA 涉及新的分区方案、设备身份、镜像验证、断电恢复及回滚，当前没有通过蓝牙或 Wi-Fi 写入固件的入口。

## 无音频板时复测

只接 COM USB，电脑开启蓝牙。在工具环境中安装 tools/requirements.txt。PORT 换成本机实际端口。脚本不会启用真实麦克风、I²S 或播放。

```sh
python -m unittest discover -s tools
python tools/sleep_test.py --port PORT
python tools/voice_test.py --port PORT
python tools/voice_test.py --port PORT --challenge
python tools/voice_recovery.py --port PORT
```

- 深睡测试要求语音和网络空闲、广播关闭、无 BLE 连接、无待消费的耳麦授权。仅接受本地串口发出固定 5 秒定时睡眠指令，唤醒时重新启动。复核定时器唤醒原因。尚未测量电流，不能据此推算续航。
- 无声模式使用内存数值向量，板上真实 Opus 编码，电脑校验后经独立下行返回压缩包，板上解码，结果不送 DAC。正常轮次为 200 帧。异常轮次主动略过序号 71，110 时中止下行播放，125 时恢复。期间上行保持，旧队列被清空。
- 中断测试在收到 20 帧后取消订阅，原会话停止，断开再连。未授权时观察 0.6 秒无通知，再为新会话分配凭据。旧会话不会自动恢复录音。未覆盖物理远离、手机进程被杀或锁屏。

0.5.0 的手动录音通道另有[快速提交协议](delivery.md)，需要配套更新接收端。以下是原始实时流的约定。

## 协议与中继约定

使用[原测试服务](ble.md)，特征 `80800004-1f3b-489a-99a4-80c612ad73b1` 支持通知和无响应写。要求 ATT MTU 至少 87。每包 84 字节，固定 20 ms 一帧。16 kHz 单声道每帧 320 个有符号 16 位采样，对应 640 字节。Opus VOIP 模式固定 24 kbit/s，60 字节负载，每向总计 4200 字节/秒，未计 BLE 开销。与旧测试通道互斥。

| 偏移 | 长度 | 内容 |
|---|---|---|
| 0 | 1 | 协议号 3 |
| 1 | 1 | 1 上行、2 下行、3 打断、4 授权握手、5 恢复、6 保活、7 结束 |
| 2 | 2 | 小端序号，握手使用独立类型和序号 0。上下行分别计数，下行数据和控制共用递增序号 |
| 4 | 4 | 发送端本地毫秒计数低 32 位，不比较两端绝对时间 |
| 8 | 60 | 加密的 Opus 帧或控制填充 |
| 68 | 16 | 认证标签 |

使用 [AES-GCM](https://cryptography.io/en/latest/hazmat/primitives/aead/) 的主机库与板端 mbedTLS。每轮主机生成随机 256 位密钥，经可信 USB 一次性传给板端，板端返回随机 8 字节前缀。每帧 nonce 由该前缀与头部前四字节拼接，附加认证数据为全头 8 字节。禁止复用密钥或开启串口日志。对称密钥通过 USB 明文传入，桌测信任依赖本地电脑和串口，尚未实现手机长期配对、密钥托管或设备身份认证。项目不保存会话密钥。

板端须在 4 秒内收到有效握手。无有效下行超过 2 秒会终止，因此等待回复时需发保活。下行队列最多 24 帧，累计 8 帧再起播。短缺口最多连续补偿 3 帧，连续缺失或溢出时重新缓冲。收到打断命令时清空软件播放队列、重置解码器、保持采集，恢复命令后重新缓冲。DMA 中已提交的样本可能仍会播放一小段。主动打断与自动识别用户插话须分别验收。接收端处理与发送端实现见 [voice.c](../firmware/main/voice.c) 和 [voice_test.py](../firmware/tools/voice_test.py)。

## 音频板到货后

1. 断电检查实物、跳线、供电和逻辑电平。确认可接线后，先完成本地 probe、level 和 replay，确认耳麦线序、输入来源、时钟和双耳输出。首次播放耳机离耳。
2. 本地测试通过并确认只采集获准的声音后，执行 `python tools/headset_test.py --port PORT --verified-wiring-and-consent`。此命令会启用真实麦克风与输出。只有串口探测、一次性本地授权、订阅和有效握手都完成才启动。停止使用串口 stop，工具退出时也会尝试停止。
3. 电脑仅临时缓存前 150 帧压缩数据，接下来 150 帧期间发回该片段，同时持续接收新帧。再留 40 帧用于排空和核验。未将录音写入磁盘，不登录服务。设备单次实时会话上限 30 秒。主机收到计数后仍需核验实际音量、声音来源、时延、回声和断线行为。

缓冲初值 160 ms 参考了本机上一版最长 125 ms 的通知间隔。该数值不代表端到端延迟。音频板到货前不确定能否在真实时钟下无欠载工作。[0.4.0](turns.md) 已加入回声与插话的原型。真实声学验证、电量读取、长期手机绑定、整机休眠策略和 OTA 仍待完成。
