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
