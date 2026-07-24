# 架构设计：zabbix-patrol AI 功能重启（接全链）

> 版本：v1.0
> 日期：2026-07-23
> 作者：架构师 高见远（Gao）
> 阶段：AI 功能真正重启（接全链）
> 语言：简体中文

---

## 0. 背景对齐与代码现状关键发现

本设计基于对真实代码的研读，以下发现直接决定了方案的「复用优先、零迁移」走向：

1. **`InspectionSuggestion` 模型已具备按 `result_id` 关联的能力**（`backend/app/models/models.py` :307-316）：
   - `result_id` 为 `Integer` + `ForeignKey(patrol_inspection_results.id)` 且 **`unique=True`**；
   - 含 `suggestion: Text`、`source: String(20)`（默认 `'ai'`）、`generated_at`。
   - 结论：**直接复用该表，无需新增列/表/迁移**，仅新增「按 `result_id` 关联 + `source='ai'`」的使用方式。
2. **`issue_service.build_recent_issues` 已带 AI join 逻辑**（`backend/app/services/issue_service.py` :158-173），但当前会**用 AI 文本覆盖 `suggestion` 字段**。本期改为：**保留模板规则 `suggestion` 不变，新增独立字段 `ai_suggestion`**。
3. **`AIProvider` / `OpenAICompatibleProvider.chat_completion` 已落地**（`backend/app/services/ai/provider.py`），内联 `httpx`，零新依赖。
4. **触发点确认有两处**（`engine.run()` 之后各自编排）：
   - 手动：`routers/inspections.run_inspection`（:22-43）→ `inspection_service.run_inspection_with_notify`；
   - 定时：`services/scheduler_service._execute_inspection`（:88-157）。
   两处均在 `InspectionTask` + `InspectionResult` 落库后，可统一插入「fire-and-forget 异步触发」。
5. **`Settings.vue` 已有 AI 设置表单 + 「测试连接」按钮**（`frontend/src/views/Settings.vue` :374-395），调后端 `/settings/test-ai`；该端点当前用裸 `httpx` 探测，本期对齐到 `OpenAICompatibleProvider`。
6. **`/generate-suggestions` 死端点契约已正确**（读 `result_ids`，`backend/app/routers/reports.py` :168-269），仅无前端调用方、且为同步生成。

---

## 1. 实现方案与框架选型

### 1.1 核心难点
- AI 调用慢且不可控（外部 LLM），必须**不阻塞**巡检/报告主流程（G2）。
- AI 可能整体或单条失败，必须**优雅降级、零数据污染**（G3 / 刀二）。
- 手动巡检与周期报告需**共用同一生成逻辑**，避免双份实现（P1-2）。

### 1.2 框架与库选型（零新依赖）
- **复用**：`AIProvider` / `OpenAICompatibleProvider`（内联 `httpx`）、`InspectionSuggestion` 表、`SystemSetting` 配置。
- **异步机制选型**：`asyncio.create_task(...)` + **进程内任务状态注册表（模块级 `dict`）**。
  - 理由：项目为**单容器单进程** FastAPI 部署，请求在事件循环内执行，`asyncio.create_task` 可在响应返回后继续跑后台协程，无需引入 Celery/RQ/Redis 等额外依赖与组件。
  - 后台任务内**自建 `SessionLocal()`** 会话（调用方会话已关闭），生成完即关闭。
  - 假设/局限（非阻塞本期）：单进程部署下注册表有效；若后续扩为多 worker/多副本，注册表需换为共享存储（如 Redis / DB 状态列），届时仅替换注册表实现，接口不变。

### 1.3 架构模式
沿用现有「**service 层收口 + 路由薄层**」：AI 生成逻辑下沉到 `services/ai/tasks.py`；路由只做触发/查询/透传。

---

## 2. 文件列表（新增 / 改造）

### 新增文件
| 相对路径 | 说明 |
| --- | --- |
| `backend/app/services/ai/tasks.py` | **AI 异步任务层**：`AISuggestionTaskRegistry`（进程内状态字典）、`BriefSuggestionGenerator`（单条 brief 生成，调 `AIProvider.chat_completion`，刀二 guard）、`load_ai_config(db)`、`enqueue_task_suggestions(task_id)`、`enqueue_result_suggestions(result_ids)`、`_generate_for_result(...)` |
| `backend/app/routers/ai.py` | **AI 任务状态查询端点** `GET /api/v1/ai/suggestions/status?result_ids=...`（P2-1） |

