# P3 匹配体验与可解释规则 验收记录

- 执行日期：2026-10-29（Asia/Seoul）；执行者：Claude（按负责人已批准的 `docs/superpowers/plans/2026-10-29-P3-匹配体验升级-Claude执行方案.md`）
- 规则版本：`p3.1.0`（`pet/matching.py::RULE_VERSION`）
- 环境：Windows 11，Python 3.12.10（`D:\python解释器\python.exe`），Django 5.2.17，mysqlclient 2.2.8，本机 MySQL；浏览器为 Claude 桌面应用内置浏览器
- 源码版本：项目没有 Git 仓库，不编造提交号。按计划第 1.3 节同一规则（`.py/.html/.css/.js`、`requirements.txt`、`.env.example`，排除 `__pycache__`、`vendor`、Bootstrap、`.idea`、`.venv` 和 `.env`；路径按 POSIX 相对路径排序）计算：70 个文件，组合 SHA-256 `788dbea98fde8466470c535740ea2734795870b65228fc2c87f0208f6ae6f815`（2026-10-29 收尾两项之后；收尾前为 `12041559c04317f30b0a1715c107da73707c2c8117917ba98d43cb19d3eb5ff4`。比基线多出新增的 `pet/test_matching_p3.py`）

## 结论

| 层级 | 状态 |
| --- | --- |
| 代码与自动化 | **通过**：MySQL 144 项全部通过（原 98 项 + 新增 46 项，其中 3 项为收尾两项新增），无跳过 |
| 浏览器自检 | **通过**：I01–I08 在隔离 SQLite 预览库中实际操作，见下文 |
| 真人小样体验（3–5 人） | **待验证**：本次没有组织参与者，不填写任何受试者或满意度 |
| 负责人复核 | **功能已由负责人亲自体验，暂无异议**（2026-10-29 交接说明）；P3 技术复核通过 |
| 页面视觉 | 负责人对旧首页排版不满意；首页已于 2026-10-29 重排，见 `docs/UI_REFRESH_ACCEPTANCE.md`，**新布局待负责人视觉复核** |

按计划第 9 节，技术条件已满足、可申请标记“P3 技术验收通过”；真人小样仍单独列为待验证。负责人本人体验不能替代 3–5 人小样体验。

2026-10-29 首页重排之后，MySQL 全套为 147 项（另加 `pet/test_home_ui.py` 3 项），P3 规则、解释、覆盖度、问卷回显与分页参数未改动；匹配页仍显示适配分、自查说明与 `data-rule-version`。

## 规则口径（p3.1.0）

1. 硬过滤：`status != available` → `unavailable`；类型不符或无法确定 → `type_conflict`；被排除项 `score=None`，不进入结果。视图先用 ORM 过滤，规则函数自身仍检查。
2. 计分：类型符合 60；指定性格且唯一可识别标签一致再加 40；性格不一致或资料不足/待确认时总分 60；未指定性格时只启用类型维度，按 60/60 换算为 100，并显示“仅评估类型，未评估性格偏好”。
3. 性格规范化：按顿号、逗号（中英文）、竖线、斜杠和空白分隔，只有**完全等于**“安静”“活泼”的标签可评估；“不安静”“非常安静”“亲人、温顺”不推断；同时含“安静”和“活泼”按待确认处理。
4. 覆盖度 = 已知维度数 / 启用维度数（不按权重）。
5. 排序：分数降序 → 覆盖度降序 → 宠物主键升序。
6. 不计分：疫苗、绝育、养宠经验、每日照护时间。经验与照护时间只回显、写入 `input_snapshot`，页面说明“仅用于自查，暂不计入适配分”。
7. 旧函数 `calculate_match` 原样保留为历史基线，生产视图只调用 `calculate_match_v2`。

## 执行的命令与结果

| 命令 | 结果 |
| --- | --- |
| `python -B -X utf8 manage.py check`（基线 / 最终） | 退出码 0，no issues |
| `python -B -X utf8 manage.py makemigrations --check --dry-run`（基线 / 最终） | 退出码 0，No changes detected；本轮无迁移 |
| `python -B -X utf8 manage.py test --settings=hello_greeting.mysql_test_settings --verbosity=1`（基线） | Found 98，OK，退出码 0 |
| `python -B -X utf8 manage.py test pet.test_matching_p3 --settings=hello_greeting.test_settings`（收尾后） | Ran 46，OK，退出码 0（收尾前 43 项） |
| `python -B -X utf8 manage.py test --settings=hello_greeting.mysql_test_settings --verbosity=1`（收尾后） | Found 144，Ran 144，OK，退出码 0（含 MySQL 并发测试，无跳过；收尾前 141 项） |
| `python -B -X utf8 manage.py test pet --settings=hello_greeting.test_settings`（收尾后） | Ran 144，OK（skipped=2，为 SQLite 不支持的两项并发测试；以 MySQL 结果为准） |

