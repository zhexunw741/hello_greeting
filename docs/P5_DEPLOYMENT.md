# P5 Linux 部署说明

**状态：2026-11-04 已在 Docker 隔离环境（Debian 13 + MySQL 8 容器）按本说明实测安装、迁移、反向代理与恢复，结果见 `P5_LINUX_DOCKER.md`；目标 Linux 主机尚未执行，systemd 相关步骤未验证。** 以下命令是为 Debian/Ubuntu 一类发行版准备的。实测发现应用目录须为 0751（下表已改）。
在目标机器实测前不能视为部署成功。实际执行时逐条记录输出到 `docs/P5_ACCEPTANCE.md`。

## 目录与用户

| 路径 | 用途 | 属主 / 权限 |
| --- | --- | --- |
| `/srv/hello_greeting/` | 代码（从 D 盘原项目复制源码，不复制 Windows 虚拟环境） | root:hello-greeting，**0751**（其他用户只能穿过、不能列目录；Nginx 的 www-data 需要穿过它读 `staticfiles/`、`media/`；代码文件本身 0640） |
| `/srv/hello_greeting/.venv/` | Linux 上新建的虚拟环境 | root，0755 |
| `/srv/hello_greeting/.env` | 环境变量（密钥、数据库密码） | root:hello-greeting，0640 |
| `/srv/hello_greeting/staticfiles/` | `collectstatic` 输出，Nginx 直接提供 | root，0755 |
| `/srv/hello_greeting/media/` | 公开媒体（宠物照片），Nginx 直接提供 | hello-greeting:www-data，0750 |
| `/srv/hello_greeting/private_media/` | 私有健康附件，**Nginx 无任何映射**，只经 Django 权限视图下载 | hello-greeting:hello-greeting，**0700** |
| `/var/backups/hello-greeting/` | 每日完整备份 | root，0700 |

服务用户 `hello-greeting`（无登录 shell）。uWSGI 只监听 `127.0.0.1:8001`；MySQL 只监听本机，不对公网开放。

## 1. 安装（干净环境）

站点时区为 `Asia/Seoul`（Django 自行设定进程时区）。主机也建议设为首尔时间，使 systemd 定时器（03:30）与系统日志一致：
`sudo timedatectl set-timezone Asia/Seoul`。


```bash
sudo apt install python3 python3-venv python3-dev build-essential pkg-config default-libmysqlclient-dev nginx mysql-server
sudo useradd --system --home /srv/hello_greeting --shell /usr/sbin/nologin hello-greeting
sudo python3 -m venv /srv/hello_greeting/.venv
sudo /srv/hello_greeting/.venv/bin/pip install -r /srv/hello_greeting/requirements.txt
```

`mysqlclient` 与 `uwsgi` 在 Linux 上需要编译，缺少开发包时安装会失败，这是预期的检查点，不要删除依赖绕过。
若发行版默认提供的是 MariaDB：Django 5.2 支持 MariaDB 10.5+，`ops/` 会自动去掉 MySQL 专有的导出选项；但 Windows
业务库（MySQL 8.0，`utf8mb4_0900_ai_ci`）的备份**不能直接恢复到 MariaDB**，需要另行转换，迁移业务数据时使用 MySQL 8。

## 2. 数据库（全新隔离库，不是 Windows 业务库）

```sql
CREATE DATABASE hello_greeting_test CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER 'hello_greeting'@'localhost' IDENTIFIED BY '<在服务器上生成的强密码>';
GRANT ALL PRIVILEGES ON hello_greeting_test.* TO 'hello_greeting'@'localhost';
```

## 3. 环境变量 `/srv/hello_greeting/.env`

| 变量 | 受邀测试站（HTTPS） | 本机 HTTP 检查 |
| --- | --- | --- |
| `DJANGO_DEBUG` | `false` | `false` |
| `DJANGO_SECRET_KEY` | 服务器上新生成，≥50 字符 | 同左 |
| `DJANGO_ALLOWED_HOSTS` | `<域名>` | `127.0.0.1,localhost[,局域网IP]` |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | `https://<域名>` | 留空 |
| `DJANGO_HTTPS` | 不设（默认 true） | `false`（含域名时 settings 拒绝启动） |
| `DJANGO_TRUSTED_PROXY_IPS` | `127.0.0.1` | `127.0.0.1` |
| `HG_TEST_SITE` | `true`（显示测试环境说明，允许生成合成资料） | `true` |
| `DB_NAME` / `DB_USER` / `DB_PASSWORD` / `DB_HOST` / `DB_PORT` | 测试库 | 测试库 |
| `PRIVATE_MEDIA_ROOT` | `/srv/hello_greeting/private_media` | 同左 |

## 4. 初始化

```bash
cd /srv/hello_greeting
sudo -u hello-greeting .venv/bin/python manage.py migrate
sudo .venv/bin/python manage.py collectstatic --noinput
sudo -u hello-greeting .venv/bin/python manage.py check --deploy
sudo -u hello-greeting .venv/bin/python manage.py seed_test_site --pets 100 --accounts-file /root/hg-test-accounts.json
```

`check --deploy` 在 HTTPS 模式下的预期结果：只剩 `security.W005`（HSTS 不含子域名）与 `security.W021`（未加入 HSTS
预载）。这两项是有意不开：子域名情况未知，预载是长期承诺，需负责人决定。本机 HTTP 模式会多出 W004/W008/W012/W016，
因为该模式本来就不走 HTTPS，只能用于本机或局域网检查。

## 5. 服务与反向代理

```bash
sudo cp deploy/hello-greeting.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now hello-greeting
# 本机 HTTP 检查（无域名/证书时）：
sudo cp deploy/nginx-local-http.conf /etc/nginx/sites-available/hello-greeting-local
sudo ln -s /etc/nginx/sites-available/hello-greeting-local /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
curl -s http://127.0.0.1:8080/healthz/      # 期望：ok
```

证书就绪后改用 `deploy/nginx.conf`（替换域名与证书路径），同样先 `nginx -t` 再 reload；证书未就绪时不要启用它。

## 6. 上线前必须在真实反向代理上核对（Review Focus 2）

- [ ] `DEBUG=False` 下首页、详情、静态 CSS、宠物照片都能加载（静态由 Nginx 提供）
- [ ] 登录、退出、申请提交成功（CSRF、Cookie 正常；HTTPS 模式下 Cookie 带 Secure）
- [ ] 错误页：不存在的地址显示站内“页面不存在”；停掉 uWSGI 时 Nginx 显示 `static/errors/50x.html`
- [ ] 55 MiB 请求限制：超过时 Nginx 返回 413
- [ ] `/media/../private_media/`、`/private_media/` 均 404；附件只能经权限视图下载
- [ ] 连续 10 次错误登录后返回 429，15 分钟后恢复；伪造 `X-Real-IP` 不能绕过
- [ ] `/healthz/` 返回 `ok`，停掉 MySQL 时返回 503 `unavailable`
- [ ] `systemctl kill hello-greeting` 后 5 秒内自动恢复；主机重启后自动启动

## 日志

uWSGI 与 Django 日志进 systemd 日志（`journalctl -u hello-greeting`）：只有方法、路径、状态码、耗时和错误信息，
不记录表单正文、密码、Cookie 或附件内容。Nginx 访问日志使用默认格式（不含请求体与 Cookie）。