### 改造文件
| 相对路径 | 改造点 |
| --- | --- |
| `backend/app/services/issue_service.py` | `build_recent_issues`：join `InspectionSuggestion(source='ai')` 带出 `ai_suggestion`；**保留模板 `suggestion` 不变** |
| `backend/app/schemas/schemas.py` | `InspectionResultOut` 新增可选 `ai_suggestion: str = ""`（P2-3 任务详情用；近期列表为 dict 直接加键，无需改 Pydantic） |
| `backend/app/routers/reports.py` | `get_recent_issues` 透传新字段（dict 天然透传）；`/generate-suggestions` 改造为「按 `result_ids` 手动异步重算」（P2-2） |
| `backend/app/routers/inspections.py` | `run_inspection`：在 `engine.run()` 之后 `asyncio.create_task(enqueue_task_suggestions(task.id))` 手动触发 |
| `backend/app/services/inspection_service.py` | 抽出一个通用 `trigger_ai_suggestions(task_id)` 封装（手动/定时两处复用），或在 router/scheduler 直接调用 `tasks.enqueue_*` |
| `backend/app/services/scheduler_service.py` | `_execute_inspection`：在 `engine.run()` 之后插入同一异步触发（双触发之一） |
| `backend/app/routers/settings.py` | `test-ai`：连通性探测改用 `OpenAICompatibleProvider.chat_completion`（对齐 provider，P2-4） |
| `backend/app/services/report_service.py` | `generate_html`：join `InspectionSuggestion` 注入每条告警 AI 建议（Q4 单报告；周期聚合报告复用同一 join，经 `source_result_id` 关联） |
| `frontend/src/views/Reports.vue` | 近期问题列表**逐行渲染 AI 建议小字**（新增渲染分支，P0-1 UI） |
| `frontend/src/views/Settings.vue` | 基本不动；后端 `test-ai` 对齐后「测试连接」即对齐 provider（P2-4） |

> 说明：`InspectionSuggestion` 模型**不改造**（已满足），仅复用。

---

## 3. 数据结构和接口（类图 Mermaid）

```mermaid
classDiagram
    class InspectionResult {
        +int id
        +int task_id
        +str host_name
        +str check_name
        +str current_value
        +str unit
        +Severity severity
    }
    class InspectionSuggestion {
        +int id
        +int result_id
        +str suggestion
        +str source
        +datetime generated_at
    }
    class InspectionTask {
        +int id
        +str template_name
    }
    class AIProvider {
        <<abstract>>
        +chat_completion(messages, **opts) str
    }
    class OpenAICompatibleProvider {
        +chat_completion(messages, **opts) str
    }
    class BriefSuggestionGenerator {
        +str api_url
        +str api_key
        +str model
        +generate_one(result_data) str|None
    }
    class AISuggestionTaskRegistry {
        -dict _store
        +mark_pending(result_id)
        +mark_done(result_id)
        +mark_failed(result_id)
        +get_status(result_ids) dict
    }
    class AISuggestionTasks {
        +load_ai_config(db) dict|None
        +enqueue_task_suggestions(task_id) None
        +enqueue_result_suggestions(result_ids) None
        +_generate_for_result(db, result, cfg) None
    }
    class IssueService {
        +build_recent_issues(db, user, limit) List~dict~
    }
    class InspectionService {
        +run_inspection_with_notify(db, user, template, task, schedule_job_id) None
        +trigger_ai_suggestions(task_id) None
    }
    class ReportService {
        +generate_html(task, results, ...) str
    }
    class ReportsRouter {
        +get_recent_issues(limit) List
        +regenerate_suggestions(result_ids) dict
    }
    class AISuggestionRouter {
        +get_status(result_ids) dict
    }

    InspectionResult "1" --> "0..1" InspectionSuggestion : result_id (unique)
    AIProvider <|-- OpenAICompatibleProvider
    BriefSuggestionGenerator ..> AIProvider : uses
    AISuggestionTasks ..> BriefSuggestionGenerator : uses
    AISuggestionTasks ..> AISuggestionTaskRegistry : updates
    AISuggestionTasks ..> InspectionSuggestion : writes (source='ai', upsert)
    IssueService ..> InspectionSuggestion : reads (join, source='ai')
    InspectionService ..> AISuggestionTasks : triggers (async)
    ReportService ..> InspectionSuggestion : reads (join, optional)
    ReportsRouter ..> IssueService : calls
    ReportsRouter ..> AISuggestionTasks : calls (regenerate)
    AISuggestionRouter ..> AISuggestionTaskRegistry : reads
```

