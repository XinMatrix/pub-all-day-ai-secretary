# S9 · 加密本机快照与恢复演练（本地实验）

2026-12-26 凌晨。对应 23 号清单 S9 的第二步。`phone/archive_recovery.py` 是明文清单/校验演练；`phone/secure_snapshot.py` 在此基础上加了**本机静态加密**：

## 做了什么

- `snapshot(sources, target_dir, version=..., now=...)`：只接受调用方显式给出的文件（不扫描目录）；每个文件用 Windows DPAPI 当前用户保护（`pc_archive.protect`）单独加密为 `blobs/<明文sha256>.s80`；清单本身（文件名、大小、明文 SHA-256、版本、时间）也加密为 `manifest.s80`；只留下很小的明文 `header.json`（格式、版本、条目数、字节数、manifest 密文哈希、`protection=windows-dpapi-current-user`）。写入用临时文件 + fsync + 原子替换；同一目录已有快照则拒绝覆盖。
- `verify(target_dir)`：读取并校验 header、解密 manifest、核对 manifest 密文哈希/条目数/字节数，再逐个解密 blob 并比对明文大小与 SHA-256；任何一项失败都返回 `(False, problems)`，不中途抛异常。
- `restore(target_dir, restore_dir)`：先完整 verify，失败拒绝恢复；恢复目标非空拒绝；逐文件解密校验后原子写入。
- `drill(sources, work_dir)`：创建 → 验证 → 篡改一个密文 → 检测 → 拒绝恢复损坏快照 → 从完好快照恢复并逐字节比对 → 拒绝非空目标 → 检查快照目录内没有源文件明文片段；返回每步结果。
- **测试** `test_secure_snapshot.py` 6 项（用可逆的合成 protect 做逻辑测试 + 真 DPAPI 往返）：manifest 密文不可读且不含文件名、blob 不含明文、篡改/缺块/错密钥被检出、损坏拒绝恢复且完好恢复逐字节一致、非空目标拒绝、drill 各步通过、缺文件/不存在目录处理、真 DPAPI 快照→验证→恢复。

## 边界（重要）

- **不是异机/异地恢复**：DPAPI 当前用户保护绑定这台 Windows 账户与这台机器；换账户/换机/重装系统无法解密。真正的灾难恢复需要独立密钥并另存一份，本模块没有做。
- 不是口令加密格式；不接受、不保存口令；没有密钥轮换。
- 没有接 OBS 上传、没有接真实归档的自动快照/定时任务（可手动调用）；没有快照保留期/轮转。
- 本轮没有对真实资料做快照，只用合成文件验证（包括真 DPAPI）。

## 追加：2026-12-26 凌晨 · 可移植口令加密快照（S9 第三步）

`secure_snapshot.py` 的 DPAPI 只能在本机本账户解密；为「异机/异地恢复」补了 `phone/portable_snapshot.py`：

- 单个可复制文件（`SECRETARY-PORTABLE/1` 文本头 + 二进制密文），口令经 **scrypt**（N=16384, r=8, p=1，随机 16 字节 salt）派生 256 位密钥，**AES-256-GCM** 加密整个清单+文件内容（随机 12 字节 nonce）；文本头（KDF 参数、salt、nonce、文件数、字节数）作为 AAD 一并认证，改任何一项都会解密失败。
- `create(files, out, password)` 只接受显式文件（拒绝重名、目录扫描、超过 5000 文件/64 MiB）；`load/verify` 校验口令、文件数/字节数/每个文件 SHA-256；`restore` 拒绝非空目标；`drill` 覆盖创建→验证→错口令拒绝→篡改检测→损坏拒绝恢复→恢复逐字节一致→非空拒绝→密文无明文。
- **口令不落盘**（不写文件、不进日志；CLI 用 `getpass` 隐藏输入，创建时二次确认）；口令丢失无法恢复。没有做密钥轮换/多用户/硬件密钥。
- 测试：`test_portable_snapshot.py` 5 项（加密/验证、错口令与篡改/改 KDF 头拒绝、恢复与非空拒绝、已存在输出/坏输入/重名、完整 drill）。全部通过。
- 仍未做：没有对真实归档创建可移植快照（避免把含真实资料的口令密文写到未规划的位置）；没有接 OBS 或自动备份；没有异机恢复的真实演练（只验证了单文件可复制、格式自描述）。