先红后绿的记录：规则测试先因 `ImportError: cannot import name 'RULE_VERSION'` 失败；视图测试先 4 失败 + 5 错误；页面测试先 6 失败。实现后全部通过。页面 GREEN 阶段发现一个真实缺陷：空结果的 Page 为假值，`{% if page_obj %}` 会隐藏空状态，已改为 `{% if paginator %}`。日志保存在上一级 `.stage1-build/p3/`（`t2-red.log`、`t3-red.log`、`t4-red.log`、`final.log` 等）。

### 收尾两项（2026-10-29，负责人要求）

| 项 | 改动 | 先红后绿 |
| --- | --- | --- |
| 卡片性格标签按空白分隔，与规则一致 | `pet/models.py` 的 `Pet.personality_tags` 分隔符由 `[、,，\|/]` 改为 `[、,，\|/\s]+`（与 `pet/matching.py::TAG_SEPARATORS` 相同） | `test_personality_tags_use_same_separators_as_rule`、`test_card_tags_split_on_whitespace_like_the_rule` 先失败（“温顺 安静”显示为一个标签），改后通过 |
| 卡片照片高度上限 180px | `static/css/site.css` 中 `.pet-card .pet-photo-frame` 增加 `max-height:180px`；保持 4:3 裁剪，详情页、申请页照片不受影响 | `test_card_photo_height_capped_at_180px` 先失败，改后通过 |

浏览器复核（隔离 SQLite 预览库，验后已删除）：1440px 匹配页与首页卡片照片最高 180px（原约 214px），390px 匹配页 180px（原 268px），均无横向溢出；“预览猫08”（资料“温顺 安静”）卡片显示“温顺”“安静”两个标签，原因仍为“性格标签为安静，符合偏好”。截图 `11-fix-1440-photo180.jpg`、`12-fix-390-split-tags.jpg`。预览资料无真实照片，测量对象是照片框（含“暂无照片”占位）。

`pet/models.py` 只改这一行，没有模型字段变化，`makemigrations --check` 仍为 No changes detected。收尾前后业务库计数与宠物指纹不变（`db-before-fix.json`、`db-after-fix.json`），无残留测试库。

## R01–R24 规则用例（`pet/test_matching_p3.py::MatchRuleV2Tests`，SimpleTestCase，不落库）

| ID | 测试方法 | 结果 |
| --- | --- | --- |
| R01 | `test_r01_cat_quiet_matches_cat_quiet`：100 分，覆盖 2/2，缺失为空 | 通过 |
| R02 | `test_r02_dog_lively_matches_dog_lively`：100 分，原因为“性格标签为活泼，符合偏好” | 通过 |
| R03 | `test_r03_lively_pet_against_quiet_preference`：60 分，2/2，“与安静偏好未吻合” | 通过 |
| R04 | `test_r04_quiet_pet_against_lively_preference`：60 分，2/2，不误报缺失 | 通过 |
| R05 | `test_r05_empty_personality_is_missing`：60 分，1/2，`missing_fields=["personality"]` | 通过 |
| R06 | `test_r06_none_personality_same_as_empty`：None 与空字符串结果一致，不抛异常 | 通过 |
| R07 | `test_r07_other_tags_do_not_imply_quiet`：“亲人、温顺”不推断安静，60 分，1/2 | 通过 |
| R08 | `test_r08_not_quiet_is_not_substring_match`：“不安静”按资料待确认 | 通过 |
| R09 | `test_r09_both_quiet_and_lively_needs_confirmation`：两种偏好均 60 分，提示“待确认” | 通过 |
| R10 | `test_r10_very_quiet_is_not_standard_tag`：“非常安静”60 分，1/2 | 通过 |
| R11 | `test_r11_separators_and_duplicate_tags`：空格、制表符、英文/中文逗号、顿号、竖线、斜杠、重复标签共 9 例均 100 分 | 通过 |
| R12 | `test_r12_no_personality_preference_known_pet`：100 分，1/1，原因“仅评估类型” | 通过 |
| R13 | `test_r13_no_personality_preference_unknown_pet`：1/1，不虚构性格原因 | 通过 |
| R14 | `test_r14_vaccination_does_not_change_result`：疫苗 True/False/None 结果完全一致 | 通过 |
| R15 | `test_r15_sterilization_does_not_change_result`：绝育 True/False/None 结果完全一致 | 通过 |
| R16 | `test_r16_type_conflict_is_excluded`：狗/空/None/bird 均 `type_conflict`，`score=None` | 通过 |
| R17 | `test_r17_offline_is_excluded`：`unavailable` | 通过 |
| R18 | `test_r18_reserved_is_excluded`：`unavailable`（规则不接收用户，不存在申请人例外） | 通过 |
| R19 | `test_r19_adopted_is_excluded`：`unavailable`，无分数 | 通过 |
| R20 | `test_r20_repeated_calls_are_identical_and_pure`：重复调用完整结果一致，Pet 字段不变 | 通过 |
| R21 | `test_r21_experience_and_care_time_do_not_score`：3×4 组合 × 4 种性格情形，分数/覆盖度/资格不变，快照如实 | 通过 |
| R22 | `test_r22_pet_type_is_required_and_restricted`：空、空白、None、bird、Cat、all 均 ValueError | 通过 |
| R23 | `test_r23_optional_fields_are_enumerated_and_normalized`：非法枚举拒绝；None 归一为空；首尾空白去除 | 通过 |
| R24 | `test_r24_demo_and_purchase_are_browsable_but_not_applicable`：可推荐，`can_apply=False`；SimpleTestCase 下任何数据库访问都会报错 | 通过 |
| 附加 | `test_rule_version_constant`、`test_sort_order_is_score_then_coverage_then_pk` | 通过 |

