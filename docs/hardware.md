# 80 号首样计划

目标是有线耳麦连接独立终端，终端通过 BLE 与 Android 手机交换数据，手机经蜂窝网络或 Wi-Fi 中继给家中电脑。来电由手机处理。离线记录、锁屏传输和播报中插话都需要实测。

物料快照和每项待验事项见 [src/secretary.js](../src/secretary.js)。这是软件练习的数据源，不是接线说明或购买建议。

| 分组 | 候选物料 | 快照小计 |
| --- | --- | ---: |
| 主板与音频 | ESP32-S3-N16R8、Mind WM8960、3.5 mm 双耳线麦、线夹、杜邦线 | 79.88 元 |
| 电源 | 单节电池、对插线、充电保护板、升压板、开关 | 23.40 元 |

外壳暂缓，清单未计工具、焊接、绝缘和其他可能的支出。清点只做断电目检，电池保持原保护包装单放。板卡实物版本、极性、充电参数和保护条件尚未验证。

验收顺序为主板独立测试、音频录放与插话、手机锁屏及重连、单独电源评估，最后再测试整机续航。记录每次的设备版本、输入条件、观察结果和未确认项。待机、持续收音和主动对话分开计时。

## 实机桌面方案 · 0.5.0

[硬件固件与自测](../firmware/README.md) · [线控核对](turns.md) · [Opus 会话](voice.md) · [BLE 测试协议](ble.md) · [硬件实验记录](hardware-log.md) · [系统架构](architecture.md)

首样先用 USB 单电源。ESP32-S3 模组丝印 N16R8，已焊双排针，元件面朝上、天线朝上时右侧端口对应背面 COM，左侧对应 USB。只对这块样机有效。后续板型以丝印和实际走线为准。

### 音频板到货后的候选接线

**先断电核对实物，再决定是否接线。** 表中编号来自 Mind 用户手册里的 16 针接口，不按肉眼左右数针。未确认接口朝向、排针焊接、JP8、供电余量、I²C 上拉与 I²S 数字电平前保持断开。电源不由软件选择。不能把 5 V 信号接入 ESP 的 GPIO。没有万用表时请有工具的人员核验。

| Mind 脚号与名称 | S3 侧 | 方向与用途 |
|---|---|---|
| 1–4 VIN | 暂不指定 | 核实与 JP8 匹配的稳压电源、供电能力和板上配线后再定 |
| 5、6 NC | 不接 | 保留 |
| 7、8 DGND | GND | 信号共地，使用可靠回路 |
| 9 AUD_BCK | GPIO4 | WM8960 输出位时钟 |
| 10 AUD_MCLK | 不接 | 使用模块 24 MHz 晶振 |
| 11 AUD_DACDAT | GPIO6 | S3 送出播放数据 |
| 12 AUD_DACLRC | GPIO5 | WM8960 输出公共帧时钟 |
| 13 AUD_ADCDAT | GPIO7 | S3 接收采样 |
| 14 AUD_ADCLRC | 不接 | 配置为 GPIO，ADC 共用 DACLRC |
| 15 AUD_SDA | GPIO8 | 双向，外部上拉须匹配 3.3 V |
| 16 AUD_SCL | GPIO9 | S3 控制总线时钟，同样核对上拉 |

J2 接四段耳麦。先确认 CTIA 或 OMTP，再按对应版本设 JP1、JP2。JP4 选择 Headset。看见三道绝缘环只能确认四段结构。固件仅使用左 ADC，关闭右输入和扬声器。板上自带时钟运行时禁止另驱 MCLK。用户手册的接口编号、板上实物和程序映射需要三者一致。

