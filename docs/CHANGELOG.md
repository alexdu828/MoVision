# 变更记录 (Changelog)

本项目遵循 [语义化版本](https://semver.org/lang/zh-CN/) (SemVer)：`主版本.次版本.修订号`。
新增功能 → 次版本号 +1；仅修复 → 修订号 +1；不兼容变更 → 主版本号 +1。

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
