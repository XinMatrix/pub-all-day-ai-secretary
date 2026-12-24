# 80 号桌面样机固件 0.5.0

ESP32-S3 经 BLE 和手机交换数据，手机负责联网。0.3.0 用电脑模拟手机，支持原有测试帧和独立的 [Opus 数据通道](../docs/voice.md)。手机和后台仍为 0.32，尚未接入板端。上电提供 USB 串口和 180 秒 BLE 测试窗口，麦克风、Wi-Fi 和 RGB 默认关闭。音频只使用自己的语音或已获同意的测试语音。

| 入口 | 内容 |
|---|---|
| [接线候选与安全边界](../docs/hardware.md) | 电平、时钟方向、跳线与代焊检查 |
| [运行架构](../docs/architecture.md) | 手机中继边界、固件数据流、尚未实现的链路 |
| [实测与排障](../docs/hardware-log.md) | 版本、工装、现象、验证范围 |
| [board.h](main/board.h) | 原型引脚与音频参数的唯一代码入口 |
| [主机工具](tools/) | 只读备份、首次安装、串口验收、模拟测试 |

## 构建

目标为 ESP32-S3，16 MiB Flash、8 MiB Octal PSRAM。DIO 80 MHz，主频 240 MHz。先确认实际 Flash。其他变体需调整配置。工具、构建目录和大文件放在单独的数据盘。原生方式使用已导出环境的 ESP-IDF 5.5 和 Python 3.12，命令从 firmware 目录执行。

先在仓库外选两个数据目录 CACHE_DIR 和 TOOLS_DIR，运行准备脚本会校验官方摘要。将环境变量 XM80_OPUS_DIR 设为输出的完整源码目录（PowerShell 示例见[语音协议](../docs/voice.md)）。编译保留上游源码包里的 COPYING。使用全新构建目录，避免继承旧固件的配置。

```sh
python tools/prepare_opus.py --cache CACHE_DIR --tools TOOLS_DIR
# Set XM80_OPUS_DIR before continuing.
idf.py -B build03 -D SDKCONFIG=build03/sdkconfig build
python -m pip install -r tools/requirements.txt
python -m unittest discover -s tools -p "test_*.py"
```

建议主机工具使用单独的 Python 虚拟环境，避免替换 SDK 自带的 esptool。也可用 PlatformIO Core 6.2 和仓库内 platformio.ini 运行 `pio run -e voice03`。两条构建路径只选一条。板卡预设名称中的 N8 不代表实物容量，需核对生成的 sdkconfig。仓库保留 sdkconfig.defaults，不提交构建目录、设备数据、Wi-Fi 配置或二进制备份。

## 首次安装与恢复准备

