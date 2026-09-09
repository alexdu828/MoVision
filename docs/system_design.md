# 巡检报告精简 —— 系统架构设计 + 任务拆解

> ⚠️ **历史设计快照**：正文引用的旧报告/通知函数与行号已随 v1.5.0~v1.9.1 迭代失效，仅作历史决策留档，勿按此实施。


> 架构师：高见远（software-architect）｜基于 PRD 三痛点（邮件去重 P0 / 报告告警指标 P1 / 移动端自适应 P2）
> 代码基线：`/Users/skyrim/Documents/解决方案/统一监控/03-部署安装/一键部署_7.4/zabbix-patrol`（本地；远程 `root@10.10.60.78:/opt/zabbix/patrol` 为唯一真相源）

---

## 0. 三个关键未知数确认（读真实代码：文件:行号）

### A. 告警/问题数据模型字段 —— ❌ 缺字段，需改计算逻辑（不必迁移 DB）

定位：`backend/app/models/models.py`

| 所需字段 | 是否存在 | 现状 |
|---|---|---|
| `duration`（持续时间） | ❌ | 无；`InspectionResult` 仅 `checked_at` |
| `resolved_at` / `resolution_time`（解决时间） | ❌ | 无对应字段 |
| `triggered_at` / `created_at`（触发时间） | ⚠️ 间接 | `InspectionResult.checked_at`（DateTime，line 218）≈ 触发时间 |
| `status` / `is_resolved`（是否解决） | ❌ | 无；`severity` 只有 healthy/warning/error/critical（line 205） |

核心模型（告警即"巡检单项结果"）：
- `InspectionResult`（models.py:183-220）：`host_name, check_name, severity, checked_at, current_value, unit, task_id`，**无 resolved/status/duration**。
- `PeriodicReportTask`（models.py:284-304）：仅聚合计数 `total_issues / recovered_count`，**无逐条触发/解决时间**。
- `PeriodicAggregator`（periodic_aggregator.py:42-57）：靠 `(host_name, check_name)` 去重，`recovered` = 同一 key 先非健康后出现 `healthy` 的**计数**（仅数字，不记录时间）。

**结论（决定 R-02/R-03 落地方式）**：
> 不是"前端直接取数"。但**不必改数据模型 / 不必做 DB 迁移**——`解决时间 / 持续时间 / 是否解决` 可在**报告生成时基于已有的 `checked_at` 跨区间推导**（详见 §3）。本期采用"生成时计算"方案，零迁移、低风险。

---

### B. 邮件去重调用点 —— ✅ 定位精确，最小改动 1 行判断

`dispatch_notify`（一行摘要）调用点共 **2 处**：
1. **`backend/app/services/scheduler_service.py:125`** —— 定时巡检路径（`_execute_inspection`）。**这就是 P0 要去重的重复发送点**。
2. **`backend/app/routers/inspections.py:50`** —— 手动立即巡检路径。**按口径 B 保留不动**。

周期正式报告发送点（保留）：
- `scheduler_service.py:133-136`：`build_periodic_report(...)` + `notify_periodic_report(...)`（定时周期报告）。
- `routers/periodic_reports.py:205-206`：手动"立即生成周期报告"端点（同样只发正式报告，无一行摘要）。

**最小改动方案（P0）**：在 `scheduler_service.py:122` 把
```python
if schedule_job:                       # 原
```
改为
```python
if schedule_job and not schedule_job.report_period:   # 仅当未配置周期报告时才发一行摘要
```
即：定时任务若带 `report_period`（周期报告场景）→ 跳过 `dispatch_notify`，只由 `notify_periodic_report` 发正式 HTML 报告；不带 `report_period` 的定时任务 / 手动巡检 → 仍发一行摘要（口径 B 保留）。

> 周期报告 `notify_periodic_report`（report_service.py:548-582）本身覆盖 email/wechat/dingtalk 三渠道，故砍掉 `dispatch_notify` 后**各渠道均不再重复**，去重彻底。

---

### C. 报告前端形态 —— ⚠️ "报告界面"是后端渲染的 HTML，不是 Vue 组件

