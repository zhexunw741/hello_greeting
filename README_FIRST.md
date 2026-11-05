# Hello Greeting V0.1 运行与代码说明

## 手机适配、部署与受邀体验（P5，2026-10-30：本地工程准备完成，Linux 部署与真人体验未开展）

完整记录见 `docs/P5_ACCEPTANCE.md`，环境见 `docs/P5_ENVIRONMENT.md`，部署见 `docs/P5_DEPLOYMENT.md`，备份见 `docs/P5_BACKUP_RESTORE.md`。

- **已迁移 0014**：业务库已于 2026-10-30 执行 `0014_login_throttle`（只新建登录失败计数表，其他数据不变）。新部署环境须先 `migrate` 再启动。
- **登录尝试限制**：同一账号或同一地址 15 分钟内失败 10 次后返回 429，窗口结束自动恢复；在 Django admin 的“登录失败计数”里删除记录可提前解除。
- **健康检查**：`/healthz/` 只返回 `ok` 或 `unavailable`。
- **测试站**：环境变量 `HG_TEST_SITE=true` 时全站顶部显示测试环境说明；`manage.py seed_test_site --pets 100 --accounts-file <路径>` 只在测试站生成带“【测试】”的合成宠物和测试账号，业务站会拒绝。
- **备份与恢复**：改用 `python -m ops.backup --out-root <目录>`、`python -m ops.restore ...`、`python -m ops.prune ...`（默认只预览）；Windows 上设置 `MYSQL_BIN_DIR`。
- **时区**：`TIME_ZONE = "Asia/Seoul"`（2026-11-04 决定，与 Windows 主机及业务库已有时间一致）。
- **局域网测试**：`docs/P5_LAN_TEST.md`（入口、账号文件位置、启停命令、注意事项）。
- **部署**：`DJANGO_HTTPS=false` 只用于本机/局域网 HTTP 检查，含域名时拒绝启动；正式站走 `deploy/nginx.conf`（HTTPS）。

## 基础健康档案与内部 Pet-ID（P4，2026-10-30：业务库已迁移，负责人体验验收通过）

完整记录见 `docs/P4_ACCEPTANCE.md`。

- **已迁移**：业务库已于 2026-10-29 执行 `0010`–`0013`（记录见 `docs/P4_ACCEPTANCE.md`）。新部署环境须先 `migrate` 再启动；备份用 `.stage1-build/p4/rehearse.py`（含 private_media），恢复用 `restore.py`，不要用反向迁移回退。
- **Pet-ID**：每只宠物一个 `HG-` 开头的 10 位随机编号，不含个人信息，不能修改；详情页和后台显示。
- **健康记录**：疫苗、驱虫、绝育、检查；每次修改生成新版本，旧版本保留；核验须由录入者以外的管理员完成，状态分“未知 / 未核验 / 已核验 / 核验未通过 / 核验已撤销、待复核”。“已核验”只说明材料经过核查，不代表健康保证。
- **公开摘要**：详情页与 `/p/<Pet-ID>/health/` 只显示事件类型、日期、来源类别、机构名、状态与版本号。旧的“疫苗/绝育”勾选项标为“旧资料（来源未知、未核验）”。
- **私有附件**：存放在 `private_media/`（可用环境变量 `PRIVATE_MEDIA_ROOT` 改位置，不能放在 `media/` 内），只能经权限检查的下载地址读取；申请人仅在申请已通过、记录已核验且管理员确认已遮盖个人信息并开放后才能下载。新增依赖 `pypdf>=6,<7`。
- **巡检**：`python -B -X utf8 manage.py audit_health_files` 只读列出孤儿文件和到期复核附件；加 `--execute` 才删除孤儿文件。

## 匹配规则第二版 p3.1.0（P3，2026-10-29）

“测测你的理想萌宠”改用可解释的第二版规则，完整验收记录见 `docs/P3_ACCEPTANCE.md`。本轮不涉及 P4 健康档案、部署、支付、小程序、医院、物流或 AI，也没有模型字段改动或迁移。

