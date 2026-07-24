# 架构抽象铺垫：增量架构设计 + 任务分解（zabbix-patrol 后端重构）

> 路径基址：`backend/app/`；纯设计产出，未改任何文件。主理人 5 项默认决策全部采纳。

## 1. 实现方案与框架选型
本次为后端技术债务清理，**零新增第三方依赖**，复用既有 FastAPI + httpx 栈，以纯 Python（`abc.ABC`/`dataclass`）手写轻量抽象，符合最小变更原则。

分层边界（收口方向）：
- **router 层**（`routers/*`）：仅做参数校验、鉴权、HTTP 封装与响应序列化，剥离内联业务编排与直连 httpx。
- **service 层**（`services/*`）：承载业务逻辑（健康分标签、近期问题聚合、巡检编排），作为 router 的唯一编排出口。
- **`services/ai/` 包**：承载 AI 协议抽象（`AIProvider`）与 RAG 可插拔骨架，与具体供应商解耦。

## 2. 文件列表（相对路径，基址 `backend/app/`）
【新增】
- `services/ai/__init__.py`
- `services/ai/provider.py` — `AIProvider`(ABC) + `OpenAICompatibleProvider`
- `services/ai/rag/__init__.py`
- `services/ai/rag/base.py` — `RetrievalService`(ABC) + `NoOpRetrieval`
- `services/thresholds.py` — `SCORE_LEVELS` + `get_health_score_level()`
- `services/issue_service.py` — `build_recent_issues()` 下沉点

【改造】
- `services/ai_analyzer.py` — 持有 `AIProvider`；删模块级 `LATEST_AI_STATUS`
- `routers/reports.py` — `get_health_score`/`get_recent_issues` 改调 service；`generate-suggestions` 加注释
- `routers/inspections.py` — `run_inspection` 编排下沉
- `services/health_scorer.py`（可选）— 引用 `SCORE_LEVELS` 对齐标签

## 3. 数据结构与接口（类图）
```mermaid
classDiagram
    class AIProvider {
        <<abstract>>
        +chat_completion(messages: list~dict~, **opts) str*
    }
    class OpenAICompatibleProvider {
        -api_url: str
        -api_key: str
        -model: str
        -timeout: int
        +chat_completion(messages, **opts) str
    }
    class AIAnalyzer {
        -_provider: AIProvider
        -_last_status: dict
        +__init__(api_url, api_key, model)
        +analyze(task_summary, alerts, host_metrics) str
        +analyze_suggestions(problems) list
        +last_status() dict
        -_build_prompt() str
        -_markdown_to_html(s) str
        -_parse_suggestions(s) list
        -_normalize_suggestions(list) list
    }
    class RetrievalService {
        <<abstract>>
        +retrieve(query: str, **opts) list~str~*
        +augment(prompt: str, contexts: list~str~) str*
    }
    class NoOpRetrieval {
        +retrieve(query, **opts) list~str~
        +augment(prompt, contexts) str
    }
    class IssueService {
        +build_recent_issues(db, user, limit) list~dict~
    }
    class Thresholds {
        <<module>>
        +SCORE_LEVELS: list~tuple~ = [(90,健康),(70,亚健康),(60,告警)]
        +get_health_score_level(score: int) str
    }
    AIProvider <|-- OpenAICompatibleProvider
    RetrievalService <|-- NoOpRetrieval
    AIAnalyzer o-- AIProvider
    AIAnalyzer ..> NoOpRetrieval : 可注入(默认无副作用)
    IssueService ..> Thresholds : 引用
```

关键签名说明：
- `AIProvider(ABC)`：`async def chat_completion(self, messages: list[dict], **opts) -> str`
- `OpenAICompatibleProvider(AIProvider)`：持有 `api_url/api_key/model/timeout`，内联 httpx（从 ai_analyzer 搬）
- `AIAnalyzer`：**构造签名不变**（仍接 `api_url/api_key/model`，内部 `self._provider = OpenAICompatibleProvider(...)`），纯逻辑 `_build_prompt/_markdown_to_html/_parse_suggestions/_normalize_suggestions` 保留；`analyze/analyze_suggestions` 改调 `provider.chat_completion`；仅保留实例级 `_last_status`，删 `_record_status` 中全局 `update()`（调用方 guard 不受影响）
- `RetrievalService(ABC)`：`retrieve(query)->list[str]`、`augment(prompt, contexts)->str`；`NoOpRetrieval` 返回 `[]`/原样
- `SCORE_LEVELS = [(90,"健康"),(70,"亚健康"),(60,"告警")]`；`get_health_score_level(score:int)->str`（低于 60 返 "严重"）
- `build_recent_issues(db, user, limit) -> list[dict]`

