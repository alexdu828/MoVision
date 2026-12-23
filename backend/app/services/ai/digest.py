"""报告层 AI 分析（v1.9.0：计划报告整体分析 / 全局周月报趋势分析）。

v1.5.0 起本模块是巡检报告链路唯一的 AI 出口（Zabbix 面板按需分析除外）；
v1.9.0 全局综合日报下线后：
- generate_daily_digest_overview：对「汇总分析计划」当期统计做整体综合分析
  （计划报告唯一调用方；全局日报已下线，不再共用）；
- generate_trend_digest_overview：对全局周/月报窗口内的**逐日直聚统计**做
  总体分析 + 详细趋势分析（不再依赖每日日报及其 ai_brief）。

实现要点：
- 直接使用 OpenAICompatibleProvider.chat_completion，自行构造 prompt（不走 AIAnalyzer.analyze
  的固定任务分析模板）；
- AI 返回 Markdown，复用 AIAnalyzer._markdown_to_html 做白名单标签消毒后转 HTML 片段，
  与巡检概览的渲染/安全策略保持一致；
- AI 未启用 / 缺 api_key / 调用失败均返回 None，由 digest_service 静态汇总兜底，不阻断邮件发送。
"""
import json
import logging
import re
from typing import Optional

from app.models.models import SystemSetting

logger = logging.getLogger(__name__)

# ─── 默认 Prompt（可被 SystemSetting 覆盖）────────────────────────────────────

# ── 计划日报：单日快照 + 当班处置 ─────────────────────────────
DEFAULT_PROMPT_DIGEST_DAILY = """你是资深 IT 运维专家。以下是某个巡检计划/业务链上一自然日的汇总（JSON：
totals 为当日模板最近一次巡检汇总，categories 为分类聚合（如提供），anomaly_summary 为六类异常与主机/模板/检查类型/指标 Top N，
score_detail 为五维健康评分（可用性/性能/容量/硬件/告警，含权重/覆盖/强制降级），
trend_risks 为七类趋势风险（含 source/algorithm/native_function/fallback_reason/confidence），
top_issues 为当班异常明细，missing_templates 为当日未成功执行的模板；业务链报告另含 chain 节点与影响面
快照；业务链 nodes 中 score_participates=true 的节点是参与服务分计算的重点节点，top_issues 中
score_participates=false 表示该异常来自不参与评分的节点，分析时优先聚焦参与评分节点）。
请生成**单日运维快报**，分析视角聚焦“上一周期发生了什么、今天当班要处理什么”，
不要写成周期总结。

## 整体结论
2-3 句话概括当日系统整体健康状态，点明最需立即处理的领域和缺失模板的影响。

## 今日处置重点
按优先级列出 3-5 项今天应立即处理的动作，逐项写明：主机/模板、具体检查项和当前值、
为什么紧急、建议动作。若数据中无异常，明确说明无需紧急处置。

## 分类与五维健康分析
对**每个有数据的分类维度**，分别给出：
1. 该维度的健康状态判定（{score_boundary_text}）及依据
2. 该维度下最突出的 1-2 个问题（具体主机、具体指标、具体值）
3. 该维度今日可执行的处置建议

## 跨领域关联
分析同一主机跨维度告警、容量风险叠加资源压力、服务不可用由底层资源引起等关联；
对每条关联发现给出验证方法和今日处置建议。

## 24-48 小时风险预警
基于当日数据特征，预判未来 24-48 小时可能恶化的风险点，并给出观察指标。

要求：
- 不要编造数据中没有的内容
- 用具体数值支撑每个结论
- unknown 表示数据陈旧或无判定，不可当作健康或异常；须在结论或覆盖缺口中明确说明
- 返回 Markdown 格式

数据：
{digest_input}"""