2026-12-25 核对了 Mind 官方原理图 `Audio-WM8960-SCH.pdf`（V1.1）：J2 的 6 脚（PJ-342 插座插入检测开关）经 `HP_DETECT`、R5 33K 上拉接 WM8960 7 脚 RINPUT3/JD3，仅用于插头插入检测，不是线控按键；该网络也没有接到 ESP32-S3。P1 未引 AUD_ADCLRC/GPIO1、P2、P3，现有接线下读不到耳机线控键。详见 [线控核对](turns.md#耳机键的接入边界)。

```text
24 MHz → 预分频 /2 → PLL ×8.192 → /4 → /2 → 12.288 MHz SYSCLK
    BCLK = SYSCLK /24             = 512 kHz
    DACLRC = SYSCLK /(3 × 256)    = 16 kHz
    每帧 16 位 × 双槽，每秒 16,000 帧，数据在 ADC、DAC 两线独立传输
```

这是寄存器配置的目标值。短测计时只能发现明显偏差，仍需实测波形和长时间漂移。参阅 [Mind 用户手册第 4、7–9 页](https://www.minstru.com/wp-content/uploads/docs/Audio-WM8960-Manual/zh/Mind-Audio-WM8960%20User%20Manual.pdf)、[Mind 应用手册](https://www.minstru.com/wp-content/uploads/docs/Audio-WM8960-Manual/zh/Mind-Audio-WM8960%20Application%20Manual.pdf)、[WM8960 数据表第 53–61、67 页](https://files.waveshare.com/upload/1/18/WM8960_v4.2.pdf#page=53)和[乐鑫标准 I²S 全双工](https://docs.espressif.com/projects/esp-idf/en/v5.5/esp32s3/api-reference/peripherals/i2s.html#full-duplex)。

### 便携电源的代焊核验单

此阶段搁置。以下为同一批实物的识别记录和条件图，尚无充电板同版原理图。所有焊接都要断电，禁止在电芯上焊接。先用单独的开关和未供电的模块测试，不让电池参与排障。

| 代号 | 对照元件面 | 已读标记与未知项 |
|---|---|---|
| A | 充电板 Type-C 朝左，右侧从上到下 | A1 +、A2 B−、A3 O−。背面标 4.2 V、0.1–0.5 A，实际默认电流与保护电路待核。IN+、IN− 不是电池接口 |
| B | TPS61023 板 1R0 电感下置、孔在右侧，从上到下 | B1 EN、B2 5V、B3 GND、B4 VIN。标称输入 2–5 V、输出 5 V、最大 1 A，散装六针未焊 |
| S | 独立三脚拨动开关 | 两挡分别测通断，以两组共用脚确认 COM。只考虑控制 EN |
| P | PH2.0-2P 线束 | 核实插合面、极性、线径和允许电流。不凭颜色或能插合判断 |

```text
仅在 A 板已证实为共正、B− 为电池负、O− 为保护后输出负时
P 实测正端 ─── A1 (+) ────────── B4 (VIN)
P 实测负端 ─── A2 (B−)    A3 (O−) ── B3 (GND)
B2 (5V) 和 B3 先接测试负载，主板断开

仅在 B1 经适当电阻上拉、开路启动且可安全拉低时
B1 (EN) ── S 公共脚       S 关机脚 ── B3 (GND)
                         S 开机脚留空并绝缘
```

B− 与 O− 禁止短接。EN 直连 VIN 或上拉不明时不要接开关或拉低 EN。按 [TI 芯片手册](https://www.ti.com/lit/ds/symlink/tps61023.pdf#page=9)，芯片关断可隔离输出，模块的实际接法需另测，关机不能隔离电池与充电板。确认电池标签、最大充放电电流、保护、充电参数和极性后，仍须先用限流台源和假负载核对低压、峰值、压降、温升和关断。在 3 V、假设 85% 效率下，5 V / 0.5 A 负载就需约 0.98 A 输入。设计要留余量。禁止同时以 USB 和升压输出给主板供电。首充断负载、在场观察。参阅[电芯约束](https://learn.adafruit.com/li-ion-and-lipoly-batteries/protection-circuitry)和[接头极性](https://learn.adafruit.com/adafruit-microlipo-and-minilipo-battery-chargers/plugging-in)。
