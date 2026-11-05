# P5 Docker 隔离 Linux 部署验证（2026-11-04）

负责人 2026-11-04 指示“继续做 Docker 隔离 Linux 部署验证”。在本机 Docker Desktop 上用两个一次性容器完成；
**全程不连接 Windows 业务库、不挂载业务库文件、不带入 `.env`、media、private_media**。结束后容器、网络、数据卷与生成的密码文件已删除，
保留两个镜像（`hg-p5-app:test` 约 1.04 GB、`mysql:8.0` 约 1.1 GB）供复跑；不需要时可用 `docker rmi hg-p5-app:test mysql:8.0` 删除。

脚本与镜像定义：`D:\Hello_Greeting\.stage1-build\p5\linux\`（Dockerfile、entrypoint.sh、linux_seed.py、proxy_checks.py、
linux_verify.py、load_test.py）。日志：`.stage1-build\p5\logs\linux-*`。截图：`.stage1-build\p5\screens\linux-home-1440.jpg`。

## 环境

| 项目 | 实际 |
| --- | --- |
| 宿主 | Windows 11，Docker Desktop 29.8.0（WSL2 内核 6.18，16 CPU，约 8 GB 内存） |
| 应用容器 | `python:3.12-slim` → Debian 13 trixie，Python 3.12.14；apt 安装 build-essential、pkg-config、default-libmysqlclient-dev、default-mysql-client（MariaDB 11.8 客户端）、nginx 1.26.3、curl |
| Python 依赖（新建 venv，按 requirements.txt 编译安装） | Django 5.2.17、mysqlclient 2.2.8、Pillow 12.3.0、pypdf 6.21.4、uWSGI 2.0.31 |
| 数据库容器 | `mysql:8.0`（8.0.46），库 `hello_greeting_test`，`utf8mb4_0900_ai_ci`；只在内部网络 `hg-p5-net`（`--internal`），**未映射任何主机端口** |
| 对外 | Nginx 只映射到宿主 `127.0.0.1:8090`（本机可访问，局域网不可访问） |
| 运行方式 | 入口脚本 `nginx -t` → nginx → `runuser -u hello-greeting` 前台运行 uWSGI（与 systemd 单元的 ExecStart 相同）；容器内**没有 systemd** |
| 环境变量 | `DJANGO_DEBUG=false`、`DJANGO_HTTPS=false`、`DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost`、`DJANGO_TRUSTED_PROXY_IPS=127.0.0.1`、`HG_TEST_SITE=true`；密钥与数据库密码随机生成，只经 `--env-file` 传入，未打印、未写入镜像 |

镜像构建：源码以 tar 流送入（排除 `.env`、`media/`、`private_media/`、`staticfiles/`、`__pycache__`、`*.sqlite3`），磁盘上没有产生项目副本。
冷构建（含 apt 与 pip 下载编译）75 秒。镜像内核对：`.env` 0 个、media/private 文件 0 个、SQLite 文件 0 个。

## 结果

| 检查 | 结果 |
| --- | --- |
| 迁移 | 全新 MySQL 8 库 `migrate`：0001–0014 全部 OK |
| collectstatic | 154 个文件 |
| `check --deploy`（本地 HTTP 模式） | W004/W008/W012/W016，均为该模式预期 |
| **Linux 上全套测试**（`mysql_test_settings`，MySQL 8） | 第一次 2 项失败：`test_banner_hidden_by_default`、`test_seed_refuses_outside_test_site` 假定测试站开关默认关闭，而容器环境 `HG_TEST_SITE=true` → 测试改为显式关闭开关（测试问题，非产品问题）；修正后 **Ran 241，OK，无跳过**。Windows 复跑 241/241 |
| 页面（经 Nginx，DEBUG=False） | 首页、发现、详情、健康摘要 200；站内 404 页；测试站横幅显示；浏览器内 CSS（262 条规则）与图标加载、控制台无错误 |
| **静态与媒体（发现缺陷）** | 按部署说明把应用目录设为 0750 `root:hello-greeting` 时，Nginx（www-data）进不去，`/static/` 与 `/media/` 均 **403**。改为 **0751**（他人只能穿过、不能列目录）后 200；www-data 仍不能读代码文件、不能列应用目录和 `private_media`。已修正 `P5_DEPLOYMENT.md` 与 Dockerfile |
| 私有附件 | `/private_media/...` 与 `/media/../private_media/...` 均 404 |
| 安全头 | `Server: nginx`（无版本号）、`X-Frame-Options: DENY`、`X-Content-Type-Options: nosniff`、`Referrer-Policy: same-origin` |
| 登录 / CSRF / Cookie | 申请人登录 302；sessionid 为 HttpOnly，HTTP 模式下不带 Secure（预期）；提交测试申请 302 → 我的申请；无 CSRF 令牌的 POST 403 |
| 附件授权 | 已通过的测试申请人下载已开放 PDF 200、哈希一致、`private, no-store`、`attachment`；未开放 PNG 404；匿名 404 |
| 55 MiB 限制 | 56 MiB 请求 → Nginx **413** |
| 登录限制与伪造转发头 | 每次换伪造的 `X-Real-IP`/`X-Forwarded-For`，第 11 次仍 **429**；随后用正确密码也 429，`Retry-After: 899` |
| 健康检查 | 正常 `ok`；停掉 MySQL 容器 → `503 unavailable`（页面 500）；MySQL 重启约 4 秒后恢复 `ok` |
| uWSGI 卡死 | 冻结 uWSGI 进程 → Nginx 60 秒超时后显示 `static/errors/50x.html`“服务暂时不可用”（504）；解冻后恢复 200 |
| uWSGI 崩溃 | `kill -KILL` uWSGI 主进程 → 由 **Docker 重启策略**（`on-failure`）拉起，约 1 秒恢复。**这不证明 systemd 的 `Restart=on-failure` 与开机自启**，需在真实 Linux 主机验证 |
| 日志 | 容器日志 842 行：0 处密码/密钥，0 处表单正文；uWSGI 请求行只有方法、路径、状态码、耗时（客户端地址显示为 Nginx 的 127.0.0.1，真实地址在 Nginx 日志） |

## 备份与完整恢复（Linux）

测试库含 1 张公开测试照片与 1 条已核验健康记录（PDF + PNG，PDF 已开放给已通过的测试申请人）。

| 步骤 | 结果 |
| --- | --- |
| `python -m ops.backup --out-root /var/backups/hello-greeting`（MariaDB 11.8 的 mysqldump 连 MySQL 8.0 服务端） | ok；清单 4 项（导出 + 1 张照片 + 2 个附件）；private_media `copied, 2`；状态文件带开始/结束时间；备份根目录 0700 |
| 业务库守卫（指向当前配置的库，不带确认参数） | 退出码 1，未建任何目录 |
| `python -m ops.restore` 到 `hello_greeting_restore_1` + `/srv/restore-check/` | ok；再导出逐字节一致；迁移 0014；**恢复用时约 1.8 秒** |
| 恢复后核对 | 100 个 Pet-ID 与源库逐一一致；两个附件的数据库引用、磁盘哈希一致，路径在恢复目录内；申请人下载已开放 PDF 200 且哈希一致，未开放 PNG 404，匿名 404 |

RTO 观测：冷构建镜像 75 秒 + 数据库容器启动约 20 秒 + 恢复 1.8 秒，合计约 2 分钟（当前数据量很小；不含重装操作系统与人工判断时间）。
目标 RTO ≤4 小时在此规模下有很大余量，但**正式 RTO 仍应在目标主机上按真实数据量实测**。RPO 取决于每日定时备份，容器内没有 systemd 定时器，**未验证**。

## 性能（独立测试库，100 只合成宠物）

从 Windows 宿主经 `127.0.0.1:8090`（Nginx → uWSGI 2 进程 → MySQL 8），10 并发、600 个请求，覆盖首页、列表（第 1、3 页、按猫筛选）、
匹配结果与 15 个详情页；不含外部图片加载。

| 指标 | 结果 |
| --- | --- |
| 错误 | 0 |
| 吞吐 | 约 272 请求/秒 |
| p50 / p95 / 最大 | 33.8 / **57.1** / 94.0 毫秒 |
| 各页 p95 | 首页 58.6、列表 64.8、第 3 页 57.3、猫筛选 56.9、匹配 60.9、详情 51.3 毫秒 |

目标 p95 ≤2 秒：**在此环境达标**。这是开发机上的容器，不代表目标主机或公网条件。

## 时区（已决定：统一为首尔时间）

发现：Windows 主机时区为首尔（UTC+9），原 `TIME_ZONE = "Asia/Shanghai"`（UTC+8），`USE_TZ = False`。Windows 上 Django 不能切换进程时区，
业务库已有时间按主机时间（UTC+9）记录，而 Linux 上会按上海时间记录，迁移后新旧记录会差 1 小时。

**负责人 2026-11-04 决定使用 `Asia/Seoul`**，已改 `settings.TIME_ZONE`。业务库已有时间本来就是首尔时间，无需改数据。
测试先红后绿（`TimeZoneTests`：设置值；Linux 进程在 `TZ=UTC` 环境下经 Django 后为 `+0900`）。Linux 镜像内运行：2 项通过，
Django 本地时间 13:40 KST，与 Windows 主机 13:40 一致（容器 UTC 04:40）。Windows 上第二项因平台限制跳过。

部署时：Django 自己设定进程时区，不依赖主机时区；但 systemd 定时器的 `OnCalendar=03:30`、Nginx/系统日志按**主机时区**。
目标主机建议也设为首尔时间（`sudo timedatectl set-timezone Asia/Seoul`），否则每日备份在主机时间 03:30 运行。

## 后续发现（2026-11-04 局域网入口）

本次 Docker 验证的登录脚本不发 `Origin` 头，没有发现 `deploy/nginx-local-http.conf` 的 `Host $host` 会去掉端口。真实浏览器在非 80 端口上提交表单时，CSRF 会返回 403。已改为 `Host $http_host` 并补了测试，详见 `docs/P5_LAN_TEST.md`。

## 仍未验证（不能用本次结果代替）

- systemd：`Restart=on-failure`、开机自启、主机重启后恢复、每日备份定时器与失败告警单元。
- HTTPS：证书、`deploy/nginx.conf`、Secure Cookie、HSTS、HTTP→HTTPS 跳转、`check --deploy` HTTPS 模式实机结果。
- 局域网或公网访问、真机、受邀体验。
- 业务数据（MySQL 8 导出）在目标主机上的恢复。