- **问卷四项**：类型（必填，猫咪/狗狗）、性格偏好（可暂不填写：安静/活泼）、养宠经验、每天可投入的照护时间。后两项**仅用于自查，不计入适配分**，因为现有宠物资料没有对应的需求字段；页面说明一次，不据此推断宠物需要多少照护。
- **先过滤再评分**：只有上架中且类型一致的宠物进入结果，不再用另一种类型的低分宠物凑数；已下架、已预留、已领养都不推荐。
- **计分**：类型符合 60，性格与偏好一致再加 40（满分 100）；性格不一致或资料不足时为 60。没选性格时只评估类型，换算为 100，同时显示“仅评估类型，未评估性格偏好”。疫苗、绝育不再加分。
- **性格识别**：只有完全等于“安静”或“活泼”的标签才评估；“不安静”“非常安静”“亲人、温顺”都不推断，同时含两者按“待确认”处理。资料不足时卡片显示“资料不足：性格”。
- **已知条件 X/Y**：已知维度数 / 本次启用维度数。排序为分数 → 已知条件 → 编号，同一输入结果固定。
- **新旧规则**：旧 `calculate_match`（基础 40 + 类型 30 + 性格子串 20 + 疫苗/绝育各 5）原样保留作对照，页面只调用 `calculate_match_v2`。规则适配分不等于领养成功率，也不是健康承诺。
- **页面**：每页 20 条，翻页保留四项问卷，“重新填写”回到空白问卷；演示资料和购买展示仍只能浏览，不能提交实际申请。规则版本号只放在结果区的 `data-rule-version` 属性中，不能由地址参数改写。
- **复验**：`python -B -X utf8 manage.py test pet.test_matching_p3 --settings=hello_greeting.test_settings --verbosity=2`（46 项，含 R01–R24），以及完整 MySQL 回归 `python -B -X utf8 manage.py test --settings=hello_greeting.mysql_test_settings --verbosity=1`（本轮 144 项通过）。浏览器自检使用上一级 `.stage1-build/p3/` 的隔离 SQLite 预览配置（launch 配置名 `p3-preview`，端口 8020），验收后预览库已删除。业务库仍为 20 只上架宠物、2 个账号（1 个启用的管理员）、0 份申请、0 条反馈。
- **卡片收尾（2026-10-29）**：卡片和详情页的性格标签与规则一样按空白分隔（“温顺 安静”显示为两个标签）；资料卡照片补上 180px 高度上限（4:3 裁剪不变）。
- **待验证**：3–5 人真人小样体验尚未开展。

## 领养申请状态机（P2，2026-10-17）

按计划书“审核通过 ≠ 宠物已交付”，申请状态改为：待审核 → 已通过·待交接 → 交接完成；待审核可拒绝，交接前可取消。

- **宠物状态**：新增 `reserved`（已预留）。通过审核时宠物由“上架中”变为“已预留”，前台列表、匹配不再展示，也不能再申请或上下架；管理员点“交接完成”后才变为“已领养”。交接前取消会把宠物恢复为“上架中”。
- **状态记录**：新增 `ApplicationLog`，每次提交、通过、拒绝、取消、交接完成都记录原状态、新状态、操作人、原因/说明和时间，只追加不删除；Django `/admin/` 的申请详情以只读表格显示。同宠物通过一份申请时，其他待审申请被自动拒绝，记录原因“该宠物已通过其他申请”。
- **规则（services.py 后端校验，不只隐藏按钮）**：审核和交接只限启用的管理员，且不能处理自己的申请；拒绝必须填写原因；管理员代为取消必须填写原因；申请人可在“我的申请”取消自己待审核或待交接的申请（原因选填），他人的申请返回 404；交接完成、未通过、已取消的申请不能再改。所有状态变化都在锁定宠物的同一事务中完成。
- **页面**：“我的申请”显示状态、处理时间和说明（不显示管理员账号），并提供“取消申请”；后台“申请审核”按五种状态分页签，每行可填写说明，待审核可通过/拒绝，待交接可确认交接完成/取消；概览显示已预留与待交接数量。Django `/admin/` 只保留“审核通过”批量操作，拒绝改在后台管理系统填写原因。
- **迁移**：`0009_application_lifecycle` 新增状态选项和记录表；旧版“通过即已领养”的数据中，有通过申请的已领养宠物改为已预留，等待管理员确认交接。迁移前 `pet_pet`、`pet_adoptionapplication`、`django_migrations` 已备份到上一级 `.stage1-build/pet-before-application-lifecycle.sql`；本机业务库已应用，数据仍为 20 只上架宠物、2 个账号、0 份申请。
- **限制**：同一用户对同一宠物仍只能有一份申请记录（数据库唯一约束，MySQL 不支持条件唯一索引），取消后不能对同一只宠物重新申请。
- **验证**：SQLite 与 MySQL 各 98 项测试通过（新增 19 项状态机、权限、页面和数据迁移测试，均先失败后通过）；在隔离 SQLite 预览库中用浏览器走通提交、无原因拒绝被拦截、填写原因拒绝、通过并自动拒绝竞争申请、交接完成、申请人取消后宠物重新上架，375px 无横向溢出、无控制台错误。

## 后台管理系统（2026-10-17）

地址 http://127.0.0.1:8000/manage/ ，与前台共用登录页。只有“管理员”（`is_staff=True` 且账号启用）能进入；未登录跳转登录，普通用户看到 403“你没有后台管理权限”。管理员登录后，前台导航会出现“后台管理”入口。