## 集成与页面测试（`MatchViewV2Tests`、`MatchPageTemplateTests`，隔离测试库）

| ID | 测试 | 结果 |
| --- | --- | --- |
| I01 | 直接打开不列宠物、显示提示且类型默认“请选择”；合法提交保留四项；5 种非法值就地报错、无结果、无 500；伪造 `rule_version` 不改变服务端版本、不进入分页参数、不回显；自查说明全页仅一次 | 通过 |
| I02 | 混合状态/类型/资料：只返回上架的猫，顺序与分数、覆盖度、缺失和 R 用例一致；经验/时间 12 种组合结果不变 | 通过 |
| I03 | 41 条资料 20/20/1，无重复遗漏，按分数→覆盖度→pk 稳定排序；分页参数只含四项问卷且不叠加 page；非数字页回第 1 页，越界回最后一页 | 通过 |
| I04 | 演示、购买、可申请三种卡片：页面无申请链接；演示/购买 POST 申请不产生记录；真实资料仍可申请 | 通过 |
| I05 | 只有其他类型或全部被硬过滤：空状态说明、重新填写、共 0 只、两个翻页按钮禁用；不用其他类型凑数 | 通过 |
| I06 | 只选类型：横幅“本次只选择了类型”、已知条件 1/1；资料不足显示“资料不足：性格”、1/2；不出现内部字段名、不出现“保证” | 通过 |
| 附加 | 首页、发现页卡片没有适配分区块 | 通过 |

## 浏览器自检（隔离 SQLite 预览库，端口 8020）

预览库由上一级 `.stage1-build/p3/p3_preview_settings.py` + `p3_preview_seed.py` 建立（断言只允许 SQLite），含 41 只多种性格写法的猫、长名称/长性格猫、演示猫、购买猫、下架/预留/已领养各 1、4 只狗和 2 个仅预览用测试账号。验收后预览库已删除。

| ID | 实际操作与观察 | 结果 |
| --- | --- | --- |
| I01 | 打开 `/match/` 显示提示；填写四项提交后选择全部保留，结果区 `data-rule-version="p3.1.0"`；bird/温顺/x/3h 四个字段分别报错；`rule_version=hacked` 不出现在页面 | 通过 |
| I02 | 猫+安静：44 只上架猫（下架、预留、已领养及狗均未出现），100 分组在前，60 分按覆盖度 2/2 → 1/2 | 通过 |
| I03 | 点击“下一页”两次：20/20/4，共 44 只不重复；点击“上一页”回到第 2 页与之前完全一致；翻页链接保留四项 | 通过 |
| I04 | 演示和购买卡片为“查看详情”，详情页无申请入口并显示“演示资料，仅供浏览体验”；真实领养资料为“详情并申请”，详情页有“申请领养” | 通过 |
| I05 | 将预览库的狗全部下架后选狗+活泼：空状态说明、重新填写、“共 0 只”、上一页/下一页禁用 | 通过 |
| I06 | 只选狗：横幅与“已知条件 1/1”；第 3 页显示“资料不足：性格”“性格标签同时含安静和活泼，待确认” | 通过 |
| I07 | 360/390/768/1440px：页面与卡片均无横向溢出；问卷列数 1/1/2/4；长名称卡片不撑破；仅键盘（Tab、方向键、Enter）可完成填写与提交，按钮有可见焦点；应用自身无控制台错误 | 通过 |
| I08 | 首页保留 Logo、浅绿色标题、右侧竖排“测测你的理想萌宠”、每页 20 只；发现页分页正常；未登录申请跳转登录并带回申请页；提交 → 后台“通过”（宠物预留，从匹配结果中消失）→“交接完成”（宠物已领养），记录 `''→pending→approved→completed`；反馈页脚本顺序 jQuery → site.js → feedback.js | 通过 |