# ── 计划周报：周度趋势 + 复发治理 ─────────────────────────────
DEFAULT_PROMPT_PLAN_WEEKLY = """你是资深 IT 运维专家。以下是某个巡检计划上一完整自然周的汇总数据（JSON：
totals 为本周统计，prev_period 为上周对照，daily_series 为逐日序列
（date/avg_score/total_issues/covered_templates/runs），template_rows 为各模板最近结果、
周环比与本周执行次数，categories 为分类聚合，anomaly_summary 为六类异常与 Top N，
trend_risks 为七类趋势风险（含预测来源与置信度），top_issues 为异常明细，missing_templates
为本周未成功执行的模板）。请生成**团队周度运维复盘**。分析视角必须区别于单日快报：
重点是周内趋势、反复出现的问题和下周治理，不要只复述最近一次模板快照。

## 本周结论
概括本周整体健康度、均分周环比和问题规模变化，点明改善最明显和最需警惕的领域；
说明模板覆盖/缺失对结论可信度的影响。

## 周内走势
基于 daily_series 分析本周逐日得分、问题数、覆盖模板数和执行次数的变化：
指出异常日、拐点、持续恶化或恢复的区间，并结合 categories/template_rows 解释可能原因。
数据缺失的日期不要虚构数值。

## 反复与持续问题
归纳本周跨日或跨模板反复出现的问题（主机、检查项、分类），区分偶发异常与持续/复发风险；
对复发问题说明可能根因和需要验证的证据。

## 分类与跨领域关联
按分类维度给出本周健康状态和最突出的 1-2 个问题（具体主机、指标、数值）；
分析跨维度关联异常及验证方法。

## 下周行动清单
按优先级列出下周应完成的治理/巡检改进动作，包含责任方向（模板/主机/分类）、
预期验证指标和复查时点。

要求：
- 只使用数据中出现的字段和数值，不编造
- 用具体数值支撑结论
- unknown 表示数据陈旧或无判定，不可当作健康或异常；须在结论或覆盖缺口中明确说明
- 返回 Markdown 格式

数据：
{digest_input}"""

# ── 计划月报：月度稳定性 + 容量与长期改进 ───────────────────────
DEFAULT_PROMPT_PLAN_MONTHLY = """你是资深 IT 运维专家。以下是某个巡检计划上一完整自然月的汇总数据（JSON：
totals 为月度统计，prev_period 为上月对照，weekly_series 为按自然周汇总的走势
（week_start/avg_score/total_issues/runs/days），template_rows 为各模板最近结果、
月环比与本月执行次数，categories 为分类聚合，anomaly_summary 为六类异常与 Top N，
trend_risks 为七类趋势风险（含预测来源与置信度），capacity_forecasts 为容量耗尽预测，
missing_templates 为整月未成功执行的模板）。请生成**团队月度运维复盘**。
分析视角面向月度稳定性和下月规划：重点看长期趋势、慢性问题、容量与管理改进，
不要逐日播报，也不要重复周报式清单。

## 月度结论
概括本月整体稳定性、均分月环比、问题规模和模板覆盖情况；点明本月最重要的结构性变化。

## 月度走势（按周）
基于 weekly_series 分析各周得分、问题数与执行次数的变化，识别持续低位、月末恶化
或恢复的区间；说明数据覆盖是否足以支撑结论，缺失周不要虚构。

## 慢性问题与结构性风险
归纳本月反复出现或长期未收敛的问题（模板、主机、检查项），区分单次波动与慢性风险；
说明其可能根因、影响范围和需要持续跟踪的指标。

## 容量与资源风险
结合 capacity_forecasts（若无则为空）和容量分类数据，评估未来需关注的资源耗尽风险；
按紧迫程度给出扩容/清理/优化建议。没有预测数据时明确说明，不推测具体天数。

## 五维健康、分类与跨领域关联
结合 score_dimensions 与分类维度给出月度健康状态和最突出的问题；分析跨维度关联异常和验证方法。

## 下月改进目标
给出 3-5 项可衡量的下月改进目标或治理动作，写清预期指标和验证方式。

要求：
- 只使用数据中出现的字段和数值，不编造
- 用具体数值支撑结论
- unknown 表示数据陈旧或无判定，不可当作健康或异常；须在结论或覆盖缺口中明确说明
- 返回 Markdown 格式

数据：
{digest_input}"""