- **设置管理员**：先在前台注册账号，再在项目目录运行 `python -X utf8 manage.py set_admin 用户名`（加 `--superuser` 设为超级管理员，`--revoke` 取消）。命令不创建账号、不改密码；不能取消唯一一个可用超级管理员。超级管理员也可在“用户管理”里把用户设为/取消管理员。
- **用户管理**：按用户名、姓名、手机号、邮箱搜索，按角色和启用状态筛选；编辑姓名、邮箱、电话、用户名；启用/禁用账号（禁用后无法登录，已登录会话随即失效）；查看该用户的领养申请。普通管理员只能管理普通用户；修改管理员、任免管理员只限超级管理员；不能禁用自己或取消自己的权限。
- **宠物上下架**：新增状态 `offline`（已下架），迁移 `0008_pet_offline_status` 仅修改选项、不改表结构。按状态（上架中/已下架/已领养）、类型、分类和关键字查看；单只或勾选多只批量上架/下架，危险操作二次确认；已领养的宠物不能上下架。下架后首页、发现页、匹配不再展示，详情页对访客返回 404（管理员和已提交申请的用户仍可查看，显示“已下架，暂停申请”），也不能提交或通过新的申请。可在后台新增和编辑宠物（含照片上传，可选择先以下架状态保存）；保存时保留数据库中最新的上下架/领养状态，不会覆盖并发审核的结果。
- **申请审核**：按待审核/通过/未通过查看，通过或拒绝沿用原有 `services.py` 逻辑。
- 概览页汇总用户、宠物上下架、待审申请和反馈。Django 原始后台 `/admin/` 保留，宠物列表也新增“上架/下架选中宠物”操作。
- 验证：SQLite 与 MySQL 各 79 项测试通过（新增 13 项权限、用户管理、上下架、命令测试）；另在隔离的 SQLite 预览库中用临时管理员在浏览器实测概览、批量下架、设为管理员、通过申请和 375px 手机布局。当前业务库的 2 个账号均为普通用户，尚未设置管理员。（2026-10-29 核对：现为 1 个启用的管理员和 1 个普通用户。）

## 分类、品种、价值、成色与页面美化（2026-10-17）

- 新增 `Pet.grade` 成色（品相）字段：赛级 > 血统级 > 宠物级，留空显示“待评估”。迁移 `0007_pet_grade` 只为展示 CSV（`hello_greeting_display20:`）的 20 条演示资料按展示价格给出示意成色（领养及 2000 元以下为宠物级，2000–2999 为血统级，3000 及以上为赛级），详情页标注“示意”；其他记录不改动。迁移前 `pet_pet` 与 `django_migrations` 已备份到上一级 `.stage1-build/pet-before-grade.sql`。
- 发现页改为左侧筛选栏 + 右侧三列卡片：顶部按猫咪/狗狗分类切换（含数量）；筛选支持搜索（名字/品种/性格/地区）、品种（按类型分组并显示数量）、分类（领养/购买）、价值区间（免费领养、2000 元以下、2000–3000 元、3000 元及以上）、成色、性别；排序支持最新、价格升/降、成色、月龄。已选条件以标签显示，可单独移除；选择后自动提交，空条件不写入地址，无脚本时可点“应用筛选”。手机宽度下筛选栏默认收起。
- 首页在宠物列表前新增“按分类逛逛”（猫咪、狗狗、免费领养、赛级成色）和热门品种入口。
- 卡片显示领养/购买角标、成色徽章、品种、月龄·地区·成色、性格标签和价格；详情页资料改为分类、品种、价值、成色、性别·年龄、地区六格。
- JSON 导入支持 `grade`（show/pedigree/pet/空）；CSV 可选 `grade` 列（赛级/血统级/宠物级/留空），现有 `data/pets.csv` 无需修改。后台列表可按成色筛选。
- 验证：SQLite 与 MySQL 各 66 项测试通过（新增 10 项筛选、排序、成色导入测试）；浏览器在 1440px 与 375px 检查首页、发现页、详情页，无横向溢出和控制台错误。

## 页面布局与分页（2026-10-13）

首页、发现页、详情、匹配、注册、登录、申请、我的申请和反馈页已统一为奶油色背景、暖棕边框和一致的表单布局。保留现有 Logo、浅绿色首页标题及右侧竖排匹配入口；桌面宠物卡片四列，平板和手机自适应。首页与发现页每页最多 20 只，当前 20 条资料显示第 1 页，更多资料导入后自动增加页码。

验证：56 项隔离 MySQL 自动化测试、24 项原业务浏览器检查、8 项分页浏览器检查通过；页面在 320～1440px 多个宽度检查无横向溢出。分页实测使用隔离库 43 条可展示资料，首页 20/20/3，筛选后的 41 条为 20/20/1，测试库已清理。现有业务库 20 条宠物资料、1 个用户、0 条申请、0 条反馈及宠物数据指纹保持一致。