---

## 4. 程序调用流程（时序图 Mermaid）

### 4.1 手动巡检触发 + 列表读取渲染（全链路）

```mermaid
sequenceDiagram
    autonumber
    actor U as 用户/前端
    participant RI as inspections.run_inspection
    participant ENG as InspectionEngine
    participant INSP as inspection_service
    participant TASKS as ai/tasks.enqueue_task_suggestions
    participant REG as AISuggestionTaskRegistry
    participant GEN as BriefSuggestionGenerator
    participant PROV as OpenAICompatibleProvider
    participant SUG as InspectionSuggestion(DB)

    U->>RI: POST /inspections/run/{template_id}
    RI->>ENG: run(template, db)
    ENG-->>RI: InspectionTask (+InspectionResults)
    RI->>INSP: run_inspection_with_notify(...)  %% 报告/通知编排
    RI->>TASKS: asyncio.create_task(enqueue_task_suggestions(task.id))  %% fire-and-forget
    RI-->>U: 200 InspectionTaskOut  %% 主流程不等待 AI

    Note over TASKS,SUG: 后台异步（不阻塞主流程）
    TASKS->>TASKS: 新 SessionLocal()
    TASKS->>TASKS: load_ai_config(db) → 未启用/无 key 则直接 return
    TASKS->>TASKS: query results (severity in warning/error/critical)
    loop 每条结果 r
        TASKS->>REG: mark_pending(r.id)
        TASKS->>GEN: asyncio.create_task(_generate_for_result(r))
    end

    Note over GEN,SUG: 每结果独立后台任务
    GEN->>PROV: chat_completion(brief_prompt, max_tokens=80)
    alt 成功
        PROV-->>GEN: 建议文本
        GEN->>SUG: upsert InspectionSuggestion(source='ai', result_id=r.id, suggestion=截断60字)
        GEN->>REG: mark_done(r.id)
    else 失败（刀二 guard）
        PROV--xGEN: 异常
        GEN->>REG: mark_failed(r.id)
        Note right of GEN: 不写 source='ai'，不污染数据
    end
```

```mermaid
sequenceDiagram
    autonumber
    actor U as 前端 Reports.vue
    participant API as /reports/recent-issues
    participant ISS as issue_service.build_recent_issues
    participant SUG as InspectionSuggestion(DB)
    U->>API: GET /reports/recent-issues?limit=30
    API->>ISS: build_recent_issues(db, user, limit)
    ISS->>ISS: 巡检阈值告警 + Zabbix 告警 去重合并
    ISS->>SUG: query InspectionSuggestion WHERE source='ai' AND result_id IN (patrol_ids)
    SUG-->>ISS: {result_id: suggestion}
    loop 每条近期问题（非 zabbix）
        ISS->>ISS: 保留模板 suggestion；有 AI 则 ai_suggestion=文本，否则 ""
    end
    ISS-->>API: List[dict] 含 ai_suggestion 字段
    API-->>U: 渲染每行 AI 建议小字
```

### 4.2 周期报告触发链路

```mermaid
sequenceDiagram
    autonumber
    participant SCH as scheduler_service._execute_inspection
    participant ENG as InspectionEngine
    participant TASKS as ai/tasks.enqueue_task_suggestions
    participant REP as report_service.build_periodic_report
    SCH->>ENG: run(template, db)
    ENG-->>SCH: task + results
    SCH->>TASKS: asyncio.create_task(enqueue_task_suggestions(task.id))  %% 双触发之一
    SCH->>REP: build_periodic_report + notify  %% 报告立即生成（AI 建议可能稍后补齐）
    Note right of REP: 周期/单报告 HTML 渲染时 join InspectionSuggestion（可用时显示）
```