# ── 全局周报：跨团队态势与协调 ────────────────────────────────
DEFAULT_PROMPT_GLOBAL_WEEKLY = """你是资深 IT 运维专家。以下是本{period_label}全站巡检的逐日直聚统计（JSON：
totals 为全站汇总，prev_period 为上期对照，daily_series 为逐日序列，categories 为分类聚合
（含各类最差主机和 top_issues），anomaly_summary 为六类异常与 Top N，
trend_risks 为七类趋势风险，score_dimensions 为五维健康评分均值）。数据覆盖全部团队/模板的已完成巡检。请生成**全站周度
运行态势**，面向运维负责人和跨团队协调，分析视角聚焦本周整体走势、热点集中领域和
需要跨团队配合的动作，不要只罗列单日快照。

## 本周全站态势
概括全站健康度、周环比、累计问题规模和主要风险；说明有数据天数对判断的影响。

## 走势与异常日
基于 daily_series 指出本周得分和问题数的走势、拐点、异常日，并分析可能原因。

## 分类与热点
按分类维度比较健康度差异，列出问题最集中的分类、主机和检查项；指出哪些团队/模板
可能贡献了主要问题（仅在数据能支持时说明）。

## 复发信号与覆盖缺口
归纳反复出现的问题信号，说明本周数据能否识别持续性问题；若存在统计天数不足或
模板覆盖不完整，说明对结论的影响。

## 下周跨团队协调动作
按优先级给出下周需要跨团队协调的处理、验证或治理动作，并给出可观察的完成标准。

要求：
- 只使用数据中出现的字段和数值，不编造
- 用具体数值支撑结论
- unknown 表示数据陈旧或无判定，不可当作健康或异常；须在结论或覆盖缺口中明确说明
- 返回 Markdown 格式

数据：
{digest_input}"""

# ── 全局月报：管理复盘 + 容量与结构性问题 ──────────────────────
DEFAULT_PROMPT_GLOBAL_MONTHLY = """你是资深 IT 运维专家。以下是本{period_label}全站巡检数据（JSON：
totals 为全站月度汇总，prev_period 为上月对照，weekly_series 为按自然周汇总的走势，
daily_series 为逐日明细，categories 为分类聚合（含各类最差主机和 top_issues），
anomaly_summary 为六类异常与 Top N，trend_risks 为七类趋势风险，
score_dimensions 为五维健康评分均值，capacity_forecasts 为容量耗尽预测（可能为空））。请生成**全站月度管理复盘**，
面向管理层做决策支持：重点是月度稳定性变化、长期/慢性问题、容量规划和下月治理目标，
不要写成周报的放大版或逐日播报。

## 月度结论
概括本月全站健康度、月环比、问题规模及覆盖情况，指出最重要的趋势性变化。

## 月度走势（按周）
基于 weekly_series 分析各周走势和拐点，区分短期波动与持续恶化/恢复；
必要时引用 daily_series 作为证据，但不要把逐日数据全部复述。

## 五维健康、分类长期变化与结构性短板
结合 score_dimensions 按分类比较月度健康度和问题分布，识别长期偏弱或退化的领域，分析其结构性原因
（仅在数据支持时说明），并给出验证方法。

## 慢性风险与容量预警
结合反复出现的问题和 capacity_forecasts，评估中长期容量风险；按紧迫程度给出
容量规划或资源治理建议。没有容量预测数据时明确说明，不推测具体耗尽日期。

## 下月管理目标与建议
给出 3-5 项可衡量的下月目标/治理建议，明确优先级、预期指标和验证方式。

要求：
- 只使用数据中出现的字段和数值，不编造
- 用具体数值支撑结论
- unknown 表示数据陈旧或无判定，不可当作健康或异常；须在结论或覆盖缺口中明确说明
- 返回 Markdown 格式

数据：
{digest_input}"""

# 兼容旧配置键（全局周/月报旧版通用趋势 prompt 的常量引用）
DEFAULT_PROMPT_DIGEST_TREND = DEFAULT_PROMPT_GLOBAL_WEEKLY