本目录实现 PPT 中整套 V0.1：注册登录、宠物分类筛选与详情、萌宠匹配、申请与本人记录、后台审核、反馈评分。代码已直接写入现有项目。PPT 位于上一级 `优化版/Hello_Greeting_开发方案_完整修订版.pptx`，继续作为功能要求参考。

2026-10-13 复验：本地 V0.1 功能验收通过。完整 MySQL 49 项自动化测试、隔离 MySQL 浏览器 24 项检查通过（含真实 15 秒反馈超时恢复）；实际展示库 20 条资料及照片检查通过。修复了注册丢失申请返回地址、后台旧对象覆盖审核状态、素材搜索页被误当成视频播放三个问题。Linux/HTTPS、服务重启及备份恢复尚未在部署环境验证，真实用户体验也未开展，不能据此标记正式上线验收完成。

## Windows 本地启动

使用 Python 3.12、Django 5.2.17、mysqlclient 2.2.8 与 MySQL 8.0.11 或更高版本。MySQL 数据表应使用 InnoDB。驱动统一为 Django 官方后端使用的 mysqlclient，`hello_greeting/__init__.py` 无需安装 PyMySQL 别名。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

已有本地数据库连接已保留在忽略提交的 `.env` 中。新环境编辑 `.env`，填写自己的 DB_USER、DB_PASSWORD、DB_HOST。默认示例使用专用账号 hello_greeting；已有本地账号也可以填写，不要把真实密码提交到版本控制。

`settings.py` 在启动时自动读取 `.env`，所以命令行、PyCharm、WSGI 和 ASGI 使用相同配置。已设置的进程环境变量优先，不会被本地文件覆盖。环境文件支持 `KEY=VALUE`、外层单/双引号和注释，值按原文读取，不执行变量展开或脚本。

先由 MySQL 管理员执行 `sql/create_database.sql` 中的建库语句，按注释建立专用账号，账号的 Host 要与 `.env` 对应。然后在项目目录执行：

```powershell
.\scripts\dev.ps1 check
.\scripts\dev.ps1 showmigrations pet
.\scripts\dev.ps1 migrate
.\scripts\dev.ps1 createsuperuser
.\scripts\dev.ps1 runserver
```

也可以直接运行 `python manage.py check`、`python manage.py migrate` 和 `python manage.py runserver`。PowerShell 包装脚本会优先使用项目的 `.venv` 解释器。

访问 http://127.0.0.1:8000/ 和 `/admin/`。先在后台创建猫/狗数据并上传图片，再检查列表、详情、匹配、申请、反馈。已有 `0001_initial.py` 保留，`0002_*.py` 是后续字段与关联修正，已存在的库应执行 migrate，不要删除数据或改写已应用的首次迁移。若已有宠物年龄为负，应先修正数据再迁移至非负字段。

需要练习数据时，可在迁移后运行 `python manage.py seed_demo_pets`。命令只添加五只名称以“示例·”开头的宠物，重复运行不会覆盖已有资料和审核状态，不创建账号或密码。

## 完整操作流程

1. 在后台添加宠物及图片。普通用户可以浏览列表，按类型和性别筛选，查看照片、性格、健康信息和领养状态。
2. 点击“测测你的理想萌宠”并填写偏好，结果只列出上架且类型一致的宠物，显示规则适配分、已知条件和原因，可进入详情；符合条件的领养资料再走申请流程。问卷会保留选择，非法输入在表单附近显示错误。
3. 未登录申请会跳转登录，也可切换到注册；验证失败保留返回地址，登录/注册成功后返回申请页。返回地址仅允许本站，避免跳转到外部网站。提交有效理由后显示成功提示，重复申请进入本人已有记录。
4. 管理员在后台审核。通过一份申请时宠物变为“已预留”，并拒绝其他待审申请；线下交接后点“交接完成”，宠物才变为“已领养”。用户在“我的申请”和详情页查看结果。
5. 登录用户提交反馈。前端显示字段错误和网络错误，成功后清空输入，请求完成后恢复按钮。

## 请求与代码对应

首页直接使用 `templates/home.html` 和 `static/css/home.css`，须通过 Django 地址访问。2026-10-29 暖色重设计（第二版，记录见 `docs/UI_REFRESH_ACCEPTANCE.md`，待负责人在网站上视觉复核）：杏色首屏与导航连成一体，左侧为深焦糖色手写体 “hello greeting”（本地 Greeting Display 字体）、标题“每一只，都在等你说一声你好”、用途说明、“浏览全部 N 只”和“测测你的理想萌宠”两个按钮及分类计数；右侧为 `views._hero_pets()` 选出的三扇拱门形照片窗（猫狗交替、只取照片文件存在的上架宠物）。下方为拱形照片资料卡网格（照片框不超过 180px）与焦糖色匹配引导区。全站配色变量在 `static/css/site.css` 顶部。Logo 使用用户提供的原图，保存在 `static/images/greeting-logo.png`。

