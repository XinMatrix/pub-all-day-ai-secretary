# 0.23 · 手机操作，电脑自动运行

## 日常使用

Windows 当前用户登录后，后台负责记录、定时检查、执行手机确认的任务，以及接收和识别文件。电脑没有聊天入口，不会自动弹窗或打开浏览器。日常问答仍在手机主页进行。电脑关机、休眠或用户注销时无法即时执行。

- 首次安装或换机，在电脑打开 [本机维护页](http://127.0.0.1:18445/)。安装码只在同一私人局域网可用，有效期一小时，到期可重新生成。使用外出连接时，在维护页生成两分钟有效的连接码，长按手机聆听按钮选择「扫码连接电脑」。只信任自己电脑上的码。已关联手机升级保留设备身份。
- 在手机长按聆听按钮，打开「今天与提醒」。可看简报、启停主动检查、添加提醒、推迟 15 分钟、完成或恢复。显示前 30 条未完成事项与最近 10 条已完成事项。使用电脑本地时间。通知不带姓名、提醒正文或文件内容。点通知后解锁查看。开启系统通知权限才能收到通知。
- 电脑每 30 秒检查一次。在手机打开应用、持续聆听时会主动查询状态。其他时间由 Android 联网任务按约 15 分钟的周期检查，省电、离线、强制停止等都会延迟。只取状态和更新标识，打开「今天与提醒」才加载详情。多次变化合并提示，不能代替准点闹钟。
- 传样本时，长按聆听按钮 → 管理权限 → 通过 Wi-Fi 传到电脑。确认热点，点「连接电脑」，输入两次自己保管的恢复密码。确认后开始计费的云端操作。核对桶名，选择一张 JPG/PNG 和一段 MP4，各不超过 32 MiB，再确认上传。保持页面打开，切网后仅在原热点符合条件时恢复。不要把密码、接收授权或二维码发给他人。
- 仅控制消息走已认证的手机连接。手机加密后直接向 OBS 写入文件，限定确认过的有效、非计费、非 VPN Wi-Fi。电脑自动检查完成标记，校验、识别图片与视频首帧，保留加密结果并回读云端摘要。手机在「今天与提醒」刷新进度，按需查询当前档案中的识别结果。没有在后台扫描相册。

## 为自己的电脑配置

参照 [手机说明](../phone/README.md) 准备 Python、语音依赖、证书、手机安装包和独立工作目录。安装 `phone/requirements-desktop.txt` 依赖。不要向 Git 提交密钥、配置、工作目录或自签安装包。

1. 在仓库根目录执行 `python -B -X utf8 phone/desktop.py D:\SecretaryDemo --example` 初始化虚构档案，不弹窗。使用另一套独立目录存放真实档案。选中哪个档案，待办和本次接收的文件就归入哪个档案。此前已同步的手机资料库继续独立保存。旧窗口仅供开发回归，需显式指定 `--legacy-window`。
2. 在仓库外创建仅本人可改的启动脚本，例如 `D:\SecretaryDemo\start.py`。下面的最小示例只用于可信、隔离的家庭局域网，首次自检自动绑定。正式外出使用要同时加上 `--relay` 和自己的 TCP 中转地址，启用首次扫码。仅转发回环地址上的 18446 端口，禁止转发 18445 管理页、18444 安装包或 18443 家庭端口。

```python
import sys
from pathlib import Path

source = Path(r"D:\secretary\phone")
sys.path.insert(0, str(source))
from bridge import main

sys.argv = [str(source / "bridge.py"), r"D:\SecretaryDemo\work",
            "--personal", "--background", "--library-dir", r"D:\SecretaryDemo\example"]
main()
```

3. 按需添加原有的 `--archive-dir`、`--memory-dir`、`--opus-dll`、`--wake-model`、`--key-file`。最小示例不配置语音模型和付费 API。可选 OBS 需要在本地启动脚本中通过 `os.environ` 设置 `SECRETARY_OBS_BUCKET`、`SECRETARY_OBS_ENDPOINT`、`SECRETARY_OBS_CSV`，最后一项是凭据文件路径。只在手机申请接收或恢复待处理批次时读取凭据。优先使用限权账户。每个档案一次一个批次，待接收时可用同一密码重新申请原授权。授权约一小时，电脑用当前 Windows 账户加密暂存批次密码与票据，成功、确认过期或重试失败后覆盖为状态。电脑离线期间须等恢复运行再清理。自管密码须另外保管。
4. 用本机实际路径执行下列 PowerShell 命令。注册仅当前用户登录触发的普通权限任务，不保存登录密码。开启任务后无需保持浏览器或命令行运行。可在维护页停止本次运行，手动启动或下次登录时恢复。移除任务只取消自启。

```powershell
.\phone\register-background.ps1 -Pythonw D:\Python\pythonw.exe -Launcher D:\SecretaryDemo\start.py
$name = 'Secretary80-Background-' + [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
Start-ScheduledTask -TaskName $name
# 取消自启时执行
# .\phone\register-background.ps1 -Remove
```

后台在网络尚未就绪时继续运行，并重试绑定预先配置的家庭地址。地址永久变化须按手机说明重新配置。外出通道依赖另外运行的中转客户端。用量与实际账单分开记录，未设置消费上限。