## 4. 程序调用流程（时序图）
```mermaid
sequenceDiagram
    participant R as routers/reports.py
    participant S as IssueService
    participant DB as Database
    participant Z as Zabbix API
    participant T as thresholds
    R->>S: build_recent_issues(db, user, limit)
    S->>DB: 查7天内 warning/error/critical(去重,SEV_RANK)
    S->>Z: httpx 拉 event.get 告警
    Z-->>S: events
    S->>DB: InspectionSuggestion 缓存查
    S->>T: get_health_score_level(score)
    S-->>R: list[dict](含 severity_label/suggestion_source)
```
```mermaid
sequenceDiagram
    participant R as routers/settings.py
    participant A as AIAnalyzer
    participant P as OpenAICompatibleProvider
    participant H as httpx
    R->>A: analyze(sample_summary, sample_alerts, sample_metrics)
    A->>A: _build_prompt(...)
    A->>P: chat_completion(messages)
    P->>H: AsyncClient.post(/chat/completions)
    H-->>P: choices[0].message.content
    P-->>A: str
    A->>A: _markdown_to_html(content)
    A-->>R: html str
```
变化核心：router→service→(ai_analyzer→AIProvider→httpx) 链路收口，router 不再直连 httpx / 硬编码阈值。

## 5. 任务列表（有序 + 依赖，按实现顺序）
- **T1 建 `services/ai/` 包（provider + rag 骨架）** ｜ 依赖：无 ｜ P0
- **T2 重构 `ai_analyzer` 持有 provider + 消除全局态** ｜ 依赖：T1 ｜ P0
- **T3 新增 `thresholds.py` + `get_health_score_level` 下沉** ｜ 依赖：无（可与 T1 并行）｜ P0
- **T4 `recent_issues` 下沉 `issue_service`** ｜ 依赖：T3（引用阈值）｜ P1
- **T5 `run_inspection` 编排下沉 + `health_scorer` 引用阈值** ｜ 依赖：T3 ｜ P1
- **T6 前端阈值同步（确认有常量时）** ｜ 依赖：T3 ｜ P2
- **T7 `/generate-suggestions` 注释标注（AI 重启预留）** ｜ 依赖：无 ｜ P2
- **T8 单元测试（provider/rag/thresholds/issue_service）** ｜ 依赖：T1–T5 ｜ P1

## 6. 依赖包列表
**无新增第三方依赖**。httpx（既有）继续承载 AI / Zabbix HTTP 调用。

## 7. 共享知识（跨文件约定）
- 阈值常量**唯一来源**：`services/thresholds.py` 的 `SCORE_LEVELS`；`get_health_score` 必须引用，禁止再硬编码 90/70/60。
- `SEVERITY_SCORE`（severity→score）与 `SCORE_LEVELS`（score→label）维度不同，二者并存，均在本节注明，避免误合并。
- `AIProvider` 契约：`chat_completion(messages, **opts) -> str`；`messages` 为 OpenAI chat 格式 `[{role, content}]`；返回纯文本 str。
- `last_status()` 仅实例级，模块级全局态已废除；`reports.py:398` 的 `analyzer.last_status()["ok"]` guard 行为不变。
- `build_recent_issues` 返回 dict schema 须与前端消费字段一致：`id / severity / severity_label / description / host_name / check_name / current_value / task_name / task_id / alert_count / suggestion / suggestion_source`。

## 8. 待明确事项
1. **前端阈值常量是否真实存在需工程师确认**：代码 Review 提及前端硬编码 80/60，但落点未定。grep 线索：`frontend/src` 搜 `80`/`60`/`健康`/`亚健康`。确认存在则走 T6 同步；不存在则设计标注"无需前端改动"。
2. `health_scorer.py` 是否需引用 `SCORE_LEVELS`：其 `calculate()` 仅产分数，标签统一由 `get_health_score_level` 给出，故 health_scorer 可不动，列为可选改造（T5 内可选步骤）。
3. 与主理人默认决策无分歧；RAG 真实库接入留待后续迭代，本次仅留 `NoOpRetrieval` 无副作用骨架。