首页与其他页面共用 `base.html` 导航，当前页为焦糖色胶囊，账号入口合并为“注册/登录”（白色胶囊），“测测你的理想萌宠”在导航和首屏都有入口（原竖排窄条、装饰圆块、大分类卡和热门品种条已移除，品种筛选仍在发现页）。

首页 `pet-grid` 已接通数据库，显示照片、姓名、类型、品种、性别、年龄、地区、性格和领养/购买分类。购买资料显示价格，演示资料明确标记。首页、发现页和匹配结果共用 `pet_card.html`，采用暖棕细边框、内嵌照片和紧凑资料行；照片按 4:3 比例裁剪，高度不超过 180px（2026-10-29 补上该上限，此前样式并无这条限制），较长的性格在卡片中显示两行，完整资料仍在详情中。`views.home` 向 `home.html` 传入 `pets`（Django Page），按 `status="available"` 筛选、`-create_time, -pk` 稳定排序。首页和发现页均每页最多 20 只，底部 `pagination.html` 提供上一页、页码、下一页和总数。翻页保留筛选，重新筛选从第 1 页开始；非数字页码回第 1 页，超出范围的数字页码回最后一页；空结果和只有一页时仍显示分页，不能使用的按钮禁用。宠物列表保留猫狗类型和性别筛选，并可筛选领养/购买。没有结果时显示提示，缺图或文件丢失时显示“暂无照片”，图片资源损坏或请求失败时由公共脚本显示占位。详情页展示简介、资料来源及演示评分/评价；实际领养申请仅适用于非演示、领养分类且 available 的宠物。

| 页面或操作 | 路由名 | 实现与数据 |
| --- | --- | --- |
| 首页 `/` | pet:home | views.home 查询 available 宠物，home.html 循环 pets |
| 注册/登录/退出 | pet:register / login / logout | RegisterForm、Django auth views、Userinfo；退出使用 POST + CSRF |
| 列表 `/pets/` | pet:pet_list | 按 available、猫狗类型、性别、领养/购买分类筛选 |
| 详情 `/pets/<pk>/` | pet:pet_detail | pk 与视图参数一致，不存在返回 404 |
| 匹配 `/match/` | pet:match | MatchForm 校验四项问卷；视图过滤上架且同类型的宠物，matching.calculate_match_v2 返回分数、原因、缺失、覆盖度和规则版本，sort_key 排序，每页 20 条 |
| 申请 `/adopt/<pet_id>/` | pet:adoption_apply | 校验表单，事务锁定宠物，同用户同宠物唯一，写入提交记录 |
| 我的申请 `/my/applications/` | pet:my_applications | 只查询会话用户，显示处理时间与说明，使用 my_applications.html |
| 取消申请 `/my/applications/<pk>/cancel/` | pet:application_cancel | 仅 POST；只能取消本人待审核/待交接的申请 |
| 反馈 `/feedback/` | pet:feedback | GET 页面，POST JSON，保存 Feedback，201/400/401 |
| 后台审核 | `/manage/applications/` | services.py 的通过/拒绝/交接完成/取消，锁定同一 Pet 并写 ApplicationLog |

## 各项配置的作用

- `settings.py`：应用注册、中间件、模板路径、数据库、自定义用户、密码校验、static/media 和生产 HTTPS 设置。
- `.env.example` 与 `environment.py`：本地配置示例和自动加载，不执行环境文件中的代码；`scripts/dev.ps1` 提供 Windows 命令入口。
- `hello_greeting/urls.py`：总路由与 DEBUG 下的 media 服务。static 由 runserver 的 staticfiles 支持，生产用 Nginx。
- `manage.py`、`wsgi.py`、`asgi.py`：分别用于管理命令、同步部署入口、异步部署入口。
- `base.html`：导航、POST 退出、jQuery/site.js，最后渲染 scripts 区块。反馈模板必须自行 load static，才能加载 feedback.js。
- `feedback.js`：拦截提交、携带表单 CSRF、防连续点击、处理 201 与失败、15 秒超时后恢复按钮；401 提示登录，403 提示刷新，400 显示字段错误，成功后清空表单。
- `models.py` / `forms.py`：四个模型，注册、申请、反馈和匹配四种表单；用户和申请状态由服务器确定。gender 已补齐，评分范围在表单和数据库双层约束。
- `services.py` / `admin.py`：通过时设置申请 approved、宠物 reserved，并拒绝其他 pending；交接完成时申请 completed、宠物 adopted；交接前取消释放预留；每次变化写 ApplicationLog。宠物后台保存锁定当前记录，保留最新状态及只读来源字段；申请后台禁用新增和删除，只读详情保存不写回旧状态。
- `matching.py`：页面使用 p3.1.0 第二版规则（先过滤，类型 60、性格 40，疫苗/绝育/经验/照护时间不计分）；旧版“基础 40、类型 30、性格 20、疫苗与绝育各 5”的 `calculate_match` 保留作对照。规则适配分不等于成功概率。
- `site.css` / `home.css`：卡片、照片裁剪、导航和手机宽度样式；`site.js` 处理图片、视频加载失败后的占位。
- `templates/pet_photo.html`：首页、列表、详情和匹配页面共用的照片显示与占位模板。
- `migrations/0001_initial.py`、`0002_*.py`、`0003_pet_import_key.py` 与 `0004_pet_display_csv_fields.py`：初始结构、字段更新、唯一导入编号及 CSV 展示字段，保留迁移历史。
- `test_settings.py` / `pet/tests.py`：在内存 SQLite 中检查真实业务代码；`mysql_test_settings.py` 使用独立随机 MySQL 测试库验证迁移和并发。
- `pet/management/commands/seed_demo_pets.py`：按需导入五只示例宠物，保留已有数据。
- `pet/management/commands/import_pets.py`：读取 JSON/CSV 与本地图片，按稳定编号新增、更新或跳过；提供预检和错误统计。
- `templates/pet_listing.html`：共用的领养/购买分类、价格及演示标记。
- `templates/pet_card.html` / `pagination.html`：统一紧凑资料卡与分页导航；`pet/views.py` 中 `_paginate_pets` 提供每页 20 条及保留 GET 筛选参数的上下文。
- `migrations/0005_pet_video.py`、`0006_alter_pet_video.py`：保留用户新增的视频字段迁移，本机 0001～0006 均已应用；本次修复无需新迁移。

