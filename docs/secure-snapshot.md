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

## 追加：2026-12-26 凌晨 · 维护页可移植口令快照（S9 第三步接线）

- 新增 `phone/portable_service.py`：把 `portable_snapshot.py`（scrypt+AES-256-GCM 单文件）接到维护页。`create_portable(archive_dir, out_dir, password)` 枚举归档文件（要求**基名唯一**、≤2000 个，否则拒绝以免扁平格式丢文件），写 `Portable/portable-YYYYmmdd-HHMMSS.s80x` 后**立即用同一口令验证**，失败删文件；`verify_latest_portable(out_dir, password, name=None)` 只返回 `{ok, problems, name, bytes}`；`portable_status` 只列名字/大小；`remove_portable` 只删匹配 `portable-*.s80x` 的文件。
- `bridge.py`：`--portable-dir` 显式开启；`POST /portable-snapshot`、`POST /portable-verify`（`X-Portable: yes`、loopback、忙/未启用 409、口令缺失/过短 400、口令 4..256）；口令只从请求体读，**不写盘、不进事件、不进 `/state`**；事件「可移植加密快照已创建并验证」「可移植快照校验通过/未通过」。`maintenance.portable={enabled,count,latest,bytes}`。`monitor.html`「可移植口令快照」区：口令输入框 +「创建可移植快照」「校验最新可移植快照」，清空输入框、不保存口令。
- 测试 `test_portable_service.py` 3 项（创建即验证、状态无正文/口令、错口令失败、重名文件唯一、重复基名/空/坏口令拒绝、只删指定可移植文件）；`test_portable_endpoint.py` 4 项（loopback/header/口令校验 400、未启用/忙 409、创建→校验→错口令→`/state` 无口令、重复基名 400 且不留文件）。`test_portable_service`+`test_snapshot_service`+`test_snapshot_endpoint` 15 项、`test_portable_endpoint` 4 项通过。
- **真实后台实测（08:09）**：重启 PID **47112**；`POST /portable-snapshot` 用临时随机口令创建 `portable-20261226-080922.s80x`（187 文件，5,174,958 → 6,927,907 字节），`verified:true`；`/portable-verify` 正确口令 `ok:true`、错误口令 `ok:false`（Wrong password or damaged snapshot，未崩溃）；`/state` 中搜不到口令；事件 3 条正确。**测完已删除该临时可移植快照**（口令未保存，留着无法再用）；用户醒后需自行用记得的口令创建。
- 仍无：可视化恢复按钮（恢复仍走 `portable_snapshot.py` CLI 的 `restore`）、自动轮转/定时、异机真实演练、可移植快照的列表/删除按钮（只有创建/校验；删除走 `remove_portable` API）。

## 追加：2026-12-26 凌晨 · 可移植快照的恢复与删除（维护页，S9）

- `portable_service.py` 新增 `restore_portable(out_dir, password, name=None, restore_dir=None)`：解密**最新**（或指定名）可移植快照到一个**新的** `Portable/restored-YYYYmmdd-HHMMSS[-n]/` 目录（拒绝非空目标）；错口令/损坏时不留半成品目录；返回 `{ok, name, restored, bytes, directory}`（只计数）。`portable_status` 增 `items`（名字/大小，最近 20 个）；`verify_latest_portable` 现在返回解密的 `files`/明文 `bytes`（来自明文头，仍无正文）。
- `bridge.py` 新增 `POST /portable-restore`（口令体读；`restored-*` 目录写在 `--portable-dir` 下，**不会覆盖或替换正在用的归档**；需用户手动决定是否使用）、`POST /portable-remove`（按名字删除可移植文件，不需口令，校验 `portable-*.s80x` 白名单；不删 `restored-*`、不动 DPAPI 快照）。`monitor.html` 增「恢复最新快照到本机私有目录」「删除选中的可移植快照」按钮与快照下拉框。
- 测试：`test_portable_service.py` 4 项（新增恢复往返 187 字节校验/错口令无残留/非空目标拒绝/坏名/重复恢复新目录）；`test_portable_endpoint.py` 5 项（新增恢复→校验→错口令 400 无第二个恢复目录→删除幂等→`/state` 计数）。`test_portable_endpoint` 5 项通过。
- **真实后台实测（08:19）**：重启 PID **32184**；创建 `portable-20261226-081922.s80x`（187 文件/5,174,958 → 6,927,907 字节）→ verify ok → restore 到 `Portable/restored-20261226-081923`（187 文件/5,174,958 字节，与归档字节数一致）→ remove ok；事件依次「可移植加密快照已创建并验证」「可移植快照校验通过」「可移植快照已恢复到本机私有目录」「可移植快照已删除」；**测后已删除临时可移植快照和 restored-* 目录**（口令未保存）。
- 仍未做：没有自动定时创建/轮转/清理 `restored-*`；恢复是「解出到新目录」而不是一键替换归档；没有真实异机演练；没有对可移植快照的密码强度限制（仅 4..256 字符）。

## 追加：2026-12-26 凌晨 · 维护页「恢复最新快照到新目录」（S9，本机 DPAPI）

- `snapshot_service.restore_snapshot(snapshots_dir, restore_root, name=None, archive_dir=None)`：先完整校验（`secure_snapshot.restore` 内 `verify` 失败即拒绝），再把最新（或指定名）DPAPI 快照解密到**新的** `Restores/restored-YYYYmmdd-HHMMSS[-n]/`；**不改动正在用的归档**。快照本身按 basename 扁平存储，但当 `archive_dir` 给出且每个 basename 在现归档中唯一映射时，会把原相对目录（如 `2026-12-22\23\…`、`Daily\…`）重建到恢复目录下（`structured` 计数）；映射不唯一则保留扁平文件名。
- `bridge.py`：新增 `--restore-dir E:\Secretary80-Private\Restores`；`POST /snapshot-restore`（`X-Snapshot-Restore: yes`、仅 loopback、忙/未启用 409、可选 JSON `{name}`）。事件「本机加密快照已恢复到一个新目录」；`maintenance.restores={enabled,count,latest}`（只计 `restored-*` 目录名）；`monitor.html` 新增「**恢复最新快照到新目录**」按钮（仅当 snapshots 与 restores 都启用时显示）。
- 测试：`test_snapshot_service.py` 新增 `SnapshotRestoreTest` 2 项（恢复 2 文件、目录结构重建、归档未变、二次恢复新目录；篡改快照拒绝且不留目录、坏名/缺失/无恢复目录拒绝）；`test_snapshot_endpoint.py` 新增 1 项（端点 200、restored=1、缺 header 不匹配、无恢复目录/忙 409、`/state restores.count=1`）；两文件 15 项通过；JS 语法检查通过。
- **真实后台实测（08:26）**：重启 PID **31876**；`POST /snapshot-restore` 返回 `{"ok":true,"name":"snap-20261226-080108","restored":187,"structured":187,"bytes":5174958,"directory":"restored-20261226-082605"}`；`Restores\restored-20261226-082605` 下 187 个文件/5,174,958 字节、子目录 `2026-12-22…2026-12-25`、`Daily` 正确重建；**逐文件 SHA-256 与现归档 187 个文件全部一致**；`/state maintenance.restores.count=1`。**演练后已删除该恢复出的明文副本**（`restores.count` 回到 0），归档原文未动。
- 仍未做：无一键替换/回滚现归档（只恢复到新目录，由用户决定）、无自动清理 `restored-*`、无定时任务、无真实异机（DPAPI 仅本机本账户；异机需可移植口令快照）。