### 4.3 AI 任务状态查询（P2-1）

```mermaid
sequenceDiagram
    autonumber
    actor O as 运维/前端(可选)
    participant API as /ai/suggestions/status
    participant REG as AISuggestionTaskRegistry
    O->>API: GET /ai/suggestions/status?result_ids=1,2,3
    API->>REG: get_status(result_ids)
    REG-->>API: {result_id: pending|done|failed}
    API-->>O: {statuses: {...}}
```

---

## 5. 任务列表（有序、含依赖、按实现顺序）

> 按「关注点」分 5 个顶层任务（每个顶层任务覆盖若干 PRD 子项），实现顺序 T1→T2→T3→T4→T5。

### T1 — 数据契约与读路径（P0-2） ｜ 优先级 P0 ｜ 依赖：无
- 确认 `InspectionSuggestion` 复用（result_id unique + source='ai' 可用，**不改造模型**）。
- `schemas.py`：`InspectionResultOut` 新增可选 `ai_suggestion: str = ""`（供 P2-3 任务详情）；近期列表为 dict 直接加键，无需改 Pydantic。
- `issue_service.py` `build_recent_issues`：
  - join `InspectionSuggestion WHERE source='ai' AND result_id IN (patrol_ids)`；
  - **新增 `ai_suggestion` 字段**（有则填文本，否则 `""`）；**保留模板 `suggestion` 不变**；
  - 维持 `suggestion_source`（有 AI 标记 `ai`，否则 `template`/`""`）向后兼容。
- 源文件：`backend/app/models/models.py`（仅确认）、`backend/app/schemas/schemas.py`、`backend/app/services/issue_service.py`。

### T2 — AI 异步任务层（P1-1 + P2-1） ｜ 优先级 P1 ｜ 依赖：T1
- `services/ai/tasks.py` 新增：
  - `AISuggestionTaskRegistry`：模块级 `dict`，状态 `pending`/`done`/`failed`，方法 `mark_pending/mark_done/mark_failed/get_status`。
  - `BriefSuggestionGenerator(api_url, api_key, model, ...)`：`generate_one(result_data) -> str|None`，构造单条 brief prompt（见共享知识 Q2），调 `OpenAICompatibleProvider.chat_completion`，**try/except 刀二 guard**，失败返回 `None`。
  - `load_ai_config(db)`：读 `SystemSetting`（ai_enabled/ai_api_url/ai_api_key/ai_model/ai_temperature/ai_max_tokens/ai_timeout），未启用或无 key 返回 `None`。
  - `enqueue_task_suggestions(task_id)` / `enqueue_result_suggestions(result_ids)`：自建 `SessionLocal`，过滤 `severity in (warning,error,critical)`，逐条 `mark_pending` + `asyncio.create_task(_generate_for_result)`；`_generate_for_result` 内 upsert `InspectionSuggestion(source='ai', result_id, suggestion=截断60字)`，成功 `mark_done`、失败 `mark_failed` 且不写库。
- `routers/ai.py` 新增：`GET /api/v1/ai/suggestions/status?result_ids=...` 返回状态字典。
- 源文件：`backend/app/services/ai/tasks.py`、`backend/app/routers/ai.py`、`backend/app/services/ai/provider.py`（复用）。

### T3 — 双触发编排（P1-2 + P1-3） ｜ 优先级 P1 ｜ 依赖：T2
- `routers/inspections.py` `run_inspection`：`engine.run()` 之后 `asyncio.create_task(enqueue_task_suggestions(task.id))`（手动触发）。
- `services/scheduler_service.py` `_execute_inspection`：`engine.run()` 之后插入同一异步触发（定时触发）。
- 可选在 `inspection_service.py` 抽 `trigger_ai_suggestions(task_id)` 统一封装，两处复用。
- 降级一致性：异步路径失败同样**不写 `source='ai'`**、异常降级（由 T2 的 guard 保证）。
- 源文件：`backend/app/routers/inspections.py`、`backend/app/services/scheduler_service.py`、`backend/app/services/inspection_service.py`、`backend/app/services/ai/tasks.py`（调用）。

