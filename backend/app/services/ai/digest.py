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

DEFAULT_PROMPT_DIGEST_DAILY = """你是资深 IT 运维专家。以下是某个巡检汇总窗口的**分类分析结果**（JSON，
数据已按领域维度（基础设施/服务可用性/容量风险）分类聚合；窗口与范围见 window 字段，
可为某个汇总分析计划的一天或一个累计周期；missing_templates 为该窗口内未成功执行的模板）。
请按以下结构生成巡检汇总分析：

## 整体结论
2-3 句话概括窗口内系统整体健康状态，点明最需关注的领域。

## 分类分析
对**每个有数据的分类维度**，分别给出：
1. 该维度的健康状态判定（正常/告警/严重；边界与全站一致：≥85 正常、60~84 告警、<60 严重）及依据
2. 该维度下最突出的 1-2 个问题（具体主机、具体指标、具体值）
3. 该维度的处置建议

## 跨领域关联
分析是否存在跨维度的关联异常，例如：
- 同一主机同时在多个维度告警，是否存在因果关系
- 容量风险 + 基础设施压力是否暗示扩容需求
- 服务不可用是否由底层资源问题引起
对每条关联发现给出验证方法和处置建议。

## 趋势预警
基于窗口内数据特征，预判未来 24-48 小时（或下一周期）可能的风险点。

要求：
- 不要编造数据中没有的内容
- 用具体数值支撑每个结论
- 返回 Markdown 格式

数据：
{digest_input}"""

DEFAULT_PROMPT_DIGEST_TREND = """你是资深 IT 运维专家。以下是本{period_label}内**每天**的综合巡检统计（JSON，
逐日直聚：均分=当日每模板最近一次巡检得分平均，问题数=当日全部问题计数，
主机数=当日巡检覆盖主机数，覆盖模板=当日有数据的模板数；序列只含当天确实有巡检数据的天），
另附本期总量与上期（prev_period，可能为 null）对照。请生成一份总体{period_label}，
并包含详细的趋势分析。

要求：
1. 总体结论：本{period_label}整体健康度、累计问题规模、综合得分走势；
2. 详细趋势分析：逐日得分/问题数走势，指出拐点、恶化或改善趋势，并分析可能原因；
3. 高频问题与反复出现的风险点归纳；
4. 下一周期的重点关注项与改进建议；
5. 不要编造数据中没有的内容；
6. 返回 Markdown 格式。

数据：
{digest_input}"""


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


def _ai_ready(db) -> bool:
    """AI 可用前置：总开关开启且配置了 api_key（与 overview 的 _ai_overview_ready 对齐）。"""
    if _setting(db, "ai_enabled").lower() != "true":
        return False
    if not _setting(db, "ai_api_key"):
        return False
    return True


async def _call_llm(db, prompt: str, scene: str = "digest") -> Optional[str]:
    """调用 LLM 并把返回的 Markdown 转成消毒后的 HTML 片段；失败返回 None。
    每次调用写入 AICallLog（Token 用量 / 耗时 / 失败原因）。"""
    import time
    from app.services.ai_usage_service import record_ai_call

    api_url = _setting(db, "ai_api_url")
    api_key = _setting(db, "ai_api_key")
    model = _setting(db, "ai_model")
    if not api_url or not api_key or not model:
        setattr(db, "_ai_degrade_reason", "AI 配置不完整（api_url/api_key/model 缺失）")
        record_ai_call(db, scene=scene, model=model, success=False,
                       degrade_reason="AI 配置不完整")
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
    base = _setting(db, setting_key) or default_prompt
    if period_label:
        base = base.replace("{period_label}", period_label)
    try:
        payload = json.dumps(digest_input, ensure_ascii=False, default=str)
    except Exception:
        payload = str(digest_input)
    # 用 str.replace 而非 re.sub：数据中的 \\uXXXX（C0 控制字符转义）在 re 替换串里会触发
    # "bad escape" 异常导致整次 AI 分析静默降级（v1.9.1 修复）
    return base.replace("{digest_input}", payload)


# ─── 对外接口 ────────────────────────────────────────────────────────────────

async def generate_daily_digest_overview(db, digest_input: dict) -> Optional[str]:
    """计划报告的整体 AI 分析（全局日报已于 v1.9.0 下线），返回 HTML 片段；
    AI 不可用/失败返回 None，降级原因写入 db._ai_degrade_reason。"""
    if not _ai_ready(db):
        reason = ("AI 总开关未启用" if _setting(db, "ai_enabled").lower() != "true"
                  else "AI 配置不完整（api_key 缺失）")
        setattr(db, "_ai_degrade_reason", reason)
        from app.services.ai_usage_service import mark_degraded
        mark_degraded(db, "digest", reason, model=_setting(db, "ai_model"))
        return None
    try:
        prompt = _build_prompt(db, "ai_prompt_digest_daily", DEFAULT_PROMPT_DIGEST_DAILY, digest_input)
        return await _call_llm(db, prompt, scene="digest")
    except Exception as e:
        logger.warning("AI 巡检汇总分析失败: %s", e)
        setattr(db, "_ai_degrade_reason", str(e)[:500])
        return None


async def generate_trend_digest_overview(db, period_type: str, digest_input: dict) -> Optional[str]:
    """周报/月报 AI 总体分析 + 详细趋势分析，返回 HTML 片段；AI 不可用/失败返回 None。"""
    if not _ai_ready(db):
        reason = ("AI 总开关未启用" if _setting(db, "ai_enabled").lower() != "true"
                  else "AI 配置不完整（api_key 缺失）")
        setattr(db, "_ai_degrade_reason", reason)
        from app.services.ai_usage_service import mark_degraded
        mark_degraded(db, "trend", reason, model=_setting(db, "ai_model"))
        return None
    period_label = "周报" if period_type == "weekly" else "月报"
    try:
        prompt = _build_prompt(db, "ai_prompt_digest_trend", DEFAULT_PROMPT_DIGEST_TREND,
                               digest_input, period_label=period_label)
        return await _call_llm(db, prompt, scene="trend")
    except Exception as e:
        logger.warning("AI %s趋势分析失败: %s", period_label, e)
        setattr(db, "_ai_degrade_reason", str(e)[:500])
        return None
