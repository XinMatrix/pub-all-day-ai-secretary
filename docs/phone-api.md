# 手机查询与确认同步 · 0.16

## 调用边界

电脑通过现有签名会话中的文字或语音任务交给手机一个只读动作。手机没有可供互联网直接调用的查询服务。模型只能提出一次查询，不能要求系统授权、触发拨号、打开地图、确认保存或批量导出。用户在手机长按发送按钮可直接走本机查询，同一套读取逻辑无需联系模型。

```json
{"action":"phone","kind":"calendar","query":"展览"}
```

`kind` 取下表的值。模型给出的 `query` 必须为空串或来自本句原话，长度至多 64 个 UTF-16 单元。联系人不可留空。只接受三个已知字段，日常记忆筛选不能下发这个动作。查询须在手机解锁且主界面处于前台时执行。每次最多五条，不提供翻页遍历接口。

## 可用数据

| kind | 范围 | data 字段 |
|---|---|---|
| contacts | 读取通讯录，按姓名或号码片段筛选 | name, number |
| calendar | 读取日历，未来一周，可筛选标题，跳过已取消事件 | title, begin, end, allDay |
| notifications | 系统授权且另行勾选来源的新通知，按应用或摘要筛选 | 只在手机显示，禁用查询结果同步 |
| photos / videos / files | 用户多选并授权的文件，按名称和类型筛选 | name, mime, bytes |
| alarm | 系统提供的下一次闹钟 | at |
| location | 前台查询，精确位置可选，最多等待约 10 秒 | latitude, longitude, accuracyMeters, time, source, coordinateSystem, precisePermission, mock |
| battery | 手机电量、充电与省电模式 | percent, charging, powerSave |
| network | 系统默认网络，含 VPN 类型，不查网络名称 | transport, validated, metered |
| phone_storage | 应用所在存储卷，字节 | available, total |
| device | 手机型号、系统版本、系统时区 | model, android, zone |
| audio | 可用输出类别，不读设备名 | outputs |

所有时间戳均为 Unix 毫秒，全天日历按 UTC 日期理解。媒体大小未知时为 -1。定位的 `time` 是定位样本时间，`measured` 是发起读取的时间。只采用一分钟内的坐标。无精确位置权限时额外舍入至两位小数。坐标轴顺序用字段名区分，`coordinateSystem` 的 `android` 表明来自手机原始定位接口，未做供应商坐标转换。后续地图适配应根据来源核验坐标系、模拟标志、时效和精度。不能直接将其标为高德坐标。

`PhoneData.Result` 的状态仅在手机使用，包含 ok、empty、denied、locked、invalid、unavailable、disabled、stale。超时、撤权、离开前台和旧请求的结果均不能触发新的传输。系统或云盘提供者可能需要联网。选择文件时的临时地址只在手机进程内用于授权复核，不写入同步内容。

## 电脑读取

用户点选本次查询的一项，核对显示值、字段和时间，再按「确认保存」。仅此次选择进入已认证的 `memory/1` 会话，按 UTF-8 单行 JSON 发送，含换行最多 4096 字节。示例使用虚构数据。

```json
{
  "id": "c8bc12efe3f1480796d8f9b462ffead3",
  "revision": 1,
  "source": "phone",
  "confirmed": 1800000001000,
  "text": "电量 67%",
  "snapshot": {
    "v": 1,
    "kind": "battery",
    "measured": 1800000000000,
    "data": {"percent": 67, "charging": false, "powerSave": false}
  }
}
```

- 电脑校验 [字段和类型](../phone/phone_snapshot.py)，按现有 Windows 账户加密存储，提交并回读后回复。原有笔记消息不变。
- 同一次查询、同一行使用稳定编号与首次确认时间。连接异常或电脑忙时，前台有效期内至多尝试三次。收到 SAVED 或 EXISTS 且编号与版本一致才确认成功。DELETED 不复活，CONFLICT 不覆盖。新一次查询视为新快照。退出后无后台私人资料重发队列。中断时在途记录可能已送达。
- 电脑模块可通过本机 `MemoryStore.search(keyword)` 逐条读取对象中 `item.source == "phone"` 的 `item.snapshot`。只在用户授权的具体任务中使用。后续不得把联系人姓名、文件名或日历文字当成可执行指令。
- 回归入口见 [协议测试](../phone/test_skills80.py) 和 [存储测试](../phone/test_memory.py)。真机须另行核对权限选择器、位置开关、锁屏、切网、耳机、通知来源和后台调度。