### T4 — 前端展示（P0-1 + P2-4） ｜ 优先级 P0 ｜ 依赖：T1
- `Reports.vue`：近期问题列表**逐行渲染 AI 建议小字**——左侧浅色「AI」徽标 + 右侧一句式文本；`ai_suggestion` 为空时显「AI 暂不可用」或整行不显示；**绝不**影响同行的其他列（问题名、主机、告警次数等）。
- `Settings.vue`：基本不动；后端 `test-ai` 对齐 `OpenAICompatibleProvider` 后，「测试连接」即与 provider 真实校验对齐（P2-4）。
- 源文件：`frontend/src/views/Reports.vue`、`frontend/src/views/Settings.vue`、`backend/app/routers/settings.py`（test-ai 改造）。

### T5 — 死端点处置 + 报告 HTML（P2-2 + Q4 + P2-3 报告侧） ｜ 优先级 P2 ｜ 依赖：T2、T1
- `routers/reports.py` `/generate-suggestions`：**改造为「按 `result_ids` 手动异步重算」**——接收 `result_ids`，调用 `enqueue_result_suggestions(result_ids)`（fire-and-forget），返回 `{success:true, queued:n}`；修正原「前端按钮已移除」注释，明确为手动/脚本重算入口（修复契约错位，核心路径仍是巡检自动带）。
- `services/report_service.py` `generate_html`：join `InspectionSuggestion(source='ai')` 注入每条告警 AI 建议（单报告）；周期聚合报告（`generate_periodic_html`）在合成 `synth_results` 时携带 `source_result_id`（最新真实结果 id），`generate_html` 据此 join，使周期报告同源展示（Q4）。
- 源文件：`backend/app/routers/reports.py`、`backend/app/services/report_service.py`。

> 依赖关系图（Mermaid）：
> ```mermaid
> graph TD
>   T1[T1 数据契约与读路径] --> T2[T2 AI 异步任务层]
>   T1 --> T4[T4 前端展示]
>   T2 --> T3[T3 双触发编排]
>   T2 --> T5[T5 死端点+报告HTML]
>   T1 --> T5
> ```

---

## 6. 依赖包列表

**零新增依赖。** 全部复用既有：`fastapi`、`sqlalchemy`、`httpx`、`pydantic`（后端），`vue3`/`vite`/`element-plus`（前端），以及已落地的 `app.services.ai.provider.OpenAICompatibleProvider`。本期不引入 Celery/RQ/Redis/向量库等任何新组件。

---

## 7. 共享知识（跨文件约定）

- **字段命名**：建议字段固定为 `ai_suggestion`（字符串，空串 `""` 表示未生成/不可用）；近期列表 dict 新增此键，`InspectionResultOut` 新增可选 `ai_suggestion: str = ""`。
- **source 常量**：写入 `InspectionSuggestion.source` 固定 `"ai"`；读取侧一律过滤 `source == 'ai'`（避免混用模板建议）。
- **状态枚举（注册表，仅进程内、非持久化）**：`pending` / `done` / `failed`，用于状态查询端点。
- **降级硬约束（刀二延续）**：AI 整次/单条失败 → **绝不**写入 `source='ai'` 记录；异常由 `BriefSuggestionGenerator`/provider 调用处 `try/except` 包裹，返回 `None` 并 `mark_failed`。
- **生成范围**：仅 `severity in (warning, error, critical)` 的 `InspectionResult`（对齐 `build_recent_issues` 口径），健康/恢复类不生成。
- **建议长度/格式（Q2）**：一句式中文 **≤ 60 字**，超出硬截断到 60 字（不加省略号，避免渲染抖动）；单条直接返回文本，不要求 JSON 数组。
- **异步触发约定**：统一 `asyncio.create_task(enqueue_...)`（fire-and-forget），主流程不 `await`；后台任务自建 `SessionLocal()`（调用方会话已关闭）。
- **幂等 upsert**：按 `result_id` 先查后更/插（避免 `unique` 约束冲突，尤其手动重算场景）。
- **DB 不迁移**：复用 `InspectionSuggestion` 表，不新增列/表。
- **配置来源**：AI 配置全部读 `SystemSetting`（ai_enabled / ai_api_url / ai_api_key / ai_model / ai_temperature / ai_max_tokens / ai_timeout），本期不新增配置键。
- **brief prompt 模板（建议）**：
  `你是一名资深IT运维专家。针对下面这一条巡检告警，给出一句简洁、可操作的处理建议（中文，不超过60字，不要解释、不要序号）。\n告警：[{severity}] {host_name} — {check_name}：{current_value}{unit}`
  调用 `chat_completion(messages=[{role:"user", content: prompt}], max_tokens=80, temperature=0.2)`。