1. 只接主板的 COM USB，断开外部供电与所有外设。用操作系统查看实际串口，下面的 PORT 需要替换。CH340 仅说明 USB 桥接类型，还要核对芯片和启动日志。
2. `python tools/backup.py --port PORT --out PRIVATE_DIRECTORY`。目录必须位于仓库之外。该工具经 ROM 下载模式查询安全状态、容量，两次完整读取 Flash，核对大小、启动镜像头和 SHA-256。可能暂时运行 esptool 的 RAM 辅助程序，不擦写 Flash。备份可能含配网信息，切勿上传。受保护、结果矛盾或备份不一致时停止。
3. 核对同一设备、两份原始镜像和 SHA256SUMS，确认接受替换出厂程序后，才用 `python tools/install.py --port PORT --factory BACKUP_SUBDIR --build BUILD_DIR --replace-factory` 进行首次安装。BACKUP_SUBDIR 是含 SHA256SUMS 的时间戳目录，BUILD_DIR 是原生 ESP-IDF 构建目录。脚本检查镜像、分区、备份、已有启动区，写后校验三个片段。相同批次板卡的启动区可能相同，仍须确认选对设备。这一步写入引导、分区表及应用，不执行整片擦除。不能将单个应用 bin 当作整片镜像。
4. 需要回退时先断开外设，核对同一块板、容量、安全状态和原始镜像摘要，再按[乐鑫工具文档](https://docs.espressif.com/projects/esptool/en/latest/esp32s3/esptool/basic-commands.html)恢复原始全片镜像并回读。全片恢复会覆盖现状。备份校验与恢复实测分开记录。

## 已有 XM80 固件的升级

原生 ESP-IDF 请使用全新的构建目录和 sdkconfig，避免沿用 0.1.0 未开启蓝牙的旧配置。例如 `idf.py -B build03 -D SDKCONFIG=build03/sdkconfig build`。保留上次实装的三段镜像和 flasher_args.json。仅在同一块已备份的板上，保持原先 USB 供电条件运行。

```sh
python tools/update.py --port PORT --factory BACKUP_DIR --current CURRENT_DIR --build BUILD_DIR --deployed NEW_PRIVATE_DIR --update-app
```

工具检查双备份、芯片、分区、原有镜像，再只写入 0x10000 的应用，回读全部三段。NEW_PRIVATE_DIR 必须是仓库外的新目录，使用原引导和分区表配合新应用。仅在回读通过后，将该目录作为下一次 CURRENT_DIR 及 verify_board 的 BUILD_DIR。中断或比对失败先检查实物和实际镜像。

## 测试顺序

[0.5.0 快速提交与故障恢复](../docs/delivery.md)列出长按、满额、局部重试、状态反馈和电平自检。手动提交模式需配套本版本的接收工具。

[手动提交、回声与插话](../docs/turns.md)说明默认无声验收、线控硬件边界及参数调整。

[0.3.0 验收说明](../docs/voice.md)覆盖无声 Opus 双向数据、打断、恢复、定时睡眠及后续独立耳麦测试。

[BLE 双向模拟测试](../docs/ble.md)可独立运行。电脑蓝牙开启后执行 `python tools/ble_test.py --port PORT`，无需音频板、配网或运行手机应用。

扩展验收见 [USB 并发、蓝牙中断和多轮会话](../docs/ble.md#主板扩展验收)。其中 board_soak.py 会通过串口控制线复位主板，运行前先断开外设。

完整单板验收执行 `python tools/verify_board.py --port PORT --build BUILD_DIR --private PRIVATE_DIRECTORY`。临时目录须已存在并位于仓库外，读取范围中可能包含设备私有数据。脚本比对三个实际写入区域，测试异常命令与 60 次应答，复位后自动运行 selftest。不会写 Flash。

每次只用一个串口客户端。USB 转串口控制线有可能令设备重启。主机工具会先确认 VID/PID 与固件的 PONG 回复。直接使用串口终端时选 115200、8N1、换行结尾。主板不回显输入。

| 主机命令末项 | 行为 | 通过依据 |
|---|---|---|
| `selftest` | 读身份、内存，扫描附近 2.4 GHz 网络一次，关闭 Wi-Fi，再读状态 | 正确版本、双核、16/8 MiB、扫描完成且回到空闲。数量为零时需另核环境 |
| `"ble status"`、`"ble on"`、`"ble off"` | 查状态、刷新 180 秒窗口、结束窗口 | 等待状态切换，0 空闲、1 广播、2 已连接 |
| `status` | 查看复位原因和可用堆 | 不应连续重启 |
| `"led 48"` 或 `"led 38"` | 只在已确认像素引脚时用对应项，依次暗红、绿、蓝、熄灭 | 需目视，命令成功仅代表发送完成 |
| `wifi --pc PRIVATE_IPV4` | 在本机交互终端输入测试网 SSID 和口令，板与电脑往返随机 16 字节的十六进制表示 | PC 与板同一可信局域网，UDP 38880 回包完全一致。无需运行正式后台 |
| `probe` | 只向 0x1A 发地址探测 | 收到 ACK 不能证明型号、跳帽或音频通路正确 |
| `level` | 先 probe，左麦采样 3 秒，仅输出统计数据 | 说话和停顿时数值有变化，非全零，观察削波计数 |
| `replay` | 先 probe，收 3 秒，双耳低增益回放，回放时继续统计新输入 | 声音与说话对应、两个阶段各 48,000 个样本，零接收溢出。听感另验 |
| `stop` | 请求停止，释放网络，清除授权窗口 | 音频结束看 END 和 shutdown，报错则断电排查 |

```sh
python tools/bench.py --port PORT selftest
```

**音频部分要等实物核对后再执行。** 首次播放耳机先离耳。直接手打串口命令时，probe 成功只允许 60 秒内单次 level 或 replay。主机脚本会自动执行这次探测。运行时可在同一串口终端输入 stop，脚本遇到中断也会尝试发送 stop。电平、时钟或耳机线序存在疑问就停。

备用 Wi-Fi 测试使用私有 IPv4 和临时测试网络。口令只经本地 USB 串口传入，十六进制编码不提供保密性。不要启用串口录制。只用交互式终端，不把口令作为命令行参数。设备关闭 Wi-Fi 持久化，最长会话 120 秒。程序不自动配网、不监听远程命令、不经网络发送声音。

## 模块边界

- main/main.c 管单行串口命令、状态、超时及互斥。音频工作任务忙时拒绝再次启动。
- main/codec.c 依照 WM8960 九位寄存器协议初始化，先静音，关机尝试依次关闭模拟路径和复位。
- main/audio.c 用一对共享时钟的 I²S 通道，每帧 20 ms。回放数据来自刚采集的用户样本，杜绝把即时麦克风输入直接送耳机。结束后擦除临时片段。
- main/ble_link.c 提供 NimBLE 外设、连接窗口和双向测试帧。关闭窗口会停止广播并断开连接，蓝牙栈仍驻留。
- main/network.c 只做 RAM 配网和一次受限回包。main/led.c 用 RMT 驱动单个已确认的 GRB 像素。
- 后续还需要真机音频长测、回声消除、打断、真实耳麦无线验证、手机端接入和独立电源验证。