- **报告查看组件不是 Vue**：`Reports.vue`（`frontend/src/views/Reports.vue`，路由 `/reports`，router/index.ts:53-57）是**报告列表 / 管理页**（KPI 卡 + 表格 + "近期问题"表）。
- **真正的"报告界面"（含顶部指标卡 + 告警列表）是后端 `ReportService.generate_html` / `generate_periodic_html` 生成的 HTML**，经 `previewWithAuth()` 在**独立预览窗口**打开（`Reports.vue:234-248` 调 `/api/v1/reports/export/{id}?fmt=html` 或 `/periodic/{id}`）。
- `frontend/src/components/` **目录为空** → 顶部卡片、告警表格**不是被其它页面复用的共用组件**，均内联在 `report_service.py` 的 HTML 模板里。

**结论（决定 R-02/R-03/R-04 落在哪层）**：
> P1 的"告警列表加列 + MTTR 卡"、P2 的"移动端自适应"——**主体都在后端 `report_service.py` 的 HTML/CSS**（因为是邮件正文 & 预览界面）。前端 `Reports.vue` 仅需补"列表页自身响应式"（次要）。所以本期**前端 Vue 改动极小**，后端 HTML 改动为主。

---

## 1. 实现方案 + 框架选型

沿用现有技术栈，**不引入新框架 / 新依赖**。三块改动分层：

| 需求 | 落点层 | 文件 | 改动性质 |
|---|---|---|---|
| P0 邮件去重 | 后端·调度 | `scheduler_service.py` | 1 行条件判断（最小改动） |
| P1 告警指标（持续时间/解决时间/MTTR） | 后端·报告生成 | `report_service.py`（+ `periodic_aggregator.py` 可选） | 新增"生成时计算"逻辑，无 DB 迁移 |
| P1 UI 加列 + MTTR 卡 | 后端·报告 HTML | `report_service.py.generate_html` | HTML 表格增两列 + 顶部增 1 卡 |
| P2 移动端自适应 | 后端·报告 HTML + 前端列表页 | `report_service.py` CSS + `Reports.vue` | 新增 `@media(max-width:768px)`，最小 375px |

**架构模式**：保持现有"后端生成 HTML 报告 + 前端预览/管理"模式，不做 SPA 内嵌报告组件（避免回归放大）。

---

## 2. 文件列表（精确到相对路径）

### 后端（必改）
| 文件 | 改动 |
|---|---|
| `backend/app/services/scheduler_service.py` | P0：① line 122 加 `not schedule_job.report_period` 判断，跳过 `dispatch_notify` |
| `backend/app/services/report_service.py` | P1+P2：② 新增 `compute_report_alerts()`；③ `generate_periodic_html` 透传告警 DTO + `mttr`；④ `generate_html` 加 `report_alerts`/`mttr` 参数、告警表增两列、顶部增 MTTR 卡；⑤ 新增 `@media(max-width:768px)` 响应式 CSS |
| `backend/app/services/periodic_aggregator.py` | P1 可选：若需在聚合层直接产出每组的 `first_seen/resolved_at` 时间戳（与 `compute_report_alerts` 二选一；建议用 `compute_report_alerts` 以免动聚合契约） |

### 后端（不改，仅引用/确认）
| 文件 | 说明 |
|---|---|
| `backend/app/routers/inspections.py` | 手动路径 `dispatch_notify`（line 50）**保留** |
| `backend/app/routers/reports.py` | 报告导出/预览端点（无需改） |
| `backend/app/models/models.py` | **本期不迁移**；`InspectionResult.checked_at` 作为触发时间来源 |

### 前端（次要改）
| 文件 | 改动 |
|---|---|
| `frontend/src/views/Reports.vue` | P2：列表/卡片栅格在 ≤768px 改为单列、表格横向滚动（报告预览界面本身已是后端 HTML，自适应在后端做） |

### 无需新增依赖（见 §6）

---

## 3. 数据结构和接口

### 3.1 现状数据模型（节选，确认无所需字段）
见 `class-diagram.mermaid`：`InspectionResult` 仅有 `checked_at`；无 `duration/resolved_at/triggered_at/status`。

