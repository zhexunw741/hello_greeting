# P5 环境清单（只读核查，2026-10-30）

只记录非敏感信息。未安装、未购买、未开放任何端口或服务。

## 基线（本次重跑）

| 命令 | 结果 |
| --- | --- |
| `python -B -X utf8 manage.py check` | no issues |
| `python -B -X utf8 manage.py makemigrations --check --dry-run` | No changes detected |
| `python -B -X utf8 manage.py test --settings=hello_greeting.mysql_test_settings --verbosity=1` | Found 196，Ran 196，OK，无跳过 |

日志：`D:\Hello_Greeting\.stage1-build\p5\logs\t1-*.log`。

## 当前机器

| 项目 | 实际情况 |
| --- | --- |
| 主机系统 | Windows 11 家庭版 10.0.26100（不是 Linux） |
| Python | 3.12.10（`D:\python解释器\python.exe`） |
| MySQL | 8.0.46 Community，Windows 服务 `MySQL80`，自动启动；监听 `::` 3306（所有地址） |
| 网络 | 当前网络配置文件为“公用”；本机 80/443/8000 无监听 |
| 磁盘可用 | C 57.6 GB，D 55.9 GB |
| SSH 客户端 | 未在 PATH 中找到；无 `~/.ssh/config` |
| WSL | WSL 2，只有 `docker-desktop`（Docker Desktop 内部发行版，不用于部署） |
| Docker Desktop | 已安装并运行，Linux 引擎 29.8.0（amd64，内核 6.18 WSL2，16 CPU，约 8 GB 内存）；本地已有 `python:3.12-slim`（Debian 13 trixie，Python 3.12.14） |
| 其他容器 | 本机还运行其他项目的容器（jarvis-*），与本项目无关，未触碰 |

**结论**：当前工具能访问的 Linux 只有 Docker 容器。没有原生 Linux 主机、虚拟机或远程服务器的访问方式；用户所说“Linux、本地部署”的目标机器尚未确认是哪一台。Docker 容器可以做“干净 Linux 环境安装 + 迁移 + Nginx 反向代理”的验证，但需要下载系统包与 Python 包（需负责人同意），也不等于目标主机部署。

## 三类数据库与目录（严格分开）

| 用途 | 位置 | 端口 | 文件目录 | 能否写测试资料 |
| --- | --- | --- | --- | --- |
| Windows 业务库 | 本机 MySQL `hello_greeting_db` | 3306 | `hello_greeting_starter/media/`、`private_media/`（尚不存在） | **不能**；P4 迁移后只读核对 |
| 自动化测试库 | 本机 MySQL `test_hello_greeting_<随机>`，测试结束自动删除 | 3306 | 临时目录 | 测试运行自动建、删 |
| P5 本地隔离预览库 | SQLite `.stage1-build/p5/preview.sqlite3`（界面回归用，含明确标识的合成资料） | 8060（Django runserver，仅 127.0.0.1） | `.stage1-build/p5/preview_media/`、`preview_private/` | 能，仅合成资料 |
| Linux 本地测试库（待负责人同意） | Docker 容器内 MySQL 8，独立库 | 只映射到 127.0.0.1 | 容器卷 | 能，仅合成资料 |
| 未来受邀测试库 | 待定（目标 Linux 主机上的独立库，不是业务库） | 待定 | 待定 | 能，仅合成资料与受邀者自愿提交 |

## 可完成状态（分别验收）

| 层级 | 当前条件 | 状态 |
| --- | --- | --- |
| 本地工程准备（代码、配置、文档、测试） | 具备 | 本阶段进行 |
| Linux 本地运行（干净环境安装、迁移、反向代理） | 需负责人同意用 Docker 下载依赖，或提供目标 Linux 主机 | 待办 |
| 受邀网络访问 | 无对外入口、无域名信息 | 待办（需负责人提供） |
| HTTPS | 无域名、无证书 | 待办 |
| 真人体验 | 无可访问测试站 | 待办（由负责人组织） |
