# P5 备份与完整恢复

代码在 `ops/`（由 P4 演练脚本整理，Windows 与 Linux 通用）。P4 的 `.stage1-build/p4/` 脚本与证据保留不动。

## 备份内容

每次在 `<备份根目录>/<YYYYMMDD-HHMMSS>/` 生成：

- `<库名>.sql`：`mysqldump --single-transaction`（MySQL 自动加 `--set-gtid-purged=OFF`，MariaDB 不加）
- `media/`、`private_media/`：按当前配置解析的目录完整复制；目录不存在时如实记为 `absent, files 0`
- `SHA256SUMS.txt`：覆盖导出文件与两个目录下的全部文件，生成后立即复核
- `backup-meta.json`：库名、迁移版本、字符集/排序规则、两个目录的状态与文件数

`<备份根目录>/last-backup-status.json` 记录本次运行：开始即写 `running`，结束写 `ok` 或 `failed`（原因已脱敏，不含密码），都带 `started_at` / `finished_at`，经临时文件原子替换。备份失败、配置加载失败或状态文件写不进去，退出码都非 0。监控读取状态文件时应同时核对 `finished_at` 是否为当天。

**备份含账号密码哈希、手机号与健康附件，只能保存在受控目录（0700），不外发。**

## 命令

```bash
python -m ops.backup --out-root /var/backups/hello-greeting
python -m ops.restore <备份目录> --database <目标库> --media-root <空目录> --private-root <空目录>
python -m ops.prune --out-root /var/backups/hello-greeting            # 只列出（dry-run）
python -m ops.prune --out-root /var/backups/hello-greeting --execute  # 负责人确认后才删除
```

MySQL 客户端按 `MYSQL_BIN_DIR` → `PATH` 查找；Windows 上设 `MYSQL_BIN_DIR=C:\Program Files\MySQL\MySQL Server 8.0\bin`。
密码只经 `MYSQL_PWD` 环境变量传给子进程。

恢复的保护：先全量校验清单（缺失、多出、不一致都拒绝）→ 目标目录必须不存在 → 目标库必须不存在或为空 →
恢复当前配置的业务库须同时给 `--replace-database --confirm-business <库名>` → 恢复后核对迁移版本、再导出逐字节比对、
逐个核对附件哈希。**只做原样恢复，从不用反向迁移回退已生成的 Pet-ID 或健康档案。**

## 定时备份（Linux）

`deploy/hello-greeting-backup.service` + `.timer`：每天 03:30 先停网站（停止写入）→ 备份 → 保留策略预览 → 启动网站
（失败或超时 30 分钟也会启动回来）。失败触发 `hello-greeting-backup-failed.service` 写系统日志（`user.err`）。
**通知目标（邮件/群消息）尚未接入**，需负责人提供后再加，不会擅自向他人发送消息。

保留策略（受邀测试期初始建议）：最近 7 天各保留当天最新一份 + 最近 4 周各保留当周最新一份；最新一份永不删除；
清理默认 dry-run。真实资料的保留期限另行确认。

```bash
sudo cp deploy/hello-greeting-backup*.service deploy/hello-greeting-backup.timer /etc/systemd/system/
sudo install -d -m 0700 /var/backups/hello-greeting
sudo systemctl daemon-reload && sudo systemctl enable --now hello-greeting-backup.timer
sudo systemctl start hello-greeting-backup.service   # 立即手动跑一次并检查状态文件
```

## 实测记录

### Windows 本机（2026-10-30，`.stage1-build/p5/ops_rehearsal.py`，证据 `.stage1-build/p5/ops-rehearsal/20261030-174247/evidence/`）

| 步骤 | 结果 |
| --- | --- |
| 业务库备份（只读，`python -m ops.backup`，经 `MYSQL_BIN_DIR`） | ok；清单 21 项；media 20 个；private_media `absent, 0`；迁移 0013 |
| 恢复到一次性库（`python -m ops.restore`） | ok；再导出逐字节一致；**用时约 1.2–1.5 秒**（数据库与 20 张照片） |
| 业务库守卫 | 指向业务库且无确认参数：退出码 1，未建任何目录 |
| 带附件：一次性库 A（迁移 + PDF/PNG 附件）→ 备份 → 恢复到库 B | private_media `copied, 2`；两个附件引用、哈希一致；匿名 404；申请人下载已开放的 PDF 200 且哈希一致，未开放的 PNG 404 |
| 业务库 | 前后只读指纹一致；一次性库已删除，演练目录只留证据（含业务数据的导出已随演练目录删除） |

### Linux

**Docker 隔离环境（2026-11-04）通过**：Debian 13 容器中 `ops.backup`（MariaDB 11.8 客户端连 MySQL 8.0）→ 清单 4 项、private_media `copied, 2` → 业务库守卫退出码 1 → `ops.restore` 到独立库与目录约 1.8 秒、再导出逐字节一致 → 100 个 Pet-ID、附件引用与哈希、授权下载全部一致。详见 `P5_LINUX_DOCKER.md`。目标 Linux 主机与 systemd 定时备份未验证。

## RPO / RTO

| 指标 | 目标 | 当前依据 | 状态 |
| --- | --- | --- | --- |
| RPO（可丢失窗口） | ≤24 小时 | 每日 03:30 备份一次 → 最坏丢失近 24 小时 | 配置已写，**Linux 定时未实测，不能标达标** |
| RTO（恢复时间） | ≤4 小时 | Windows 数据恢复约 1.5 秒；Linux 容器：冷构建 75 秒 + 数据库启动约 20 秒 + 恢复 1.8 秒，约 2 分钟（数据量很小，不含重装系统与人工判断） | 小规模下余量很大；**目标主机按真实数据量实测前不标达标** |