### 3.2 新增：报告告警 DTO（计算结构，非 DB 表）
在报告生成时由 `compute_report_alerts(results)` 产出，**不落库**：

```python
@dataclass
class ReportAlertDTO:
    host_name: str
    check_name: str
    severity: str                 # warning/error/critical
    triggered_at: datetime        # 该(host,check)首次出现非健康的 checked_at
    resolved_at: datetime | None  # 其后首次出现 healthy 的 checked_at；否则 None
    is_resolved: bool             # resolved_at is not None
    duration_hours: float         # resolved: (resolved_at-triggered_at).hours
                                   #   unresolved: (now-triggered_at).hours（生成时刻为"当前"）
    current_value: str
    unit: str
```

### 3.3 计算规则（口径 D / E 落地）
- 按 `(host_name, check_name)` 对区间内 `InspectionResult` 按 `checked_at` 排序：
  - `triggered_at` = 首个 `severity ∈ {warning,error,critical}` 的 `checked_at`。
  - `resolved_at` = `triggered_at` 之后首个 `severity == healthy` 的 `checked_at`；无则 `None`。
  - `is_resolved = resolved_at is not None`。
  - `duration_hours` = `(resolved_at or now − triggered_at)` 的小时数，保留 1 位小数。
- **MTTR** = `mean(duration_hours for 已解决项)`，单位小时、保留 1 位小数；无已解决项 → `"—"`。
- 单次巡检报告（`generate_html` 直接传 `results`，无跨时间） ：每条告警 `triggered_at=checked_at, resolved_at=None`，MTTR=`"—"`。

### 3.4 报告详情 API 需补充返回的字段
当前报告以 HTML/JSON 文件流返回（`routers/reports.py`）。**本期不新增独立 API**；如需前端/外部消费，建议在 `generate_json` 与 `/reports/periodic/{id}?fmt=json` 的 `summary_json` 中补充：
- `mttr: float | "—"`
- `alerts[]` 每项补充 `triggered_at, resolved_at, is_resolved, duration_hours`

（仅供联调/扩展；核心交付仍由后端 HTML 直接渲染，不强制。）

---

## 4. 程序调用流程（时序图）

见 `sequence-diagram.mermaid`（含两张图）：
1. **定时报告生成 → 去重发送**（P0）：`report_period` 非空时跳过 `dispatch_notify`。
2. **报告生成 → 计算 MTTR/持续时间**（P1+P2）：`compute_report_alerts` → `generate_html` 渲染两列 + MTTR 卡 → 响应式 HTML。

---

## 5. 任务列表（有序、含依赖、按实现顺序）

> 遵循硬性约束：≤5 个任务、按依赖排序。本期后端 HTML 为主，前端仅列表页响应式。
> 注：原讨论稿把"数据模型/前端加列/前端卡/前端响应式"拆 6 项；因报告界面是后端 HTML，"加列/MTTR 卡/响应式"实为后端 HTML 任务，已合并收敛至 4 项。

| TaskID | 任务名 | 源文件 | 依赖 | 优先级 |
|---|---|---|---|---|
| **T1** | 定时周期报告邮件去重（P0） | `backend/app/services/scheduler_service.py` | 无 | P0 |
| **T2** | 报告告警指标计算：持续时间/解决时间/MTTR（P1，数据层） | `backend/app/services/report_service.py`（新增 `compute_report_alerts` + `generate_html`/`generate_periodic_html` 入参）、`backend/app/services/periodic_aggregator.py`（可选，复用现成 `recovered` 逻辑推导）、`backend/app/schemas/schemas.py`（如补充 JSON DTO） | T1 | P1 |
| **T3** | 报告 HTML UI：告警列表加「持续时间/解决时间」列 + 顶部 MTTR 卡（P1） | `backend/app/services/report_service.py`（`generate_html` 表格 + 顶部 summary-cards） | T2 | P1 |
| **T4** | 移动端自适应（P2）：报告 HTML 响应式 + 列表页响应式 | `backend/app/services/report_service.py`（新增 `@media(max-width:768px)`，最小 375px）、`frontend/src/views/Reports.vue`（栅格单列 / 表格滚动） | T3 | P2 |