`Pet.video` 可填写现存本地 `/media/...`、`/static/...` 视频路径，或 HTTP/HTTPS 的 `.mp4`、`.webm`、`.ogg`、`.ogv` 文件地址。只有满足这些条件的地址进入播放器；本地文件不存在时显示暂无可播放视频，网络/解码失败时显示失败提示。普通素材页显示为“视频素材来源”链接；地址截断时可回退到原始 CSV 的来源链接，不改动数据库原值。现有 6 条均为素材页，没有实际视频文件，本次不把素材搜索页下载或冒充为宠物视频。

`my_application.html` 保留为旧模板名称的兼容入口，新视图统一使用 `my_applications.html`。Bootstrap 和 jQuery 的第三方分发文件保留原样，页面当前使用自定义 CSS。

## 宠物资料与图片批量导入

实际入口为本目录 `manage.py`。本机已验证的 Python 为 `D:\python解释器\python.exe`（3.12.10），Django 5.2.17，MySQL 8.0.46，数据库 `hello_greeting_db`。`scripts/dev.ps1` 也可运行同样的管理命令。2026-10-07 已备份受影响的 `pet_pet` 和 `django_migrations` 表，并应用 `0003_pet_import_key`；既有记录未删除。备份在上一级 `.stage1-build/pet-before-import-key.sql`，不是源码副本或 ZIP。

同日按用户最新要求接入 `hello_greeting_pet_display_20_with_image_sources.csv`，应用 `0004_pet_display_csv_fields`。迁移前受影响表备份在 `.stage1-build/pet-before-display-csv.sql`（相对于上一级目录）。原始 CSV 已原样存入本项目 `data/pets.csv`，20 张素材照片在 `data/pet_images/`，导入后的网页照片在 `media/pets/`。无需再把 CSV 转成 JSON。

在本项目目录运行以下命令即可复用本次数据源，来源前缀必须保持不变：

```powershell
Set-Location 'D:\Hello_Greeting\hello_greeting_starter'  # 2026-10-29：项目已从桌面迁到 D 盘
python -X utf8 manage.py import_pets --file '.\data\pets.csv' --source-prefix hello_greeting_display20 --images-dir '.\data\pet_images' --dry-run
python -X utf8 manage.py import_pets --file '.\data\pets.csv' --source-prefix hello_greeting_display20 --images-dir '.\data\pet_images'
python -X utf8 manage.py runserver 127.0.0.1:8000
```

本次实际首次导入新增 20 / 更新 0 / 跳过 0 / 失败 0；再次导入新增 0 / 更新 0 / 跳过 20 / 失败 0。业务库从 0 变为 20 条，媒体文件从 0 变为 20 张，重复执行没有增加。10 只猫、10 只狗，8 条领养、12 条购买，全部保留 `is_demo=TRUE`。20 张照片在本地浏览器均 HTTP 200 且解码成功。