## 追加：2026-12-26 凌晨 · 维护页校验最新快照（S9/S15）

- `snapshot_service.verify_snapshot(snapshots_dir, name=None)`：默认选最新快照，逐个解密 blob 并核对明文 SHA-256/大小、清单哈希与条目数；返回 `{ok, problems, name, files, bytes}`（只计数，不含正文）；非法/未知名称、无快照、目录缺失都是 `ok=False` 而不是异常。
- `bridge.py` 新增 `POST /snapshot-verify`（需 `X-Snapshot-Verify: yes`、仅 loopback、忙/未启用 409）；成功时 `ok=true` 记事件「快照校验通过」，否则记「快照校验未通过」。`monitor.html` 新增「校验最新快照」按钮（与创建按钮同样仅在启用且非忙时显示）。
- 真实后台实测：`POST /snapshot-verify` 返回 `{"ok": true, "problems": [], "name": "snap-20261226-033434", "files": 187, "bytes": 5174958}`，事件「快照校验通过」。
- 测试：`test_snapshot_service.py` 5 项（+ 校验最新快照、篡改检出、未知/非法名/空目录/缺失）；`test_snapshot_endpoint.py` 4 项（+ 校验端点、缺 header 不匹配、忙 409）。`test_snapshot_service`+`test_snapshot_endpoint` 9 项通过。
- 仍只有「最新一个」快照校验；没有恢复按钮（恢复仍走 `secure_snapshot.restore`/CLI）；不删除旧快照、无轮转。

## 追加：2026-12-26 凌晨 · 维护页快照轮转（保留最新 N 个，S9/S15）

- `snapshot_service.rotate_snapshots(snapshots_dir, keep=3)`：只扫描 `<Snapshots>` 下直接子目录中含合法 `secretary-secure-snapshot/` 明文头的快照，按名称（=时间）排序，**只删最旧的超量快照目录**；普通目录、散文件、符号链接、其他 owner 数据一律不动；`keep` 只接受 1..50 的 int；返回 `{ok, removed, kept, count}`（无正文）。空/不存在的目录 `ok=false`；无超量时不删。
- `bridge.py` 新增 `POST /snapshot-rotate`（需 `X-Snapshot-Rotate: yes`、loopback、忙/未启用 409；`X-Keep` 可选 1..50，缺省 3，非法 400）；事件「本机快照已轮转 · 保留 N 个」。`monitor.html` 新增「**轮转快照（保留最新 3 个）**」按钮（确认后调用，成功后显示删了几个、保留几个）。
- 测试：`test_snapshot_service.py` 新增 `SnapshotRotateTest` 2 项（5 个快照 keep=3 删最旧 2 个、非快照目录/散文件不动、余下仍校验通过；无超量 noop、keep 校验、缺失/None 目录 `ok=false`）；`test_snapshot_endpoint.py` 新增 1 项（3 个快照 keep=2 删最旧 1 个、缺 header 不匹配、忙 409）。`test_snapshot_service` 7 项、`test_snapshot_endpoint` 5 项通过。
- **真实后台实测（08:01）**：`POST /snapshot` 创建 `snap-20261226-080108`（187 文件 / 5,174,958 字节）；`POST /snapshot-rotate`（X-Keep=3）返回 `{ok:true,removed:[],kept:3,count:3}`；`POST /snapshot-verify` 返回 `ok=true, files:187, bytes:5174958`；事件依次为「本机加密快照已创建」「本机快照已轮转 · 保留 3 个」「快照校验通过」；`Snapshots` 现存 3 个（005741 / 033434 / 080108）。
- 仍未做：自动定时轮转（只有手动按钮）、恢复按钮（仍走 `secure_snapshot.restore`/CLI）、异机演练、可移植快照对真实归档创建。