# ─── 内部工具 ────────────────────────────────────────────────────────────────

def _setting(db, key: str) -> str:
    from app.services.secret_box import decrypt_setting
    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    return decrypt_setting(key, row.value).strip() if row else ""


def _setting_num(db, key: str, default, cast=float):
    raw = _setting(db, key)
    if not raw:
        return default
    try:
        return cast(raw)
    except (TypeError, ValueError):
        return default


def _ai_unavailable_reason(db, scene: str = "digest") -> str:
    """返回 AI 不可用原因；空串表示可用（总开关 + 场景开关 + 三件套）。"""
    if _setting(db, "ai_enabled").lower() != "true":
        return "AI 总开关未启用"
    if scene == "digest" and _setting(db, "ai_digest_enabled").lower() == "false":
        return "AI 报告分析开关未启用"
    if not _setting(db, "ai_api_url") or not _setting(db, "ai_api_key") or not _setting(db, "ai_model"):
        return "AI 配置不完整（api_url/api_key/model 缺失）"
    return ""


def _ai_ready(db, scene: str = "digest") -> bool:
    """AI 可用前置：总开关、场景开关与模型配置齐全（与 overview 的 _ai_overview_ready 对齐）。"""
    return not _ai_unavailable_reason(db, scene)


async def _call_llm(db, prompt: str, scene: str = "digest") -> Optional[str]:
    """调用 LLM 并把返回的 Markdown 转成消毒后的 HTML 片段；失败返回 None。
    每次调用写入 AICallLog（Token 用量 / 耗时 / 失败原因）。"""
    import time
    from app.services.ai_usage_service import record_ai_call

    api_url = _setting(db, "ai_api_url")
    api_key = _setting(db, "ai_api_key")
    model = _setting(db, "ai_model")
    if not api_url or not api_key or not model:
        reason = "AI 配置不完整（api_url/api_key/model 缺失）"
        setattr(db, "_ai_degrade_reason", reason)
        record_ai_call(db, scene=scene, model=model, success=False,
                       degrade_reason=reason)
        return None

    temperature = _setting_num(db, "ai_temperature", 0.3, float)
    max_tokens = _setting_num(db, "ai_max_tokens", 1500, int)
    timeout = _setting_num(db, "ai_timeout", 60, int)

    from app.services.ai.provider import OpenAICompatibleProvider
    from app.services.ai_analyzer import AIAnalyzer

    provider = OpenAICompatibleProvider(api_url, api_key, model, timeout=timeout)
    start = time.monotonic()
    try:
        content = await provider.chat_completion(
            [{"role": "user", "content": prompt}],
            temperature=temperature,
            max_tokens=max_tokens,
        )
    except Exception as e:
        record_ai_call(db, scene=scene, model=model, success=False,
                       duration_ms=int((time.monotonic() - start) * 1000),
                       degrade_reason=str(e)[:500])
        raise
    elapsed_ms = int((time.monotonic() - start) * 1000)
    if not content or not content.strip():
        record_ai_call(db, scene=scene, model=model, success=False,
                       usage=provider.last_usage, duration_ms=elapsed_ms,
                       degrade_reason="模型返回空内容")
        setattr(db, "_ai_degrade_reason", "模型返回空内容")
        return None
    record_ai_call(db, scene=scene, model=model, success=True,
                   usage=provider.last_usage, duration_ms=elapsed_ms)
    # 复用 AIAnalyzer 的 Markdown→HTML 白名单消毒（实例状态不参与渲染逻辑）
    analyzer = AIAnalyzer(api_url, api_key, model)
    return analyzer._markdown_to_html(content.strip())