| CSV 原始列 | 模型字段/处理 |
| --- | --- |
| `id` | `import_key=hello_greeting_display20:<id>`，与数据库主键独立 |
| `species`、`sex` | `pet_type` 的 cat/dog；公→male、母→female、未知→unknown |
| `age_months` | `age_months` 原值保存，页面显示“14个月”等，不取整换算为岁 |
| `listing_type` | 领养→adoption、购买→purchase；与上下架/审核状态独立 |
| `price`、`region`、`description` | 展示价格（元）、地区、简介；简介不会写入健康字段 |
| `personality_tags` | 按 `\|` 分隔并显示为顿号连接的性格 |
| `is_demo` | 演示标记；演示资料可浏览和匹配，不接受实际领养申请或购买 |
| `download_filename` | 配合 `--images-dir` 读取本地原图并存入 ImageField；同图重复导入复用原文件 |
| `image`、`image_source`、平台及其他所有原始列 | 原样保存在 `source_data`，后台只读；`image` 的 static 路径不会作为不存在的图片地址输出 |
| `rating`、`reviews` | 原样保存在 `source_data`，仅对演示资料显示“演示评分与评价”，不作为平台真实反馈 |
| `video`、`video_source` | 保留原始路径与来源；本次无视频文件或视频播放器 |

CSV 必须提供 `--source-prefix`，支持 UTF-8 BOM、引号和逗号转义；重复 id、非法月龄/金额/分类、重复表头或未知列会报错。没有提供 `--images-dir` 时明确提示仅导入资料，原图保持不变；指定目录后，提供的图片文件缺失或损坏会阻止整批导入。CSV 未提供健康情况，新记录的疫苗/绝育保存为 NULL，显示“待补充”；更新时不覆盖既有健康字段。

原有 JSON 导入仍可使用，字段约定如下：

| JSON 输入 | 实际字段或处理 | 约定 |
| --- | --- | --- |
| `import_key` | `pet.models.Pet.import_key`，可空且唯一的 CharField(128) | 每条导入资料必填，使用小写来源编号，如 `shelter_a:cat001` 或 `hg_demo_cat_001`；只含小写字母、数字和分隔符 `._:/-`，同一宠物后续保持不变。既有非导入记录保留 NULL |
| `name` | `Pet.name`，最长 32 字符 | 新增必填；不同宠物可同名，不能据此去重 |
| `pet_type` | `Pet.pet_type` | 新增必填，`cat` 猫、`dog` 狗 |
| `breed` | `Pet.breed` | 可选，最长 32 字符 |
| `gender` | `Pet.gender` | `male` 公、`female` 母、`unknown` 未知；新增省略时默认 unknown |
| `age` | `Pet.age` | 单位为岁，0～32767 的整数；0 合法且显示为 0岁，新增省略时沿用模型默认 0 |
| `age_months` | `Pet.age_months` | 可选，单位为月，0～32767；有值时优先按月展示。不得和 age 同时提供；只更新 age 时清除既有月龄 |
| `listing_type`、`price`、`region`、`description` | 对应同名字段 | adoption/purchase；非负金额；地区最长 64 字符；简介最长 2000 字符 |
| `is_demo`、`source_data` | 对应同名字段 | 演示标记为 true/false；来源资料为字符串键值对象，来源链接只允许 HTTP/HTTPS |
| `personality` | `Pet.personality` | 可选，最长 100 字符 |
| `health_status` | `Pet.health_status` | 可选，最长 200 字符；按真实资料填写 |
| `vaccinated`、`sterilized` | 同名可空 BooleanField | 可选，接收 JSON `true` / `false` / `null`（未知）；JSON 新增省略时沿用模型默认 false，更新省略则保留原值 |
| `image_file` | 校验文件后使用 Django File 和 `Pet.image.save()` 保存到 ImageField | 相对于 `--images-dir` 的文件名，支持 JPG、PNG、WebP、GIF，单图不超过 20 MB。省略、null 或空字符串表示不提供新图，更新时保留原图 |

只更新 JSON 中明确提供的基本资料。`status`、`id`、申请、审核、创建时间等字段不能导入，未知字段报错。新记录使用模型默认 `available`，导入成功后自动进入首页和列表，无额外上架步骤；已领养记录即使更新资料也保持 `adopted`，不重新公开。

将真实 JSON 放在项目 `data/pets.json`，照片放在 `data/pet_images/`，也可指定其他绝对路径。以下仅是结构示例，并未写入业务库；`cat01.jpg` 须替换为实际存在的文件名：

```json
[
  {
    "import_key": "shelter_a:cat001",
    "name": "演示小橘",
    "pet_type": "cat",
    "breed": "中华田园猫",
    "gender": "male",
    "age": 2,
    "personality": "演示资料，待替换",
    "image_file": "cat01.jpg"
  }
]
```

在 PowerShell 中运行（先准备真实资料文件）：

```powershell
Set-Location 'D:\Hello_Greeting\hello_greeting_starter'  # 2026-10-29：项目已从桌面迁到 D 盘
python manage.py import_pets --file '.\data\pets.json' --images-dir '.\data\pet_images' --dry-run
python manage.py import_pets --file '.\data\pets.json' --images-dir '.\data\pet_images'
python manage.py runserver
```

使用另一个新数据库或部署环境时，先执行 `python manage.py migrate`。本机本次迁移已应用。启动后访问 http://127.0.0.1:8000/ 和 http://127.0.0.1:8000/pets/；直接打开 HTML 文件不会查询数据库。