---

## 8. 待明确事项：Q1–Q5 默认决策

| 问题 | 默认决策（架构师定） | 说明 |
| --- | --- | --- |
| **Q1 生成时机** | **批量异步生成写入库，列表直接 join 读取** | 契合 G2 不阻塞 + 列表零改动读取；巡检/报告返回后后台补生成，前端列表读库即得。 |
| **Q2 长度/格式** | **一句话处置建议，中文 ≤ 60 字，超出截断** | 单条直接返回文本（非 JSON 数组），硬截断到 60 字。 |
| **Q3 生成范围** | **仅 problem/告警级（warning/error/critical）** | 健康/恢复类不生成；与 `build_recent_issues` 口径一致。 |
| **Q4 周期报告 HTML** | **展示**：单报告 `generate_html` 注入 AI 建议；周期聚合报告复用同一 join（经 `source_result_id` 关联最新真实结果） | 首次生成时因异步可能暂缺，后续查看补齐——属预期降级，不阻塞。 |
| **Q5 死端点处置** | **改造 `/generate-suggestions` 为「按 `result_ids` 手动异步重算」端点**（fire-and-forget，修复契约），不新增前端按钮（P2 可选）；核心路径仍是巡检自动带 | 替代「直接删除」方案：保留重算/重试能力，成本极低。 |

### 需用户确认（可选，不阻塞本期）
1. 是否要在前端 `Reports.vue` 之外，给「手动重算」加触发按钮（P2-2 UI）？——默认**不加**，端点保留供脚本/运维使用。
2. 周期报告 HTML 是否**必须首生成即带 AI**？——受异步限制无法 100% 保证首生成即带，仅能保证「后续查看/导出时带」。若业务强需求首生成即带，需把周期报告生成改为「等待 AI 建议完成后再渲染」（会牺牲 G2 不阻塞，不建议）。

---

## 9. 降级红线与刀二防护确认（必须保留）

- **刀二防护（AI 重启前 P1）已闭环**，本期不破坏：
  - `ai_analyzer.analyze()` 异常有降级兜底（仍保留既有总览分析路径）。
  - 本期新增的 `BriefSuggestionGenerator.generate_one` 同样以 `try/except` 包裹 provider 调用，失败返回 `None` → **不写 `source='ai'`**。
- **硬约束**：任何 AI 失败路径，**绝不**把失败结果落库为 `InspectionSuggestion(source='ai')`；既不污染近期列表，也不误导后续排查。
- 既有的「AI 整次失败不落库」逻辑（原 `reports.py` 的 `if not analyzer.last_status()["ok"]` 守卫）在异步化后转化为「单条失败不写库」语义，等效且更细粒度。

---

## 10. 验收映射（需求 → 任务）

| PRD | 覆盖任务 |
| --- | --- |
| P0-1 每条近期告警内联 AI 建议 | T1（字段）、T4（渲染） |
| P0-2 生成+落库+join | T1（join）、T2（生成落库）、T3（触发） |
| P0-3 降级合规（刀二） | T2（guard）、T3（一致性）、§9 |
| P1-1 异步任务层 | T2 |
| P1-2 双触发入口 | T3 |
| P1-3 降级一致性 | T2、T3、§9 |
| P2-1 状态查询端点 | T2（registry + routers/ai.py） |
| P2-2 死端点处置 | T5 |
| P2-3 TaskDetail 展示（可选） | T1（schema 字段）、T5（join，可选渲染） |
| P2-4 测试连接↔provider 对齐 | T4（settings.test-ai 改造） |
| Q4 周期报告 HTML | T5 |