def _build_prompt(db, setting_key: str, default_prompt: str, digest_input: dict,
                  period_label: str = "") -> str:
    base = _setting(db, setting_key)
    # 兼容旧版全局报告单一提示词键：新键未配置时回退 ai_prompt_digest_trend
    if not base and setting_key.startswith("ai_prompt_digest_global"):
        base = _setting(db, "ai_prompt_digest_trend")
    base = base or default_prompt
    if period_label:
        base = base.replace("{period_label}", period_label)
    try:
        payload = json.dumps(digest_input, ensure_ascii=False, default=str)
    except Exception:
        payload = str(digest_input)
    from app.services.thresholds import score_level_labels, score_thresholds
    ok, warn = score_thresholds()
    labels = score_level_labels()
    boundary_text = (f"边界与全站一致：≥{ok} {labels[0]}、"
                     f"{warn}~{ok - 1} {labels[1]}、<{warn} {labels[2]}")
    base = base.replace("{score_boundary_text}", boundary_text)
    # 用 str.replace 而非 re.sub：数据中的 \\uXXXX（C0 控制字符转义）在 re 替换串里会触发
    # "bad escape" 异常导致整次 AI 分析静默降级（v1.9.1 修复）
    return base.replace("{digest_input}", payload)


# ─── 对外接口 ────────────────────────────────────────────────────────────────

_PLAN_PROMPTS = {
    "daily": ("ai_prompt_digest_daily", DEFAULT_PROMPT_DIGEST_DAILY),
    "weekly": ("ai_prompt_digest_plan_weekly", DEFAULT_PROMPT_PLAN_WEEKLY),
    "monthly": ("ai_prompt_digest_plan_monthly", DEFAULT_PROMPT_PLAN_MONTHLY),
}
_GLOBAL_PROMPTS = {
    "weekly": ("ai_prompt_digest_global_weekly", DEFAULT_PROMPT_GLOBAL_WEEKLY),
    "monthly": ("ai_prompt_digest_global_monthly", DEFAULT_PROMPT_GLOBAL_MONTHLY),
}
_PERIOD_LABELS = {"daily": "日报", "weekly": "周报", "monthly": "月报"}


async def generate_daily_digest_overview(
    db, digest_input: dict, period_type: str = "daily"
) -> Optional[str]:
    """计划报告的周期化 AI 分析（日报/周报/月报各自视角），返回 HTML 片段；
    AI 不可用/失败返回 None，降级原因写入 db._ai_degrade_reason。"""
    if not _ai_ready(db):
        reason = _ai_unavailable_reason(db, "digest")
        setattr(db, "_ai_degrade_reason", reason)
        from app.services.ai_usage_service import mark_degraded
        mark_degraded(db, "digest", reason, model=_setting(db, "ai_model"))
        return None
    pt = period_type if period_type in _PLAN_PROMPTS else "daily"
    setting_key, default_prompt = _PLAN_PROMPTS[pt]
    label = _PERIOD_LABELS.get(pt, "")
    try:
        prompt = _build_prompt(db, setting_key, default_prompt, digest_input, period_label=label)
        return await _call_llm(db, prompt, scene="digest")
    except Exception as e:
        logger.warning("AI 巡检%s分析失败: %s", label, e)
        setattr(db, "_ai_degrade_reason", str(e)[:500])
        return None


async def generate_trend_digest_overview(db, period_type: str, digest_input: dict) -> Optional[str]:
    """全局周报/月报各自视角的 AI 分析，返回 HTML 片段；AI 不可用/失败返回 None。"""
    if not _ai_ready(db):
        reason = _ai_unavailable_reason(db, "digest")
        setattr(db, "_ai_degrade_reason", reason)
        from app.services.ai_usage_service import mark_degraded
        mark_degraded(db, "trend", reason, model=_setting(db, "ai_model"))
        return None
    pt = period_type if period_type in _GLOBAL_PROMPTS else "weekly"
    setting_key, default_prompt = _GLOBAL_PROMPTS[pt]
    period_label = _PERIOD_LABELS.get(pt, "周报")
    try:
        prompt = _build_prompt(db, setting_key, default_prompt,
                               digest_input, period_label=period_label)
        return await _call_llm(db, prompt, scene="trend")
    except Exception as e:
        logger.warning("AI %s分析失败: %s", period_label, e)
        setattr(db, "_ai_degrade_reason", str(e)[:500])
        return None