`--dry-run` 只校验并输出计划，不创建数据库记录或媒体文件。任何输入错误会阻止整批执行；实际写入阶段每条记录使用独立事务，单条失败会回滚并清理本条新建且未被引用的文件，成功记录保留，命令以非零状态退出。输出的新增、更新、跳过、失败数量来自本次实际结果，错误包含条目编号。

图片真实文件保存在 `media/pets/`，数据库只记录保存返回的相对名称，浏览器通过 `/media/pets/...` 访问。重复导入会比较文件内容，复用相同的原图；更换图片会保存新文件，旧图不自动删除。没有提供新图时不清空关联。实现沿用 [Django 文件存储接口](https://docs.djangoproject.com/en/5.2/topics/files/)。

2026-10-07 隔离 MySQL 验证：两条演示资料首次导入新增 2，第二次导入跳过 2，修改其中一条后更新 1、跳过 1；宠物数始终为 2，图片始终为 1。浏览器实际验证了图片 HTTP 200 和解码显示、无图/失效/损坏占位、空结果、筛选、详情、登录后申请及五种屏幕宽度。演示图借用项目现有 Logo，仅用于测试，并非真实宠物照片；临时数据库和媒体文件已删除。专项结果见 `验收清单.md`。

用户随后明确以展示 CSV 为准，现已完成上述 20 条资料和照片的实际导入。仍沿用 V0.1 领养流程：购买资料仅展示，演示评分和评价保持演示标签，不引入交易、支付或视频系统。

## 测试

```powershell
python manage.py test pet --settings=hello_greeting.test_settings
python manage.py makemigrations --check --dry-run --settings=hello_greeting.test_settings
node --check static/js/feedback.js
python manage.py test pet --settings=hello_greeting.mysql_test_settings
```

共 49 项测试，MySQL 全部通过。覆盖原有 V0.1、JSON/CSV 导入、防重复、部分更新、月龄单位、状态保留、图片校验、写入失败回滚、缺图展示、分类筛选、购买/演示资料限制，以及注册返回地址、后台保存与审核冲突、视频链接及缺失文件处理。SQLite 会跳过两项并发测试，MySQL 会运行全部测试。

本次完整回归命令为 `python -X utf8 manage.py test --settings=hello_greeting.mysql_test_settings --verbosity=1`。浏览器辅助程序沿用上一级 `.stage1-build/browser-server.py` 和 `browser-check.mjs`；服务器创建随机临时 MySQL 库、独立媒体目录，退出时清理，浏览器结果写入原有 `browser-checks.json`。当前业务库的 20 条宠物、1 个账号、0 份申请和 0 条反馈均未改动。`seed_demo_pets` 仍用于本地练习申请流程，不代表真实待领养资料；实际展示 CSV 的演示标记和申请限制继续保留。

MySQL 测试使用 `test_hello_greeting_` 开头的随机测试库，运行账号需要建库权限，Django 会在结束后删除测试库，业务库不参与测试。不要给测试命令添加 `--keepdb`，否则临时库会保留。Linux 服务、域名和证书仍需在实际部署环境验证。

## Linux 部署

将项目置于 `/srv/hello_greeting`，创建 `.venv` 并安装依赖。Linux 构建 mysqlclient/uWSGI 需要系统 Python 开发头文件、编译器、pkg-config 与 MySQL/MariaDB 客户端开发库，按发行版安装。建立 `hello-greeting` 服务用户和 `www-data` 组，确保应用代码可读、media 可写、Nginx 可读 staticfiles/media。

生产 `.env` 设置 DJANGO_DEBUG=false、独立随机 SECRET_KEY（至少 50 字符）、真实 ALLOWED_HOSTS、HTTPS CSRF_TRUSTED_ORIGINS 和数据库账号。Django 命令与服务均自动读取本地 `.env`，systemd 的 EnvironmentFile 或服务器预设环境变量具有更高优先级。

```bash
cd /srv/hello_greeting
source .venv/bin/activate
python manage.py migrate
python manage.py collectstatic --noinput
python manage.py check --deploy
sudo cp deploy/hello-greeting.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now hello-greeting
sudo cp deploy/nginx.conf /etc/nginx/sites-available/hello-greeting
sudo ln -s /etc/nginx/sites-available/hello-greeting /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl reload nginx
```

先替换 Nginx 示例域名与证书路径，并安装有效证书后再启用。Nginx 覆盖 X-Forwarded-Proto，uWSGI 只监听本机 8001，避免客户端直接伪造 HTTPS 状态。systemd 管理重启与日志：`journalctl -u hello-greeting`。数据库和上传图片分别备份并演练恢复。`SECURE_HSTS_SECONDS=3600` 是初始值，确认 HTTPS 正常后再按实际域名政策提高。