**实现顺序**：T1（先止血 P0）→ T2（算数据）→ T3（渲染列/卡）→ T4（响应式收尾）。
**回归范围**：T1 仅影响定时周期报告的邮件（手动路径不变）；T2–T4 仅改动 `report_service.py` 内联 HTML 与 `Reports.vue` 列表页，无共用组件波及（components 为空），回归面小。

---

## 6. 依赖包列表

**预计无需新增任何依赖**（已确认）：
- 后端：FastAPI、SQLAlchemy、APScheduler、weasyprint（已在 `_send_report_email` 使用）、httpx —— 均现成。
- 前端：Vue3、Element Plus、vue-router —— 均现成。
- 计算 `duration/MTTR`、响应式 CSS 均用标准库 / 原生 CSS，无新库。

---

## 7. 共享知识（跨文件约定）

- **时间格式**：存储/接口用 ISO 8601（`checked_at` 等）；展示用 `YYYY-MM-DD HH:MM:SS`。
- **字段命名**（snake_case）：`triggered_at`、`resolved_at`、`is_resolved`、`duration_hours`、`mttr`。
- **MTTR 计算放后端**：在 `compute_report_alerts` / `generate_periodic_html` 计算，前端只渲染；无已解决项显示 `"—"`。
- **未解决持续时间"实时"**：以**报告生成时刻**为"当前时间"（预览每次重新生成即近似实时；邮件以发送时刻为准）——符合口径 E。
- **单位/精度**：持续时间、MTTR 均以**小时**计、保留 **1 位小数**；无值/未解决显示 `"—"`。
- **邮件去重硬编码**（口径 F）：以 `schedule_job.report_period` 非空为唯一判定，不加配置开关。
- **响应式断点**（口径 G）：CSS 断点 `≤768px`，最小适配宽 `375px`；卡片纵向堆叠、正文 `≥14px`、关键数值 `≥18px`；告警/矩阵表格移动端横向滚动或卡片化。

---

## 8. 待明确事项（仅代码无法确认 / 需主理人拍板）

1. **「已解决」的口径**：本期按"同一 `(host,check)` 在区间内先非健康、后出现 healthy"推导 `resolved_at`（基于现有 `checked_at`）。若主理人要求以 **Zabbix event 的 resolve 时间** 为准（更精确但需对接 Zabbix event API），需调整 `compute_report_alerts` 数据源 → **请确认口径**。
2. **是否要持久化 `resolved_at`**：本期"生成时计算"零迁移即可满足报告需求。若未来需在"近期问题"列表（`/reports/recent-issues`）或跨报告查询"已解决"状态，则须给 `InspectionResult` 增 `resolved_at` 列（不在本期，后续可议）。
3. **去重失败回退**：T1 改动后，若周期报告生成抛异常（scheduler_service.py:138 回滚），该周期将**既不发一行摘要也不发正式报告**。是否需要"周期报告失败 → 回退发 `dispatch_notify`"作为兜底？建议保持"只发正式报告"的简单语义，但请主理人确认是否要兜底。
4. **远程复核提示**：本地 `report_service.py` 经阅读**完整、未损坏**（与"曾被损坏"预警不符，可能已修复或本地滞后）；但远程为唯一真相源，建议主理人**远程 `diff` 复核** `scheduler_service.py`、`report_service.py`、`inspections.py` 三文件与本地是否一致后再发版。

---

## 附：核心证据（文件:行号速查）

- A：`models.py:183-220`（InspectionResult 无 resolved/duration/status）、`models.py:284-304`（PeriodicReportTask 仅计数）、`periodic_aggregator.py:42-57`（recovered 仅计数）。
- B：`scheduler_service.py:122-127`（去重点，改 line 122 条件）、`scheduler_service.py:130-140`（保留正式报告）、`inspections.py:47-52`（手动路径保留）。
- C：`router/index.ts:53-57`（/reports 路由）、`Reports.vue:234-248`（previewWithAuth 开 HTML 预览）、`report_service.py:17-389`（generate_html 内联顶部卡+告警表）、`components/` 空目录。