说明：后台按钮带 `data-confirm` 确认框，自动化浏览器无法点确认框，所以在预览标签页内用脚本让 `confirm()` 返回“确定”来代替人工点击；业务逻辑未改。反馈提交本身未在浏览器重做，由自动化测试覆盖。

截图（上一级 `.stage1-build/p3/screens/`）：`match-1440-results.jpg`、`match-1440-page3-missing.jpg`、`match-1440-type-only.jpg`、`match-360-form.jpg`、`match-390-results.jpg`、`match-390-empty.jpg`、`home-1440-regression.jpg`；`match-initial-before-polish.jpg` 是修正标签冒号/默认选项前的画面，`match-1440-invalid-capture-cropped.jpg` 是缩放预览面板截取不全的画面（同时测得 scrollWidth=clientWidth=1440，无溢出）。

## 业务资料保护

| 项 | 测试前 | 测试后 |
| --- | --- | --- |
| 宠物（上架 / 演示） | 20（20 / 20） | 20（20 / 20） |
| 账号（启用管理员） | 2（1） | 2（1） |
| 申请 / 申请日志 / 反馈 | 0 / 0 / 0 | 0 / 0 / 0 |
| 宠物全字段指纹 | `c26a42e4…a702896d` | 相同 |
| 残留 `test_hello_greeting_*` 库 | — | 无 |

只读统计脚本：`.stage1-build/p3/db_counts.py`。未在业务库运行任何 seed 或导入命令，未读取或输出 `.env` 内容。

## 改动文件

- `pet/matching.py`：新增 `RULE_VERSION`、`MatchPreferences`、`MatchResult`、`calculate_match_v2`、`sort_key`；旧函数保留
- `pet/forms.py`：`MatchForm` 四项问卷，类型增加“请选择”，去掉问句后的冒号
- `pet/views.py`：`match` 改用 v2，ORM 过滤、稳定排序、每页 20 条，分页参数只保留四项问卷
- `templates/match.html`、`templates/pet_card.html`、`static/css/site.css`：规则适配分、已知条件、资料不足、仅评估类型说明、自查说明、重新填写、分页、响应式问卷
- `pet/models.py`（收尾）：`personality_tags` 分隔符增加空白，仅此一行
- `pet/test_matching_p3.py`（新增 46 项，含收尾 3 项）；`pet/tests.py` 只把一处页面文案预期由“规则分 100/100”改为“规则适配分 100/100”
- `README_FIRST.md`、`验收清单.md`、本文件；计划文件勾选状态

本轮备份（仅拟改文件）：上一级 `.stage1-build/p3-backup/`。没有模型字段改动、迁移或业务数据改动（`models.py` 只改了显示用属性的一行）。

## 回退方法

把 `.stage1-build/p3-backup/` 中的 `matching.py`、`forms.py`、`views.py`、`tests.py`、`models.py`（收尾前原文件）复制回 `pet/`，`match.html`、`pet_card.html` 复制回 `templates/`，`site.css` 复制回 `static/css/`，删除 `pet/test_matching_p3.py`，再运行原 98 项 MySQL 回归。无需回滚任何迁移，也不能清库回退。

## 已知限制与观察

1. 经验与照护时间不计分：Pet 没有对应的需求字段，本轮不补造照护要求。
2. 性格只评估“安静/活泼”两个规范标签，其余标签（亲人、温顺等）不参与计分。
3. ~~卡片性格标签不按空白分隔~~：已在收尾两项中修正，卡片与规则分隔口径一致；详情页标签同样随之按空白分隔。
4. ~~卡片照片无 180px 上限~~：已在收尾两项中补上；桌面四列卡片照片因此由约 214px 降到 180px，属按验收清单口径的有意变化。
5. 100 分只表示所启用维度全部吻合，不是领养成功率或健康承诺；页面已说明。
6. 真人小样体验未开展。

## 下一步

1. ~~负责人复核本记录与截图~~：功能已由负责人体验，暂无异议（2026-10-29）；新首页布局待负责人视觉复核。
2. 如条件允许，安排 3–5 人完成“填写 → 看懂原因 → 重新填写 → 看详情”，记录能否区分适配分和成功率。
3. P4 健康档案方案已单独起草为 `docs/superpowers/plans/2026-10-29-P4-健康档案-Claude执行方案.md`，待负责人审阅后执行；P4 尚未实施，没有部署、支付、小程序、医院、物流或 AI。
