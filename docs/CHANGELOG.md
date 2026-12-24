# 变更记录 (Changelog)

本项目遵循 [语义化版本](https://semver.org/lang/zh-CN/) (SemVer)：`主版本.次版本.修订号`。
新增功能 → 次版本号 +1；仅修复 → 修订号 +1；不兼容变更 → 主版本号 +1。


## v1.12.0 (2026-12-24)

### 故障分析：巡检故障处置闭环、Zabbix 恢复历史与分页

- **巡检故障单与处置**：巡检异常按稳定键 `host_id:item_key:instance` 生成故障周期，支持登记根因/处置措施/验证说明、标记待恢复、恢复未登记补录与 admin 忽略；巡检任务完成后按健康结果自动结单（待恢复且有措施 → 已处理；无措施 → 已恢复未登记），已结单问题不再留在现有问题，复发关联上一周期。预览任务不参与。
- **批量处置**：现有问题页支持勾选多条巡检问题或一键选择当前筛选的巡检问题；批量弹窗可同时纳入当前筛选结果中相同检查项的其它巡检问题，统一填写根因/措施/验证说明后单事务提交（`POST /api/v1/faults/patrol-cases/batch`，最多 200 条），Zabbix 告警会自动忽略。
- **Zabbix 恢复历史落库**：新增只读镜像 `zabbix_recovery_events` 与同步状态表，调度任务每 5 分钟增量同步（重叠窗口 + 唯一键去重 + 首次按 30 天分片回溯 + 游标提交后推进），保存问题/恢复时间、时长、确认状态、主机与主机组快照；支持查询超过 7 天的历史。
- **已处理故障分页与筛选**：新增 `GET /api/v1/faults/resolved`，合并巡检处置记录与本地 Zabbix 恢复历史，服务端分页（每页 20/50/100）支持时间范围 7/30/90/180 天、来源、级别、关键词、主机组筛选与 MTTR 统计；现有问题页前端分页（20/50/100），跨页保留勾选，汇总分析仍作用于筛选全量。
- **保留期**：故障历史默认保留 180 天，随每日保留期任务清理。
- **配置**：`PATROL_FAULT_HISTORY_RETENTION_DAYS`、`PATROL_ZABBIX_RECOVERY_BACKFILL_DAYS`、`PATROL_ZABBIX_RECOVERY_SYNC_MINUTES`、`PATROL_ZABBIX_RECOVERY_OVERLAP_SECONDS`、`PATROL_ZABBIX_RECOVERY_PROBLEM_LOOKBACK_DAYS`。

## v1.11.9 (2026-12-24)

### 侧边栏导航现代化

- **可展开分组导航**：侧边栏改为 232px 带标签布局（收起 64px，状态持久化）；900–1199px 自动收为图标栏；<900px 改为抽屉导航。导航按巡检 / 分析 / 系统分组，统一 Element Plus 图标，44px 点击区，补充 `aria-current` 与 `focus-visible`。
- **主题与账户区**：底部新增 `浅色 | 深色` 主题分段开关（收起态为单图标按钮）；账户菜单（修改密码 / 退出登录）移入侧边栏底部；顶栏标题显示当前页并移除重复产品名。
- **侧栏边缘收起按钮**：收起/展开按钮改为悬浮在侧栏右缘的圆形按钮。
- **导航徽标**：新增 `GET /api/v1/reports/nav-badges`，在「巡检报告」「故障分析」上展示未送达报告数与活跃问题数（0/`null` 隐藏，超 99 显示 `99+`，收起态显示角标）；接口对 Zabbix 活跃问题数做 30 秒短缓存（失败降级短缓存 10 秒）。

## v1.11.8 (2026-12-22)

### 业务视图评分改造

- **节点评分开关与权重**：节点配置新增「参与评分」「参与传播」与「评分权重」。默认均参与评分/传播、权重 1，兼容旧业务链与旧保存数据。
- **服务分改为节点加权平均**：只统计参与评分且参与传播、权重大于 0 且有有效分的节点，按 `sum(score × weight) / sum(weight)` 计算，保留 1 位小数；无有效分时显示「—」。
- **节点监控项纳入评分**：节点分按「关联监控项 + 未覆盖触发器」的平均分计算；同一监控项关联多个触发器时取最重状态，未知/缺数据不参与平均。群组节点先按主机计算再对主机平均。
- **关闭评分不影响传播**：`score_enabled=false` 的节点不计入服务分，但仍参与故障传播与链状态；`propagate_enabled=false` 的节点保留自身展示状态，不接收/不传播依赖故障，且不计入链状态与服务分。
- **任务、画布与报告统一口径**：业务巡检任务分、画布服务分与业务链报告服务分统一使用节点加权平均；模板五维健康度评分口径不变。

## v1.11.7 (2026-12-18)

### 计划日报改为当天数据窗口

- **日报窗口改为当天**：`window_for` 的 daily 窗口由“前一自然日 00:00~24:00”调整为“执行日当天 00:00~24:00”，定时发送与手动重建均汇总当天已完成的巡检任务；`biz_date` 仍取发送日，周报/月报窗口不变。
- **跨零点口径**：daily 取执行时刻所属自然日；发送时刻提前量跨零点时，仍汇总执行日已落库任务，避免窗口漂移。
- **测试**：`test_plan_report.py` 日报窗口与端到端用例改为当天任务种子，跨零点窗口断言同步更新。

## v1.11.6 (2026-12-17)

### 故障分析：问题清单整体汇总、选择、排序与筛选联动

- **「查看汇总」改为整体分析**：不再在抽屉里逐组罗列 Zabbix 告警，而是把问题清单当前筛选结果（有勾选时优先使用勾选问题）提交后端 `/reports/problems/ai-summary`，由 AI 归并共性根因、风险链、影响面与处置优先级，输出整体结论、风险等级、关键发现与建议；抽屉展示分析范围与来源/级别统计，支持缓存与「重新生成」。
- **问题清单支持勾选**：新增选择列，支持单选/多选；工具栏显示已选数量并可一键清空；筛选隐藏已选问题或刷新数据时自动清除选择，避免汇总范围与可见清单不一致。
- **表头前五列支持排序**：来源、级别、问题描述、主机/对象、数值/次数列支持点击表头升降序排序；级别按严重程度、数值/次数按巡检告警次数与 Zabbix 重复次数排序。
 - **筛选保留并联动**：关键词、级别、来源、主机组与噪音折叠筛选继续生效，并作用于表格与整体分析范围；整体分析单次最多 200 条问题。
- **整体分析改为 Markdown 故障链分析报告**：AI 直接输出 Markdown 报告正文（首行风险等级，不再用 JSON 包裹），后端归一 Markdown 经现有白名单转换返回 HTML，前端经 DOMPurify 消毒后按分节/列表样式渲染，并保留风险等级徽标；兼容旧的 summary/key_findings/recommendations 结构，并可从畸形 JSON 中抢救报告内容，避免原始 JSON 直接展示。抽屉标题改为「深度根因分析」，按钮「查看汇总」改为「深度分析」。

## v1.11.5 (2026-12-17)

### 巡检计划与业务视图：失败报告短路与契约修正

- **业务链巡检失败不再生成成功报告**：`plan_report_service._generate_chain_plan_report` 在业务链巡检任务 FAILED 时短路返回，不再落 `status=success` 的空/未知报告；失败提醒仍由巡检服务按计划渠道发送一次。手动重建同周期报告时先执行巡检、成功后才覆盖旧报告，失败保留原报告不丢数据。
- **执行错峰封顶**：模板数较多或提前量较小时，`exec_cron_for` 的 2 分钟错峰偏移封顶为提前量 - 1 分钟，最后模板仍保证在发送前至少 1 分钟执行，前端提前时刻预览同口径。
- **业务视图页面**：列表接口补 `blame_node_name` 消除逐链详情 N+1 查询；画布加载增加序列号防竞态（切换/返回丢弃过期响应），未保存时静默状态轮询不再覆盖草稿，状态共享请求增加过期响应防护；节点/画布框与计划页预览框、更多按钮圆角统一为 0。
- **巡检计划页业务链文案与契约**：业务链任务隐藏无效的执行提前量，列表/预览/启停提示改为「发送时现场巡检」口径；`itemid` 前端契约修正为数字或字符串。

## v1.11.4 (2026-12-17)

### 修复 Zabbix 连接测试四处缺陷

- **超时口径对齐**：`test-zabbix` 由硬编码 10s 改为读取系统设置 `zabbix_api_timeout`（DB > env），与真实业务客户端（`get_zabbix_client`）一致，消除慢链路下「测试失败但业务正常」的误报。
- **错误消息非空**：httpx 超时类异常 `str()` 可能为空导致前端只显示「未知错误」；现按异常类型映射为可操作的中文提示（连接超时/读取超时/无法连接/SSL 证书校验失败），兜底携带异常类型名；后端日志同步带类型。
- **Zabbix 会话清理**：账密探测路径 `user.login` 后调用 `user.logout` 注销探测会话，避免 Zabbix 侧积累无效会话（注销失败不影响测试结果）。
- **前端错误详情**：`testConnection` 的 catch 分支展示 HTTP 错误详情（403/500 等）并弹出提示，与 `testAI` 行为一致。

## v1.11.3 (2026-12-17)

### 巡检计划页：任务分组独立成列 + 列表头筛选

- **任务分组拆出独立「分组」列**：分组信息此前仅以任务名后的内联小标签呈现，不显眼也无法按列过滤；现拆出为「任务」列之后的独立「分组」列——有分组显示分组标签、无则显示「未分组」，任务名行不再重复挂标签。
- **「分组」列表头支持筛选**：表头新增漏斗筛选按钮（Element Plus 列筛选，本页首次引入），可按「未分组 + 各分组」多选过滤任务列表；与任务列表上方的分组 chips 相互独立、可叠加使用。


## v1.11.2 (2026-12-16)

### 巡检计划页：执行任务列周期标注 + 分组过滤行位置修复

- **执行任务列按周期标注报表类型**：周期发送时刻行由「每日 18:30、每周三、五 09:00…」改为每周期带 日报/周报/月报 前缀（如「日报 18:30 · 周报 周三、五 09:00 · 月报 1号 10:00 发送」），多周期任务一眼可分各时刻归属；移除仅按最高频周期推算、易误导的「自动执行时刻」行——执行时刻即各周期发送时刻减提前量，已由「提前 N 分钟执行巡检」表达。
- **分组过滤行位置修复**：任务列表上方的分组 chips（全部/未分组/各组/分组管理）此前无内边距，紧贴卡片左边缘、顶住头部分隔线，与缩进 20px 的「任务列表」标题错位；补齐左右 20px 内边距与上间距，与卡片头内容对齐。


## v1.11.1 (2026-12-16)

### 巡检计划页精简：移除任务行内展开面板

- **任务列表回归纯 list 表**：移除任务行「展开执行任务」内嵌面板（组内执行任务明细 + 编排说明 + 行内操作按钮），计划页不再逐任务展开执行任务；「执行任务」列保留任务数、汇总周期、提前量、通知方式与执行时刻等关键摘要，日常信息不丢。
- **任务级操作收敛到行内开关与下拉**：启用/禁用 = 「启用」列开关 + 下拉「停用任务/启用任务」；删除 = 下拉「删除任务」；手动触发 = 下拉「立即发送」（按已选周期各生成一份报告并发送，基于最近巡检结果，不重跑巡检）；历史 = 下拉「查看报告」（跳转按任务过滤的报告页）。
- **执行任务逐条管理保留在「独立执行任务」抽屉**：手工/存量执行任务的执行/历史/启停/删除入口不变；任务关联的执行任务由任务配置驱动、保存任务时自动编排，不再提供行内展开入口。


## v1.11.0 (2026-12-16)

### 汇总周期多选（一个任务可同时发多种周期报告）

- **`periods` 取代旧四列**：`ReportPlan` 的 `period_type/send_time/day_of_week/day_of_month` 改为 `periods` JSON 数组（每类型至多一条，各带自己的发送时刻；weekly 带发送日 0-6、monthly 带发送日 1-28）。迁移 0022 按旧列回填后删除旧列。创建/更新入参强校验（≥1 个周期、类型不重复、weekly/monthly 必选发送日、时刻 HH:MM）；出参侧宽容归一（`normalize_periods` 对历史/脏数据回落默认值，永不 500）。
- **每周期独立生成与发送**：`generate_plan_report(period_type=...)` 参数化，`DigestReport` 唯一键 (period_type, biz_date, plan_id) 天然支持多周期同日并存、按周期判重；发送 job 按周期拆分（`plan_report_{id}_{daily|weekly|monthly}`，注册时先清理旧单 job id）；报告标题/通知文案按各周期自身类型呈现（日报/周报/月报）；「立即发送」为每个已选周期各生成一份报告，跳转第一份。
- **执行任务编排口径不变**：仍按最高频周期（daily > weekly > monthly）编排巡检执行任务（发送时刻 - 提前量错峰）；跨零点与每月 1 号校验逐 monthly 周期检查。
- **前端**：汇总周期改复选框多选，勾选每周/每月即显示对应发送日（多选）+ 发送时刻配置；预览与任务列表周期文案（如「每日 18:30、每周三、五 09:00」）同步多周期口径。
- **测试**：新增多周期归一/编排优先级/多轨并存判重/按周期注册发送 job 用例；分组用例见 `tests/test_plan_groups.py`。

### 任务分组（纯组织概念）

- **新增 `PlanGroup`**（`patrol_plan_groups` 表，名称唯一）：任务经 `group_id` 关联分组（FK，组删任务置空）；「分组管理」对话框支持增改删；任务列表上方分组过滤 chips（全部/未分组/各组 + 任务数）；任务行显示所属分组名标签（未分组不显示）。
- **删除守卫**：组内有任务时禁止删除（后端 409，前端删除按钮置灰 + 提示先移出任务）；分组名称唯一性创建/改名双向校验（改名排除自身）。
- **分组不影响执行**：纯组概念，与计划执行、报告发送无关，仅展示任务数。

### 措辞：计划 → 任务

- 「新建计划」改为「新建任务」，页内实体统一称任务（编辑任务/任务名称/停用任务/删除任务/任务列表）；调度层 ScheduleJob 改称「执行任务」（统计条/行内展开面板/执行任务表），腾出「任务」称谓。页面标题与导航保持「巡检计划」。

## v1.10.1 (2026-12-16)

### 时区契约修复（评审必修项 C2）

- **容器缺时区数据**：`backend.Dockerfile` 运行阶段补装 `tzdata`——`python:3.12-slim` 默认不含，缺失时 `TZ=Asia/Shanghai` 被 glibc 静默忽略，容器按 UTC 运行（"每天 18:30 发日报"实际 02:30 发送，biz_date/周月窗口/last_run 全部错位 8 小时且全程无报错）。
- **时区成为应用内显式契约**：新增 `PATROL_APP_TIMEZONE` 配置（默认 `Asia/Shanghai`），非法 IANA 时区名启动即拒绝（fail-fast，与 JWT_SECRET 同机制；运行时缺 tzdata 同样在此拦截）。
- **调度器显式绑定时区**：`AsyncIOScheduler(timezone=...)`，CronTrigger 触发时刻不再依赖容器系统时区（APS 默认取系统本地时区）。
- **进程本地时间对齐**：lifespan 启动即 `apply_app_timezone()`（TZ + tzset）对齐 APP_TIMEZONE，全应用 naive `datetime.now()` 与调度触发时区恒一致；启动日志输出生效时区，可审计。
- **部署链同步**：`docker-compose.yml` 透传 `PATROL_APP_TIMEZONE`（默认与 TZ 一致）；根/后端 `.env.example` 补说明。
- **测试**：新增 `tests/test_timezone_config.py`（默认值/非法值 fail-fast/进程对齐/调度器绑定）。

### 巡检引擎数据新鲜度校验（评审必修项 C1）

- **修复系统性假"健康"**：主机失联/监控项停更时 Zabbix 冻结 `lastvalue` 为历史值，引擎此前直接判阈值（评审实证：3 天未上报仍 HEALTHY）。item.get 输出补 `lastclock`/`state`/`delay`，判定前校验新鲜度：末次上报超过 `max(2×采集间隔, PATROL_ITEM_STALE_GRACE_SECONDS)`（默认 600 秒）判 UNKNOWN，`current_value` 呈现"N/A (数据陈旧：末次上报 …，距今 …，超出窗口 …)"，`detail.freshness` 存机读元数据。
- **不受支持监控项**：`state=1`（Zabbix 不受支持，lastvalue 为历史错误串）直接判 UNKNOWN，不再混入阈值判定。
- **禁用主机过滤**：`status≠1` 主机展开时跳过（数据冻结不参评），日志记名可审计；全部禁用时任务按无数据完成（overall_score=None，不拖垮均分）。
- **采集间隔感知**：delay 简单形式（30s/5m/1h/1d）与灵活间隔（取尾段）解析后参与窗口计算；无法解析回落宽限下限，低频采集项不误杀。
- **测试**：新增 `tests/test_inspection_freshness.py`（delay 解析/新鲜度闸门/陈旧→UNKNOWN 端到端/禁用主机过滤）。

### 调度参数预校验与注册失败可见（评审必修项 M5）

- **cron 预校验**：创建/更新调度任务时以与注册路径完全相同的 `CronTrigger.from_crontab` 预校验（新增 `validate_schedule_input` 纯函数），非法/空 cron、不支持的调度类型（含遗留枚举值 `once`）直接 400——此前非法输入可入库，注册时才抛错，产出"列表里有、永不触发"的僵尸任务。更新校验合并后的生效配置，遗留坏行在任何编辑时都会被要求修正。
- **注册失败不吞**：`SchedulerService.add_job` 触发器构建与注册的异常统一包装 `RuntimeError` 上抛；创建路由失败时撤销 DB 行并报 5xx，更新路由如实报 5xx（配置已存、重启重放自愈）。`interval_seconds` 负数预校验拦截（0/缺省沿用 3600 兜底语义）。
- **启动重放逐任务隔离**：启动加载循环逐任务捕获注册异常并计数（"已加载 N/M"），单条遗留坏数据记日志跳过，不再拖垮其余计划。
- **测试**：新增 `tests/test_scheduler_validation.py`（预校验分支/失败上抛/正常注册/禁用跳过）。

### 报告投递失败标记与告警触达（评审必修项 M3）

- **消除假 success**：`DigestReport.status` 新增 `send_failed` 态——计划/业务链/全局三轨投递全部渠道失败（该期实际丢失）时如实标记，报告列表不再显示假 `success`（病灶：行构建时硬编码 `status="success"` 与投递结果无关，失败仅 log 后静默）。API `status` 字段原已暴露，前端报告列表新增"投递"列，未送达红色高亮。
- **失败告警不静默**：新增 `NotifyService.send_delivery_failure`（仿 `send_exec_failure`，但不受 `exec_fail_notify` 开关约束——"失败须告警"是一票否决条款）——计划/业务链轨按计划自身渠道发一行提醒（IM 渠道不依赖 SMTP，email 故障时仍可触达），全局轨走系统 IM Webhook；全部渠道不可用时 `logger.error` 兜底（含计划名/报告 id/失败原因）。
- **口径**：部分成功（如 email 败但 IM 触达）保持 `success`，`notify_snapshot` 记录实际触达，仍对失败渠道告警；未配置渠道属有意"仅生成不发送"，不计失败；计划轨 email 渠道未配置收件人计投递失败（此前静默跳过，没人收到却零痕迹）；全局轨自愈机制（下次触发重建重发）以 `notify_snapshot` 为空为判据，与该标记一致。
- **补发机制（评审建议②·方案1）**：计划/业务链轨下次触发时自动补发全部历史 `send_failed` 期——只补发通知、不重新生成内容（`report_html` 已落库，补发保持原期数据），使用当前渠道配置（收件人改对后补发即发到新收件人）；成功回写 `notify_snapshot` 并清除标记，仍失败保持标记等下次触发、不重复告警（原始失败已告警过，防刷屏）。全局轨保持既有自愈（`notify_snapshot` 为空判据）。
- **测试**：新增 `tests/test_report_send_failure.py`（成败归类/三轨端到端标记/告警触达/成功路径零告警/无收件人不标记/补发清标与去重）。

### 跨零点窗口与日报前一日语义（评审必修项 M2）

- **日报=前一自然日**：daily 窗口由“发送日 00:00 ~ now”改为“前一自然日 00:00 ~ 24:00”，满足需求文档“每天 08:00 出前一天日报”语义；`biz_date` 仍取发送日，“每计划每天至多一份”判重不变式不变。
- **跨零点执行不再永久没数据**：发送时刻 - 提前量 < 00:00 时（如 00:30 发送 / lead 60min → 前一日 23:30 执行），weekly/monthly 窗口锚点改为**执行时刻所属周期**——锚点与发送时刻不在同一周期时窗口 = 该完整周期（如周一 00:30 发周报 = [上周一, 本周一)），daily 前一自然日语义天然覆盖 23:30 执行；此前“周期之初发送”窗口几乎为空，前一日执行的任务永远落在窗外 → 报告“模板缺失”且污染环比。
- **执行 cron 跨零点日移**：weekly 星期前移一天（周一发送 → 周日 23:30 执行）、monthly 日期前移一天（5 号发送 → 4 号执行）；此前仅时刻取模回绕而日不动，执行恒落在发送之后 23.5 小时，喂不上任何一期报告。
- **保存时拒绝不可调度组合**：monthly 1 号 + 跨零点需执行于上月最后一天，cron 无法表达——创建/更新返回 400 并提示调整发送时刻或发送日（chain 计划无独立执行任务，巡检内联触发，不受限）；存量坏行由启动重放逐任务隔离（见 M5）记日志跳过。
- **测试**：`tests/test_plan_report.py` 新增跨零点窗口/执行 cron 日移/保存校验用例，daily 窗口与判重/降级/发信用例的任务种子同步移至前一日；`tests/test_report_send_failure.py` 覆盖补发（见 M3）。

### 凭据端点收紧与部署密码分发（评审必修项 M8）

- **公开端点默认关闭**：`GET /api/v1/auth/default-credentials` 无鉴权公开，种子管理员首登改密前任何人可取走明文密码（评审实证）。新增 `PATROL_EXPOSE_DEFAULT_CREDENTIALS` 开关（默认 **false**），关闭时端点恒返回 `available: false`——登录页初始账密提示条随之隐藏（前端已按 available 分支处理，零改动）；仅演示/内网等受控环境显式开启，风险自负。docker-compose 透传该变量，backend/.env.example 补说明。
- **部署密码分发收紧**：deploy.sh 随机管理员密码仍写入 `.env`（后端取密的唯一通道，用户操作手册同口径），但 `.env` 权限收紧为 600；密码回显改为**仅部署终端（TTY）一次性打印**——非交互环境（CI/日志采集/管道重定向）不再回显密码，避免其进入构建日志，汇总处引导从 `.env` 读取。
- **测试**：`tests/test_auth_default_creds.py` 新增开关关闭不返回/字段默认值断言，既有用例在显式开启（expose=True）下保持原语义。

### Zabbix SSL 校验默认开启与连接账号最小权限（评审必修项 M7）

- **默认开启**：`DEFAULT_SETTINGS["zabbix_verify_ssl"]` 由 `"false"` 改 `"true"`——env 默认 `PATROL_ZABBIX_VERIFY_SSL` 虽已为 true，但 DB 兜底默认与前端表单初值均为 false，管理员保存任一项设置即把 false 写入 DB 污染生效值；前端表单初值同步改 `'true'`。`docker-compose.yml` 硬编码 `PATROL_ZABBIX_VERIFY_SSL=false` 改 `${PATROL_ZABBIX_VERIFY_SSL:-true}`（此前连 .env 都无法覆盖）；`backend/.env.example` 同步 true 并补自签指引。
- **自签 CA bundle 配置项**：新增 `PATROL_ZABBIX_CA_BUNDLE`（证书路径，httpx 原生支持）——校验开启且配置 bundle 时，`ZabbixClient` 全部运行时路径与设置页「测试连接」均按 bundle 校验；compose/.env.example 给出 `./certs:/certs:ro` 只读挂载指引；设置页 SSL 开关下补自签提示文案。DB 已存 false 的存量部署**不强制迁移**（避免静默断自签内网连通），README 升级注意明示两条合规路径。
- **连接账号最小权限**：`DEFAULT_SETTINGS["zabbix_username"]` 由 Zabbix 出厂 `"Admin"` 改空——不再内置出厂账号为系统默认（密码默认本就为空、实际无法登录，属纯误导）；设置页用户名占位符与 README 指引改用专用只读账号 / API Token；client 用法示例同步。
- **测试**：新增 `tests/test_zabbix_ssl_defaults.py`（DB/env 安全默认、verify 与 CA bundle 解析组合）。

### 业务链任务不再污染全局聚合口径（评审必修项 M11）

- **`_period_entries` 增加 `scope == "device"` 过滤**：业务链任务以 `scope="business"`（`template_id=None`，评分为节点 trigger/严重度映射）写入同一张任务表，与设备维度 40/40/20 量纲不同——此前全局周/月报的“综合健康分”将其一并平均、逐日问题数/主机数也计入业务结果行，全局分失真。任务查询与结果 join 查询两处同滤（评审批注“一行”，实际需函数内两处才闭合口径）。
- **分类分析同源过滤（超出评审批注字面的同类扩展）**：全局报告 `category_json` 来自 `category_aggregator.aggregate_by_category`（窗口内全量任务、原无 scope 过滤），业务结果 `check_type="app_item"` 按未知类型兜底归入「服务可用性」分类，混入其得分/主机/top 问题统计——该查询同加 `scope == "device"`。依据与 M11 问题陈述一致（业务链任务不得扭曲全局综合报告聚合口径）；该函数唯一调用方即全局报告链路，业务链明细仍由业务链页面独立呈现。
- **存量数据安全**：`scope` 列 `NOT NULL + server_default='device'`（迁移 0020 已回填存量行），等值过滤不会误伤历史设备任务。
- **测试**：`tests/test_digest_global.py` 新增 2 回归用例——同窗口业务任务不进均值/问题数/主机数/模板数；业务结果不混入分类分析（infra 计分不变、service 兜底桶为空）。

### 整体代码评审收尾修复（2026-12-16 评审 P2#1/#2）

- **防暴破字典无界增长**：`LOGIN_FAIL` 中未达锁定阈值的失败记录永不清理（`_is_locked` 只清「已达阈值且锁定期已过」者），随机用户名喷洒可致内存字典无限增长——IP 维度已有窗口清理，用户名维度此前缺失。新增 60 分钟 TTL 兜底（`_prune_user_fails`，随失败写入触发）；最大锁定时长 5 分钟远小于 TTL，生效中的锁不受影响。代价：同名用户静默 1 小时后累计计数归零（内部工具可接受，IP 维度限流仍生效）。
- **v-html 渲染纵深防御**：`DigestReport.vue`/`Reports.vue` 渲染 `ai_overview` 的 v-html 安全性完全依赖后端 `_markdown_to_html` 白名单消毒这一隐含契约；新增前端兜底 `utils/sanitize.ts`（DOMPurify ^3.5.1），未来任何绕过后端消毒的写入路径（新 AI 链路/数据迁移/手工改库）不再构成活 XSS。
- **测试**：新增 `test_user_fail_records_pruned_after_ttl`（陈旧记录清理/生效锁保留/正常计数）。

### 生产故障修复：删除业务链后孤儿计划致列表 500（2026-12-16）

- **症状**：生产实例 `GET /api/v1/report-plans` 500（`ResponseValidationError: target_type=chain 时 chain_id 必填`），计划页无法打开、新建计划被阻断。
- **根因**：删除业务链时 FK `ON DELETE SET NULL`（0020 设计：保留计划历史）把计划的 `chain_id` 置空、`target_type` 仍为 `chain`；跨字段校验写在 `ReportPlanBase` 上，出参 `ReportPlanOut` 继承同一 Base——序列化存量孤儿行时校验触发，一行脏数据打挂整个列表。
- **修复**：跨字段校验（chain 必带 chain_id / templates 必带 ≥1 模板）下移至入参模型 `ReportPlanCreate`——创建 422 语义不变，更新路径本就有路由层合并校验；出参容忍存量孤儿行，`_plan_out` 对其 `chain_name` 明示「业务链已删除」，用户可在界面删除孤儿计划或改挂新链。
- **测试**：新增 `tests/test_report_plans_router.py`——TestClient 走真实响应序列化层固定回归（孤儿行列表/详情 200 + 链名明示、在链计划链名、模板计划模板名、创建 422、校验下移后 schema 语义）。该路由此前无任何 HTTP 级测试（与评审 P2#3 同源缺口）。

## v1.10.0 (2026-12-15)

### 登录页改版（设计稿 zabbix-login-design-kit 全量移植）

- **视觉重构**：居中卡片式登录改为设计稿双栏布局——左侧品牌区 + 表单（eyebrow/大标题/下划线输入框/自定义复选框/三步骤进度），右侧巡检流程 Canvas 动效面板（纯动画、无演示文案）；≤980px 自动单列并隐藏动效面板。
- **右侧动效**：14s 单形变循环影片（登录→巡检台→扫描→拓扑→诊断→指令面板→报告）逐行移植自设计稿（`components/login/LoginFilm.ts` 工厂模块），rAF 循环随组件卸载销毁，尊重 prefers-reduced-motion（静态帧）。
- **登录编排动画**：按钮状态机（正在验证身份 spinner → 正在加载工作区 → 正在同步巡检数据 → 登录成功对勾）与真实 `/auth/login` 请求并行编排；成功态最早出现在时间轴 2080ms，API 较慢时等待真实返回再进入，不虚假报成功。
- **明暗双主题**：登录页 CSS 全量映射项目语义 token——light 下与设计稿取值一致，dark 下切换 Carbon g100/g90 层级。
- **既有能力保留适配**：初始账密提示条（仅种子密码有效时显示，一键填入并聚焦登录按钮）、记住账号（`patrol_*` localStorage，不预填密码）、首登强制改密优先于配置向导的路由、忘记密码提示条（联系管理员）。
- **与设计稿的适配差异**：账号字段按用户名体系适配（type=text、用户图标与「请输入账号」占位符，移除邮箱格式校验与演示账号限制）；页脚演示徽章替换为版本号；语言/帮助/法律链接以 ElMessage 承载提示。
- **测试同步**：e2e 登录助手改 `getByLabel('账号'/'密码')`，graybox 改 `input[name=...]`/`#loginBtn` 选择器。

## v1.9.2 (2026-12-11)

### 整体代码评审修复（六批，评审基线 a7fcdb3 → 5e25818）

#### 阻断路径修复

- **登录 IP 限流 500**：`_fail` 在定义前被调用（UnboundLocalError），锁定路径恢复 401 并落 LoginLog。
- **首次部署死锁**：路由守卫改为强制改密优先于配置向导（与后端改密白名单对齐），改密后按 needsSetup 跳向导。
- **Zabbix URL 双后缀**：新增幂等 `normalize_api_url`，DB/env 存全路径或裸 base 均可；健康校验/测试连接/版本探测统一归一化。
- **删模板后历史任务 500**：`InspectionTaskOut.template_id` 可空（对齐迁移 0016 SET NULL），前端类型同步。
- **综合报告自愈双删**：自愈/手动覆盖收敛为一次 delete，消除二次 DELETE 与误导日志。
- **TemplateEdit 阈值白屏**：关闭态 `?.` 安全求值；保存清理覆盖开关关闭态。
- **regression.sh 用错解释器**：直接用 venv python（activate 无可执行位），修空串参数。
- **测试依赖未跟踪 .env**：conftest 注入测试 JWT 密钥，新克隆/CI 可跑。

#### 安全加固

- **SMTP TLS 证书校验**：四处投递统一 `ssl.create_default_context()`（证书链+主机名），防凭据被 MITM 截获。
  ⚠️ 自签证书的内网邮件网关需置 `smtp_tls_mode=off`。
- **反代后真实客户端 IP**：uvicorn 开 `--proxy-headers`，登录限流/LoginLog 取 X-Forwarded-For（此前全站共享 nginx IP 一个限流桶）。
- **凭据测试掩码回查**：test-zabbix/test-smtp 掩码或空凭据回查库中真实值（与 test-ai 同规则）；测试路径尊重 `smtp_tls_mode=off`。
- **部署密钥卫生**：`env_set`（awk 字面量替换）取代 `sed -i.bak`（密码含特殊字符不损坏）；DB 密码不再明文回显；`.env.bak`/`.env.*.tmp` 入 gitignore。
- **内部设计稿移出 public**：logo preview.html 迁至 docs/design-assets（不再随部署公开）。
- **账号状态防枚举**：禁用/需重置账号与不存在/错密同文案（内部原因记 LoginLog.fail_reason）。
- **输入边界**：LoginLog.user_agent 截断 500（超长 UA 不再 500）；notify_target 限长 500（422 替代 DataError 500）。

#### 契约对齐

- **向导测试假成功**：testSmtp/testAi 检查 `res.success`（后端失败返回 200+success:false）。
- **纯 IM 渠道计划可保存**：`_validate_notify` 仅 email 要求收件人（企微/钉钉走全局 webhook）。
- **SSL 开关语义统一 + 真正生效**：标签统一「启用 SSL 校验」；`zabbix_verify_ssl` 从 DB 贯通健康校验/测试/手动与定时巡检。
  ⚠️ 存量部署若曾开旧「跳过 SSL 验证」开关，升级后语义反转，需在设置页确认。
- **巡检引擎连接参数**：InspectionEngine 接收 url/timeout/verify（此前裸建 zabbixClient 忽略 DB 配置，UI 改地址不生效）。
- **cronText 多选发送日**：`每月1、15日` / `每周三、五`（此前显示 NaN/英文）。
- **exec_fail_notify 开关可达**：入 DEFAULT_SETTINGS 白名单（此前文档宣称可配却永远写不进）。
- **面板 AI 尊重总开关**：`_load_ai_config` 检查 `ai_enabled`（与报告层 `_ai_ready` 同口径）。

#### 性能

- **凭据解析统一 + async**：`get_zabbix_client` 改 async httpx（慢 Zabbix 不再冻结事件循环）；调度器复用唯一入口，删除 issue_service 死副本（净 -100 行分叉逻辑）。
- **趋势批量**：每主机一次 trend.get 预取（N 项 N 次串行 RTT → 1 次）。
- **host.get 合并**：hostids+groupids AND 语义单次调用（省一次全组拉取）。
- **recent-issues 单 IN 查询**：替代逐任务 N+1，聚合口径不变。
- **PDF 线程池**：weasyprint 渲染移入 asyncio.to_thread（单份/批量导出期间服务保持响应）。
- **echarts 按需引入**：Dashboard chunk ~1MB → 494KB；删死依赖 vue-echarts/dayjs。

#### 重复债偿还

- **统一 mailer**：新建 `services/mailer.py`，notify/plan/digest/test-smtp 四套 SMTP 实现收敛为委托（TLS/strip/部分拒收/quit-in-finally 单点维护）。
- **报告 helper 收敛**：rst.cell 扩展 mono/colspan，plan/digest td() 委托；PERIOD_LABEL 收敛到 report_style 单一来源。
- **前端真相源**：评分/时间改引用 composables（UI 文案逐字保持）；分类分析卡片抽 `CategoryAnalysis.vue`；删 verify/markFresh/force/initTheme 重复等死代码。
- **死代码清扫**：后端 scheduler 4 方法、ai/tasks load_ai_config、ai_analyzer analyze_suggestions 链、zabbix client 6 方法、report_style 5 helper；CSS 死变量/死 keyframes/失配选择器删除，暗色重复块合并。
- **修复收敛中抓出的真缺陷**：0014 downgrade 列类型 `sa.text`→SA 类型（此前任何 downgrade 必炸）；`cssutils.log.CRITICAL` 不存在→`logging.CRITICAL`（CSS 内联此前静默降级）。

#### 前端 UX

- **错误提示单一归属**：拦截器统一弹 toast（403 弹后端 detail）；登录 401 特判不再误报「登录已过期」；16 处视图重复 toast 删除。
- **预览弹窗拦截修复**：download.ts 点击同步开占位窗 → fetch → 失败关窗+提示（Safari 必现拦截修复）。
- **Settings**：密钥 blur 空值恢复掩码快照；三次 GET /settings 合并一次；加载失败禁保存（不再静默用默认值覆盖库内配置）。
- **Plans**：发送日判空前置于兜底（清空不再被静默替换）；load 分段 catch 保留已加载数据；删除确认与失败分离。
- **Users**：改角色二次确认（提示即时生效）+ 自己行禁用改角色。
- **Templates 巡检超时**：与 Plans 对齐 600s（长巡检不再客户端误报失败）。
- **AI 失败缓存标记**：失败条目视为 stale 重试、批量按成功/失败分别提示、不显成功徽标。

#### 部署与文档

- **nginx**：nosniff / X-Frame-Options DENY 安全头；index.html no-cache（SPA 更新不再服务旧 index）。
- **Docker**：前端 `npm ci`（可复现构建）；backend `.dockerignore` 新建（构建上下文不再含 venv/.env）；后端非 root 运行（appuser uid 1001）。
- **VITE_API_BASE 贯通**：http.ts baseURL 读构建期变量（前后端分离部署真正可用）；frontend/.env.example 新建。
- **deploy.sh 离线 bundle**：registry 非空时 tag 无前缀名再 save（目标机无 registry 时 --offline 可找到镜像）。
- **graybox pg_exec**：检查 returncode（teardown 失败不再静默遗留 wizard 状态）。
- **文档对齐**：部署手册 restart→up -d（restart 不重读 .env）；用户手册 §6/§8 按现行「巡检计划/计划报告」UI 改写。

#### 数据与迁移

- **迁移 0017**：`patrol_digest_reports.biz_date` NOT NULL（判重键不再可空；NULL 不参与 UNIQUE 的静默失效面关闭），兜底回填存量 NULL 行；迁移链头 0017。
- **lifespan 会话归还**：启动装载异常路径 db.close() 入 finally（不再泄漏连接）。

#### 测试

- 新增 `test_auth_security.py`（19 用例：账号/IP 锁定与过期、pv 失效、过期/篡改 token、禁用账号、角色矩阵、改密白名单、DB 角色权威）。
- 新增 `test_migration_smoke.py`（17 迁移 upgrade/downgrade PG 方言编译、0016/0017 语义断言、链线性；真 PG 往返 smoke 以 PATROL_TEST_PG_URL 门控）。
- 后端单测 94 → 121 passed；前端类型错误 94 → 30（余量为存量 loose 代码）。

#### CI/CD 自动部署（Gitea Actions，v1.9.2 发布后追加）

- **流水线**：新增 `.gitea/workflows/deploy.yaml` —— push main 自动「pytest 121 用例 gate → pg_dump 备份（保留 10 份）→ deploy.sh 构建部署 → health/前端验证」，测试不过不部署；`workflow_dispatch` 手动通道（可 skip_tests 应急）。
- **runner 架构**：act_runner 装在目标主机（host 模式，systemd 常驻），构建产物零传输、无需 SSH 打通、内网无外网可行；已在测试环境（10.10.30.12，裸机 Zabbix 8.0 + PG17）端到端验证（run 7/8 success）。
- **内网适配**：原生 git clone 替代 actions/checkout（仓库 secret `GIT_CLONE_TOKEN`，Gitea 不注入 GITHUB_TOKEN 且部署密钥不接受 oauth2 用户名）；pip 走阿里云镜像；python3.12 venv 持久复用（依赖 hash 变化才重装）。
- **主机级环境适配持久化**：`/opt/patrol-ci/host.env` 每次部署逐键回放到 repo/.env（裸机 PG 网关/端口冲突/API 地址等），git 更新不丢失，保留 deploy.sh 生成的 JWT/管理员密码。
- **deploy.sh pipefail 修复**：全新 .env 无 JWT/管理员密码/REGISTRY 键时 grep rc=1 + pipefail 误杀脚本，三处取值管道补 `|| true`（CI 首次全新部署抓出的存量缺陷）。
- **requirements-dev.txt**：pytest 从运行时依赖分离（生产镜像不装），CI gate 安装 dev 依赖。
- **文档**：生产部署手册新增 3.5 节（接入 6 步/日常使用/安全回滚）+ 6 行 CI 实战故障排查 + runner 运维命令。
- **首登路由死循环修复（页面验证抓出，run 10 自动部署验证）**：`must_change_password` 与 `needs_setup` 同真（全新部署首登必然态）时，守卫 setup 分支未排除改密态，`change-password ↔ setup-wizard` 互踢无限递归；vue-router 环检测仅 dev 构建生效，生产构建同步递归卡死渲染进程（真实浏览器首登同样会卡）。修复：setup 分支加 `!mustChangePassword` 前置。登录后跳转/根路径/各入口全路径复验通过。
- **明暗双模式对比度全面修复（WCAG AA，用户反馈暗色用户管理按钮看不清抓出，run 18 部署验证）**：① 暗色 link 按钮原统一染橙致改角色/禁用/删除同色无法区分，恢复语义色（primary 橙/warning 琥珀/danger 红/success 绿/info 灰），disabled 降透明度 0.45 与可用态区分；② 暗色 muted 文字 #5f5f5f→#9a9a9a（对比度 2.89→6.55，93 处变量引用 + step/empty/对话框关闭/switch/descriptions/date-th 7 处硬编码受益）；③ 亮色 primary 实心渐变覆盖误伤 is-link/is-text 致 link 白字白底对比度 1.00 完全不可见，亮/暗实心渐变均排除 link/text；④ 亮色 link 语义色取深一档保 AA（EP 默认 warning/danger 白底仅 2.19/2.90 → 5.02/4.83，success 5.48/info 4.83）。探针实测 23 项暗色组合 + 双模式 7 类按钮全部 AA≥4.5，实心按钮渐变保留。

#### 体验与工程化（v1.9.2 发布后追加）

- **Zabbix 凭据 401→502（点巡检报告即退登根因）**：`get_zabbix_client` 无可用凭据原抛 401，与「本系统会话失效」语义冲突，前端拦截器清 token 踢回登录页；改 502（上游错误），reports 包装透传，会话保留。
- **字体统一 Google Sans Flex + MiSans**：英文/数字 GSF（OFL 可变字重 400–700 本地自托管），中文 MiSans（小米免费商用五字重 500 分片按需加载），替代 Inter/Outfit/系统回退；JetBrains Mono 等宽保留；视图层 14 处 font-family 统一。
- **报表布局升级（计划/全局综合报告）**：结论先行新布局「品牌头→红黄绿总体判定条→AI 摘要→KPI→分类分析→明细表」；分类分析进邮件/导出（三维度得分卡+问题主机表，全局管线补分类聚合）；趋势纯 SVG 折线图（80/60 参考线+问题柱，无 JS 依赖，邮件/weasyprint 原生渲染）。
- **单次巡检报告告警区行动导向重构**：未解决组优先排序（严重级→持续时长降序），新增状态/持续列，已恢复主机淡化标注，标题显示未解决类数；打印表头跨页重复（table-header-group），长 section 允许跨页+标题绑定首行。
- **Python 版本对齐 + 前端类型清零**：容器镜像 python:3.11→3.12-slim（与本地 venv/CI 对齐，根除 f-string 反斜杠类「本地过容器崩」）；CI gate 从 Dockerfile 读容器版本，venv 不一致自动重建；前端 vue-tsc 30→0（AxiosResponse 解包泛型/索引签名/Map 中间态/无效 tsconfig 选项）。
- **报告渲染测试**：新增 test_report_render.py 18 用例（骨架/转义/空态锁定 + 分类段/SVG/判定条/AI 上移/未解决优先/打印表头断言），全量后端单测 139 passed。
- **容量预测（磁盘/内存耗尽倒计时，run 21 部署验证）**：trend 小时点→日均→最小二乘线性回归外推，保守置信门槛（斜率>0、R²≥0.6、≥4 天样本、≤90 天 horizon，不满足不报）；inspector 对 disk_usage/memory_usage 无论是否开趋势分析都批量取数预测，落 detail.capacity_forecast（pfree 已归一为使用率%）；单次/计划/全局三种报告新增「容量风险预警」段（主机/检查项/当前/增速/预计耗尽天数/耗尽日期/级别：≤7天红·紧急 / ≤30天琥珀·关注 / ≤90天蓝·提示），把巡检从「解释现状」推进到「预告风险」。新增 test_capacity_forecast.py 14 用例，全量 153 passed。

#### 业务视图 P1：可自定义业务链（run 23 部署验证）

- **业务链定义**：迁移 0018 三表（patrol_biz_chains/nodes/edges）——链=业务服务，节点分设备（绑定 Zabbix 主机+多选模板）与应用（绑定检查项），有向依赖边分强/弱（source 依赖 target）。纯定义层，不影响设备巡检。
- **状态传播引擎**（biz_propagation）：强依赖故障必传导（error/critical→critical）、弱依赖致命故障降级 warning、unknown 无数据不染红；根因路径追溯、服务状态取根节点最严重者、服务分沿根因路径短板计分（min）；DAG 环检测。17 单测锁死规则。
- **业务链 API**（/api/v1/business）：6 端点，整体保存支持负数临时 id 映射 + 事务内 diff 增删改 + 环校验 400 回滚；状态现算（设备主机分取最近 completed 任务口径、应用 checks 匹配），列表无 N+1；读 viewer 可、写 operator+。17 API 测试。
- **前端业务视图页**：链卡片列表（状态色/分数/短板节点名）+ SVG 画布（节点拖拽布局/连线手柄/状态着色/根标记）+ Dify 式侧弹编辑器（modal=false 画布保留可见，点节点/边/链设置即切换配置面板）；设备节点主机选择+模板多选+检查项预览，应用节点检查项行编辑；色彩全 var(--c-*) 暗色自适配，与现有 UI 规范统一。
- **验证**：浏览器实测链卡片/画布节点边/侧弹配置/暗色模式全过；vue-tsc 0 错误；全量后端单测 185 passed。

#### 业务视图模型修正：应用节点锚定 Zabbix 监控项 + 监控项级关联（run 25/26 部署验证）

- **应用节点模型修正（迁移 0019）**：应用节点不再是自由逻辑实体，而是 Zabbix 主机上的应用相关监控项选择（app_items [{itemid,key_,name}]，host_id 语义扩展至应用节点）；前端主机必选+监控项多选器（远程清单缓存），旧手填检查项收进高级折叠区兼容。
- **监控项级关联**：BizEdge.item_links [{source_key,target_key}]——target 指定项故障才传导至 source 指定项，未关联项故障不传导（精确因果）；空=节点级整体关联兼容。传播引擎区分自身原始信号与传导做根因归属。
- **应用节点实时信号源（run 26）**：应用监控项若未被巡检模板覆盖，原恒 unknown；补 Zabbix 实时触发器信号（trigger.get+problem.get，有活跃问题取最严重、触发器覆盖未告警=healthy、无触发器保持 unknown），与巡检结果双源逐项取最严重；Zabbix 不可达静默降级。
- **验证**：传播 21 + API 26 测试全绿（含未关联不传导/弱依赖降级/双源取最严重/不可达降级），全量 202 passed。

#### 业务视图 P2：业务巡检计划 + 业务巡检执行 + 业务报告（run 27 部署验证）

- **巡检计划双轨对象（迁移 0020）**：ReportPlan.target_type（templates/chain）+chain_id；InspectionTask.scope+chain_id、InspectionResult.node_id（外键 SET NULL 保留历史）。巡检计划页新建/编辑先选「巡检对象」：设备模板组（原有）或业务链（新增链选择器）。
- **业务巡检执行引擎**（biz_inspection_service）：按链编排——设备节点复用 InspectionEngine 逐模板检查（阈值/趋势/容量全复用，结果补 node_id），应用节点按 app_items 取 Zabbix 实时触发器状态；单节点/模板/主机失败隔离不拖垮整链；无数据 overall_score=None 与设备巡检同语义。
- **业务报告**：generate_plan_report chain 分支——发送 job 到点先执行业务巡检再出报告（手动重跑/调度复用窗口任务）；propagate 算链状态/根因，报告含链状态判定条+节点明细+根因路径+影响面（共享主机的其他业务链）+AI 分析；落 DigestReport(plan_id, trend_json=节点状态快照)。
- **API/前端**：chain 校验（链存在/对象切换清空对侧字段）、_plan_out 补 target_type/chain_id/chain_name；chain 计划 template_ids 空自然不建 per-template job；Plans.vue 巡检对象 radio+链选择器+列表双轨显示+执行预览文案。
- **验证**：业务巡检 20 + chain 计划 7 用例，全量 226 passed；vue-tsc 0；容器确认 0020 列与引擎就绪。业务视角闭环：定义链→监控项级关联→实时状态→业务巡检计划。

### 升级注意

1. 迁移 0016–0020 随 entrypoint 自动执行（0018 业务链三表 / 0019 监控项级字段 / 0020 计划双轨对象，均纯增量无数据风险）。
2. SMTP 现校验证书：自签证书内网网关置 `smtp_tls_mode=off`。
3. 后端容器非 root（uid 1001）：当前代码无写盘路径，如有自定义挂载卷需对应调整权限。
4. 旧「跳过 SSL 验证」开关语义反转（见契约对齐节）。

## v1.9.1 (2026-09-09)

### 安全加固（代码评审修复批次）

- **JWT 默认链路加固**：docker-compose 移除公开弱值兜底，.env.example 示例值清空；
  config fail-fast 拒绝空值/公开示例弱值/长度 <16；deploy.sh 检测弱值/短密钥强制随机重写。
- **角色守卫补齐（viewer 只读落地）**：手动触发巡检、删除任务/综合报告、批量删除、
  `POST /digests/generate`（AI 计费）一律 `require_role("operator")`。
- **敏感面收窄**：`/settings/login-logs` 与 test-zabbix/test-smtp/test-ai 仅 admin；
  企业微信/钉钉 webhook（URL 查询串即凭证）纳入脱敏与"掩码不覆写"集合。
- **登录防暴破加固**：新增来源 IP 维度限流（窗口 10 次），失败文案统一防账号枚举，
  LoginRequest 增加长度边界。
- **单次报告 HTML 全字段转义**：主机名/实例标签/检查名/列头/TOP 行/告警名称与当前值
  共 14 处注入点统一 html.escape（此前仅 unit 转义，存在存储型 XSS 面）。

### 正确性与可靠性

- **删除汇总分析计划顺序修复**：先摘离执行任务（plan_id 置空）再删除计划行，
  消除外键 500（此前 delete 先于 unregister，0013 外键 NO ACTION 必失败）。
- **删除模板保留历史（决策：保留）**：迁移 0016 —— `template_id` 置 NULL + 外键
  ON DELETE SET NULL，历史任务/结果不再被级联清空；删除接口返回保留条数提示。
- **执行失败状态回写**：定时任务 engine.run 返回 FAILED 时，调度状态写 failed 并触发
  失败提醒（此前恒记 success、失败提醒失联）。
- **空跑任务无数据化（决策）**：模板未匹配主机/零结果时任务以 `overall_score=None`
  完成，不再以 0 分污染周/月报与计划报告均分。
- **报告时序加固**：全局周/月报与计划报告改为"先落库后发送"；唯一键冲突（并发重复）
  按幂等成功返回不再重复发信；手动覆盖在窗口无数据时保留既有报告（不再先删后丢）。
- **执行隔离**：主机级 gather(return_exceptions) 与检查项级 try 兜底，单主机/单值
  异常（含 Zabbix NaN/Inf 文本）不再拖垮整轮巡检；`_format_value` 增加有限数值防护。
- **口径修复**：value_map 改为精确匹配（杜绝 "1" 子串误配 "10"）并支持 0 值映射；
  阈值显式 0（如丢包 gt 0）生效；评分级别统一为全站 80/60（正常/告警/严重），
  删除 90/70/60「亚健康」双轨；周/月报注明"统计含手动执行"。

### 性能与工程化

- **周/月报直聚批量取数**：`_period_entries` 由逐日循环（月报约 186 次 SQL）改为
  窗口内 3 次 SQL（任务一次 + 主机/问题按日 GROUP BY 两条），口径不变；迁移 0016
  新增 (status, finished_at) 复合索引。
- **调度防重入**：巡检执行 job 补 max_instances=1 + coalesce（与报告 job 对齐）。
- **AI 链路**：prompt 注入改 `str.replace`（数据含 C0 控制字符时 re.sub 会抛
  bad-escape 导致整份 AI 静默降级）；OpenAI 兼容 URL 已带 /chat/completions 时不再重复追加。
- **SMTP 一致性**：默认端口统一 587；新增 `smtp_tls_mode=off` 支持内网无 STARTTLS 网关
  （默认 required，行为不变）。
- **迁移 0016**：保留历史外键改造 + 复合索引 + 清理存量 `digest_daily_time` 设置行；
  迁移链头更新为 0016。
- **版本统一 v1.9.1**：后端 APP_VERSION/health、README/手册版本头同步。

### 前端（同批）

- 401 会话重置修复（过期后可在站内重新登录）、SetupWizard 预填与"掩码不覆写"修复；
- 全局周/月报详情/抽屉新增 trend_json 逐日趋势呈现，KPI/标签按轨道分流（统计天数）；
- viewer 菜单隐藏、Layout 顶栏死分支修正、导出改下载语义、日期排他边界统一、
  列表截断提示、死代码清理（Tasks.vue 等）、package.json 版本 1.9.x。

### 测试

- 新增 test_review_regressions.py（手动空窗口保留既有报告、值映射精确匹配/0/NaN、
  阈值 0 生效）；thresholds 测试迁移至 80/60 口径；迁移链头断言更新 0016。

## v1.9.0 (2026-09-08)

### 调整（决策：全局综合日报下线，仅保留全局周/月报）

- **背景**：v1.5.0 双轨后，各团队每日已收到「计划日报」（模板组 + 缺失警示 + 异常明细 +
  AI 分析），全局综合日报只是全站模板并集的同构版本，信息不增量且 23:55 晚发；管理价值集中在
  周/月维度的趋势与环比。故下线全局日报，每日报告职责完全交给计划轨。

### 后端

- **digest_service**：删除 `_run_daily` 及全局日报邮件链路；周/月报改为窗口内**逐日直聚**
  巡检任务（`_period_entries`：每天每模板取最近一次，均分/问题/主机/覆盖模板口径与 v1.8.x
  「每日日报 → 周/月报」一致，趋势连续可比），不再依赖日报落库及其 `ai_brief`；新周/月报行
  `child_ids` 为空（v1.9.0 前周/月报的逐日子报告保留为历史钻取）。报告 KPI 首卡改「统计天数」，
  逐日表列名改「覆盖模板」。
- **ai/digest**：趋势 prompt 改述为「逐日直聚统计」并去除日报/AI 简报依赖；计划报告整体分析
  prompt 泛化（去掉「综合日报」字样，适配日/周/月窗口）。
- **调度与设置**：全局报告调度仅注册周报/月报两个 job（`digest_job_specs` 精简）；系统设置移除
  `digest_daily_time` 默认键与校验；`add_digest_jobs` 顺带清理进程内遗留的 `digest_daily` job。
- **接口**：`GET /digests/overview` 移除 `global_daily` 状态（概览回归纯计划轨）；报告列表在
  未显式过滤时隐藏历史全局日报行（`scope=plan`/显式 `period_type=daily` 仍可查存量）；
  `POST /digests/generate` 仅支持 weekly/monthly（daily 请求 400 提示已下线）。
- **存量兼容**：历史全局日报行与旧周/月报附件均保留，仅从默认列表/概览隐藏。

### 前端

- Dashboard「今日报告」卡去掉全局日报状态行，改为提示「全局综合周/月报按周期调度另发」；
  「近期巡检与全局报告」综合报告仅映射周/月报。
- 「巡检报告」页：全局综合报告区过滤仅周报/月报、列名「纳入计划」改「统计天数」、说明文案更新。
- 「系统设置」：全局报告调度卡片移除全局日报行与 `digest_daily_time`。

### 测试

- `test_digest_global` 重构为周/月直聚用例（逐日序列口径、周报判重/覆盖重建、月报窗口、无数据、
  列表隐藏存量日报、overview 无 global_daily）；`test_plan_report` 调度 specs 断言同步精简。

## v1.8.1 (2026-09-08)

### 调整

- **概览页移除「快速操作」卡**：首页聚焦「健康度 → 今日报告 → 趋势」；
  临时巡检入口迁移到「巡检模板」列表操作列（新增「巡检」按钮，行内 loading，
  完成后直达该次报告；禁用模板不可触发），功能无损失。

---

## v1.8.0 (2026-09-08)

### 新增（巡检概览适配双轨报告体系）

- **概览页「今日报告」卡**：启用计划数 / 执行任务数 / 今日应发计划报告份数与逐计划
  发送状态（✓ 已发 / ○ 待发 + 发送时刻）/ 全局日报生成状态与调度时间，
  附「报告中心」「管理计划」快捷入口；数据来自新接口 `GET /api/v1/digests/overview`
  （「今日应发」按启用计划的发送日规则实时判定，实发按 biz_date 去重计数）。
- 概览混排表更名为「近期巡检与全局报告」，消除 v1.5.0 双轨后的语义歧义。
- 回归测试 +1（overview 应发/实发/停用计划不入选/全局未生成回落默认时刻）。

---

## v1.7.0 (2026-09-08)

### 新增

- **全局综合报告调度可配置**（系统设置 → 系统配置 → 「全局报告调度」卡片）：
  日报时刻 `digest_daily_time`（默认 23:55）、周报「周几+时刻」（默认 周一 00:30）、
  月报「几号+时刻」（默认 1 号 00:30，号数限 1~28 防月末歧义）。
  保存即重注册 APScheduler job（replace_existing 幂等，无需重启）；
  后端对提交值做 HH:MM/范围校验，非法直接 400；调度装载改为读库生效，
  读取失败自动回落默认值。仅影响全局综合报告；计划报告时间仍在各计划配置。
- 回归测试 +2（specs 默认/自定义/坏值回落、PUT 校验）。

---

## v1.6.4 (2026-09-08)

### 修复

- **计划报告导出文件中文乱码**：`_render_plan_html` 此前输出 HTML 片段（无
  `<meta charset>`），下载后本地打开无 HTTP 头声明编码，浏览器按 GBK 猜测致乱码；
  改为输出完整 HTML 文档（DOCTYPE + lang + `<meta charset="utf-8">` + title），
  与全局综合报告一致。注：修复前已生成的历史计划报告行仍为旧片段，
  对所在计划重新「立即发送」一次即可覆盖重建。回归断言 +2。

---

## v1.6.3 (2026-09-08)

### 修复（v1.6.2 线上反馈三连）

- **删除计划报 500**：`schedule_jobs.plan_id` 外键指向计划，直接删除触发约束冲突。
  改为先摘离（任务禁用 + `plan_id` 置空 → 成为独立任务，保执行历史）再删计划；
- **计划行内展开看不到任务 / 「独立任务」角标误亮**：`ScheduleOut` 响应模型漏了
  `plan_id` 字段，前端拿到的任务全被当成无归属。补上后展开分组与角标恢复正确；
- 回归测试 2 项（删除摘离行为、ScheduleOut 字段），后端全量 78 项通过。

---

## v1.6.2 (2026-09-08)

### 调整（执行任务改为行内展开）

- 「巡检计划」页的计划关联执行任务由**右侧抽屉**改为**主表行内展开**（el-table expand），
  列表加载后默认全部展开——一眼看到每个计划关联了哪几个执行任务
  （任务名/调度人话+cron/上次/下次/启停/执行/历史/删除），展开区顶部保留编排规则说明；
  无任务时显示「尚未编排」警示。「执行任务」按钮变为展开/收起切换（▴/▾）。
- 「独立任务」仍走页头抽屉（手工/存量兜底）；任务表抽为复用组件
  `PlanTasksTable.vue`（展开区与抽屉共用）。
- E2E PL4/PL5 适配行内展开断言（默认可见/收起切换），全量 13/13。

---

## v1.6.1 (2026-09-08)

### 新增（报告↔记录钻取，方案A）

- 巡检报告页「计划报告」与「全局综合报告」每行新增「**记录**」：抽屉展示该报告
  引用的原始巡检记录，点击行直达单次报告（TaskDetail），形成「汇报 → 细看」动线；
  巡检记录段保留，继续承担排障/批量导出职责。
  - 计划轨：直接消费报告快照 `trend_json`（含 task_id），并按「计划模板集 − 报告覆盖集」
    反推缺失模板给出补跑指引；全局轨：按报告统计窗口拉取全部已完成任务（含同模板多次）。
  - 纯前端 + 既有接口，零后端/数据库变更。
- E2E 新增 PL6（钻取行渲染/缺失反推/直达单次报告），全量 13/13。

---

## v1.6.0 (2026-09-08)

### 新增

- **计划发送日多选**：weekly 计划可勾选多个周几（如「每周三、五都发」）、
  monthly 可勾选多个号数（如「每月 1、15 号」）；迁移 `0015` 将
  `patrol_report_plans.day_of_week/day_of_month` 由标量升级为 JSON 数组
  （存量单值自动转 `[v]`，接口兼容标量入参）。
- 多发送日采用**周期累计**口径：同一周期内每个发送日各出一份「周期起点 ~ 当次发送时刻」
  的报告（如周三份覆盖周一~周三，周五份覆盖周一~周五）；计划报告判重键相应
  统一为 `(period_type, 发送日, plan_id)`——每计划每天至多一份，多日互不冲突。
  执行任务自动编排在所有勾选日各自到点执行（错峰规则不变）。

---

## v1.5.1 (2026-09-08)

### 调整（界面合并）

- **「执行任务明细」页并入「巡检计划」页抽屉**：计划行操作新增「执行任务（N）」，
  抽屉内展示该计划自动编排的任务（调度人话化/上次下次执行/启停/手动执行/历史/删除）；
  页头新增「独立任务」入口（带角标计数）承接未归属计划的手工/存量任务，
  并提示迁移方式。旧路由 `/schedules` 重定向到 `/plans`（书签兼容），独立页移除。

---

## v1.5.0 (2026-09-08)

汇总分析计划改造：计划面向汇报、执行面向采集、AI 只在报告顶层做一次。无存量兼容，干净切换。**含破坏性迁移 0013/0014，升级前必须备份 `patrol_*` 表。**完整设计见 [docs/汇总分析计划改造方案.md](汇总分析计划改造方案.md)。

### 新增

- **汇总分析计划**（新表 `patrol_report_plans`，迁移 `0013`）：一个计划 = 一组巡检模板 + 汇总周期（日/周/月）+ 发送时刻 + 收件人/渠道；新路由 `/api/v1/report-plans` CRUD（重名拦截、模板存在性、时间/渠道校验、跨计划模板引用提示）。
- **执行任务自动编排**：保存计划即按「发送时刻 − 提前量（默认 60min）+ 每模板 2min 错峰」自动创建/更新执行任务（`schedule_jobs.plan_id` 标记归属）；模板移除/计划停用→任务禁用不删（保执行历史）；周/月计划只在发送日执行。
- **计划报告管线**（`plan_report_service`）：到点为每个计划汇总窗口内各模板**最近一次成功巡检**（daily=当天，weekly/monthly=自然周期），生成一份精简报告（KPI + 模板得分表环比 + 异常 Top 明细 + 缺失模板红标警示），AI 只做一次整体分析（失败降级静态）；落库 `DigestReport(plan_id>0)`，`UNIQUE(period_type, biz_date, plan_id)` 库级判重，调度重入跳过、手动覆盖重建；email（HTML 正文无附件）/企微/钉钉多渠道。全缺失不静默：仍发送并首屏警示。
- **双轨报告**（决策：管理层+团队）：全局综合报告 `plan_id=0` 保留并升级为**直聚当天全部巡检任务**（不再经子日报）；收件人 = 启用计划 email 并集去重 + 系统设置 `global_digest_recipients`（管理层补充地址，可选）。`/digests` 新增 `scope=global(默认)/plan/all` 与 `plan_id` 过滤。
- **前端**：新「巡检计划」页（模板多选/周期/提前量预览/立即发送/启停/报告入口）；报告页三段式（巡检记录→计划报告→全局综合报告）；计划报告详情页；旧定时任务页降级为只读+启停的「执行任务明细」。
- 手动触发：`POST /api/v1/report-plans/{id}/run` 立即生成并发送计划报告。

### 不兼容变更

- **单次巡检全面去 AI**（迁移 `0014` DROP `patrol_inspection_tasks.ai_overview`）：不再逐检查项生成建议、不再有报告 AI 概览；删除 `/reports/generate-suggestions`、`/api/v1/ai/*`、`ai/overview.py`、`periodic_aggregator.py`；历史 `patrol_inspection_suggestions` 表保留只读。**Zabbix 当前问题面板的按需 AI 分析保留不变。**
- **子日报体系废除**（迁移 `0014` DROP `patrol_periodic_report_tasks`）：综合报告邮件不再携带附件；`/digests/{id}/attachment/{child_id}` 仅对周/月报历史日报保留；daily 详情 children 恒为空。
- **执行期通知取消**：`schedule_jobs` 的 `notify_*/report_*` 5 列由 `0014` DROP；巡检成功不再发任何邮件（完整报告由计划到点统一发送）；仅保留**执行失败一行提醒**（走所属计划渠道，系统设置 `exec_fail_notify=false` 可关）；旧定时任务上的收件配置不自动搬迁（无存量兼容），升级后请在「巡检计划」页重新建立计划。
- 行为窗口：升级到管理员建好首个计划之前，周期报告完全静默（只有巡检照常执行），建议在工作日窗口内完成配置。

### 测试

- 后端新增 24 项单测（计划 CRUD 9 / 计划管线 11 / 全局直聚 4），全量 76 项通过（另有 6 项人工走查默认跳过）；E2E 新增 plans.spec 4 项，全量 11/11 通过。

---

## v1.4.0 (2026-09-08)

登录页初始账密提示 + 强制首登改密服务端兑现。

### 新增

- **登录页初始账密提示**：公开接口 `GET /api/v1/auth/default-credentials`，仅当「种子管理员存在、未改密（`must_change_password`）且当前哈希仍匹配 `.env` 种子密码」时返回账号密码，登录页展示提示框；改密成功、管理员重置、禁用账号或启动时未配置 `PATROL_ADMIN_PASSWORD` 任一命中，提示自动消失，不留任何痕迹。
- **巡检向导顺序调整**：登录成功后「强制改密」优先于「首次配置向导」（向导页需调认证接口，未改密前会被 403 拦截）。

### 修复/增强

- **强制首登改密从前端约定升级为服务端强制**：`get_current_user` 对 `must_change_password` 账号除白名单（自助改密 `/auth/users/me/password`、会话探测 `/auth/verify`、登出 `/auth/logout`）外一律 403「首次登录必须先修改初始密码」；此前仅前端路由守卫拦截，直连 API 可绕过。
- 新增后端单测 `tests/test_auth_default_creds.py`（9 项）覆盖上述两类判定。

> 安全说明：初始密码仅在「尚未改密」的短暂窗口内经公开接口下发，属于部署引导期的权衡；完成首登改密后接口即返回 `available=false`，生产环境请及时改密。

---

## v1.3.0 (2026-09-08)

综合报告（日报/周报/月报）体系重构 + 分类聚合分析（Phase 2）。**含不兼容变更，升级前请备份 `patrol_*` 表。**

### 新增

- **综合报告体系**（替换旧的逐计划周期报告逻辑）
  - 新增 `patrol_digest_reports` 表（迁移 `0010`）：日报汇总当天所有子日报统计，周报/月报汇总周期内所有综合日报。
  - 新增服务 `services/digest_service.py`（流水线编排）与 `services/ai/digest.py`（AI 综合分析 / 趋势分析）。
  - 新增路由 `/api/v1/digests`：列表（周期类型 + 日期筛选 + 分页）、详情、导出 HTML、子报告附件下载、手动生成、单条/批量删除。
  - 调度：日报每天 23:55、周报每周一 00:30、月报每月 1 日 00:30，由 `SchedulerService.add_digest_jobs` 统一注册；与单次巡检执行解耦，避免每执行一次巡检就重复发送。
  - 邮件：正文为综合报告，各子报告以 HTML 附件附后；收件人为所有参与计划的 `notify_target` 合并去重，沿用定时任务现有配置，无需额外配置。
  - 前端：报告页新增综合报告列表与详情查看（`Reports.vue`），综合报告详情页（`DigestReport.vue`）与概览页入口（`Dashboard.vue`）。

- **分类聚合分析（Phase 2）**
  - 新增服务 `services/category_aggregator.py`：沿用评分体系的 infra（基础设施）/ service（服务可用性）/ capacity（容量风险）三维度，跨计划、跨主机聚合巡检结果，输出各分类得分、主机统计、突出问题。
  - 综合报告表新增 `category_json` 列（迁移 `0012`）：独立于 AI，无论 AI 是否启用都生成并落库；分类聚合失败时自动降级，不影响报告主流程。
  - AI prompt 优先使用分类维度数据；AI 不可用时静态兑底仍展示分类概览。
  - 前端：报告抽屉与详情页展示分类分析卡片，点击展开分类详情抽屉（得分/严重度分布/关注主机/突出问题）；评分颜色（`useScoreColor`）与时间格式化（`useTimeFormat`）抽为统一 composable。

- **Zabbix 当前问题面板组件化**：从 `Reports.vue` 提取为独立组件 `ZabbixProblemsPanel.vue`（噪音折叠/聚合分析/AI 缓存策略，逻辑不变）。

- **子报告附件支持在线预览**：`GET /digests/{id}/attachment/{child_id}` 新增 `inline=1` 参数（默认仍为下载）。

- **恢复「巡检记录」列表区**：报告页顶部保留单次巡检报告列表（勾选批量导出 zip / 批量删除 / 单条 HTML·PDF·JSON 导出），系 v1.3.0 重写 `Reports.vue` 时误删的 v1.2.1 既有能力，本次恢复（E2E 用例 R1 守护）。

### 修复

- **综合日报跨零点重复生成 / 次日丢失**（迁移 `0011`）
  - 现象：判重原依据 `created_at >= 当天0点`，而 `created_at` 是**落库时刻**。日报由 23:55 调度触发，若 AI 分析耗时跨过零点，落库时刻进入次日 —— 当天日报被判定为「不存在」而重复生成一份（数据窗口相同）；次日 23:55 调度时反而命中这份跨零点记录直接跳过，导致次日日报丢失。
  - 修复：改按业务日期 `biz_date` 判重（日报 = 触发日，周/月报 = 周期起始日），该值在流水线启动时确定、不随落库时刻漂移；并在库层面加 `UNIQUE(period_type, biz_date)` 兜底，即使应用层判重被绕过也不会产生重复。
  - 升级：迁移自动回填历史 `biz_date`（daily 取 `date_end::date`，weekly/monthly 取 `date_start::date`）并去重，同一业务日期仅保留 id 最大的一条。
- **周期报告按模板过滤巡检数据**：`generate_periodic_html` / `build_periodic_report` 增加 `template_id` 过滤，确保每个巡检计划的周期报告只包含该计划关联模板的巡检数据（`77bef34`）。
- **报告邮件 CSS 内联**：使用 `premailer` 内联 HTML 报告样式，修复 163/Gmail 等 Webmail 删除 `<style>` 标签导致的样式丢失（`77bef34`）。
- **概览页多处修正**：综合报告不再伪造 `warning_count`（避免与 `total_issues` 双重计数）；最新得分卡片只取巡检任务；趋势图 resize 监听器随组件卸载清理，防主题切换重建时泄漏。
- **Zabbix 面板 AI 失败兑底文案截断**：组件提取时误将「AI 分析失败，请检查系统设置中的 AI 模型配置」简写为「AI 分析失败」，已恢复完整提示。
- **E2E 套件修复（7/7 通过）**：登录页占位符断言同步为「账号」；F2/F3/F4/F6 断言从逐条（eventid/「条」）口径更新为现行的聚合组级（name/「组」）口径；R1 适配新版报告页结构。

### 不兼容变更

- 删除废弃表 `patrol_periodic_reports`（旧的逐计划周期报告配置，从未接入定时调度），同时移除 `patrol_periodic_report_tasks.config_id` 列及其外键。旧配置数据随表移除，**升级前请备份 `patrol_*` 表**。
- `PeriodicReportTask` 语义变更：由「可单独发送 AI 分析的周期报告」变为「纯统计子日报快照」——不再单独做 AI 分析、不单独发送，仅作为综合日报的邮件附件与详情页下载项；`ai_overview` 列保留但恒为空。
- 未升主版本号（未到 v2.0.0）的原因：被删除的配置表从未接入生产调度路径，无实际功能回退影响；现有巡检、模板、定时任务、单次报告等核心能力均无破坏性改动。

### 文档

- README 版本对齐（原标注 v1.1.0，与实际代码严重脱节），新增综合报告模块说明与工作机制（触发时间、收件人、AI 降级、判重依据），并补充迁移 `0010`/`0011` 的升级注意项。

---

## v1.2.1 (2026-08-04)

### 新增/增强
- **巡检任务列表**：`GET /api/v1/inspections/tasks` 支持分页与筛选（触发方式、模板名称模糊搜索、起止日期范围）。
- **周期报告实例列表**：支持分页与筛选（周期类型、配置名称模糊搜索、起止日期范围），并批量附带配置名称。
- **报告页（Reports）**：Zabbix 噪音告警抽屉布局优化（两行布局 `zbx-noise-head`），AI 分析交互与缓存逻辑完善。
- **定时任务页（Schedules）**：表单编辑/重置逻辑补全（含 `report_period` 重置）。

### 修复
- **AI 分析 prompt 断句**：面板态无当前值时省略「当前值」片段，避免出现「当前值 ，」的断句。
- **报告邮件兼容性**：使用 `premailer` 将 HTML 报告 CSS 内联，修复 163/Gmail 等 Webmail 删除 `<style>` 标签导致的样式丢失。
- **灰盒测试**：`test_ai_analyze_contract` 客户端超时由 15s 放宽至 70s，避免真实 LLM 调用（后端 `ai_timeout=60`）被误判为 ReadTimeout。

### 仓库维护
- 清理历史遗留文件：`patrol-deploy.tar.gz`、`zabbix-patrol-offline-install-2026-07-29/` 离线安装残留。
- 新增《用户操作手册》（docs/用户操作手册.md）。

---

## v1.1.0 (2026-07-27)

镜像包：`patrol-images-latest.tar`（前端含本版本全部变更）。

### 新增
- **首次登录配置向导**
  - 后端新增 `GET /api/v1/settings/setup-complete`，依据 `setup_wizard_done` 配置项与 Zabbix API 凭据是否已配置，计算 `needs_setup`。
  - 前端新增 `/setup-wizard` 路由与 `SetupWizard.vue` 页面。
  - 登录成功后若 `needs_setup=true`，先引导进入配置向导（配置 Zabbix API 凭据等），完成或跳过后返回原目标页；已配置完成则正常进入系统。

### 修复
- **退出登录后未跳转登录页**
  - 现象：点击用户菜单「退出登录」后仍停留在已登录界面。
  - 根因：`Layout.vue` 的 `handleCommand` 未 `await` 即调用 `authStore.logout()`（async 函数），导致 `router.push('/login')` 在 token 被清空**之前**执行；此时路由守卫判定 `isLoggedIn` 仍为真，将跳转重定向回 dashboard。
  - 修复：`await authStore.logout()` 完成（token 已清空）后再 `router.push('/login')`，路由守卫不再拦截，正常回到登录页。

### 部署/运维
- `.env` 新增 `PATROL_SETUP_WIZARD_DONE` 配置项（对应后端 `setup_wizard_done`），控制是否需要引导首次登录向导。

---

## v1.0.0

基础版本：巡检概览、巡检模板、巡检记录、定时任务、系统设置、智能分析（趋势基线 / 健康度评分 / 偏离告警），以及本地账号认证体系（迁移 `0007_local_auth`：密码哈希、强制改密、审计日志）。
