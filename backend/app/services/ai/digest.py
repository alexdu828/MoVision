"""综合报告 AI 分析（日报综合 / 周报月报趋势）。

与单任务 AI 概览（ai/overview.py）相互独立：
- generate_daily_digest_overview：对当天所有子日报的统计做整体综合分析；
- generate_trend_digest_overview：对周期内所有 daily 综合报告做总体分析 + 详细趋势分析。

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

DEFAULT_PROMPT_DIGEST_DAILY = """你是资深 IT 运维专家。以下是当天所有巡检子报告的统计数据（JSON），请对当天整体巡检情况做一份综合分析日报。

要求：
1. 先用 2-3 句话给出当天整体结论（健康度、关键风险）；
2. 分巡检计划点评各子报告的核心发现（得分、问题数、与上期对比变化）；
3. 跨计划归纳共性问题与 Top 风险，给出优先级排序的处置建议；
4. 对得分下降或问题激增的计划重点预警；
5. 不要编造数据中没有的内容；
6. 返回 Markdown 格式。

数据：
{digest_input}"""

DEFAULT_PROMPT_DIGEST_TREND = """你是资深 IT 运维专家。以下是本{period_label}内每天的 AI 综合日报汇总数据（JSON），请生成一份总体{period_label}，并包含详细的趋势分析。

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
    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    return (row.value or "").strip() if row else ""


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


async def _call_llm(db, prompt: str) -> Optional[str]:
    """调用 LLM 并把返回的 Markdown 转成消毒后的 HTML 片段；失败返回 None。"""
    api_url = _setting(db, "ai_api_url")
    api_key = _setting(db, "ai_api_key")
    model = _setting(db, "ai_model")
    if not api_url or not api_key or not model:
        return None

    temperature = _setting_num(db, "ai_temperature", 0.3, float)
    max_tokens = _setting_num(db, "ai_max_tokens", 1500, int)
    timeout = _setting_num(db, "ai_timeout", 60, int)

    from app.services.ai.provider import OpenAICompatibleProvider
    from app.services.ai_analyzer import AIAnalyzer

    provider = OpenAICompatibleProvider(api_url, api_key, model, timeout=timeout)
    content = await provider.chat_completion(
        [{"role": "user", "content": prompt}],
        temperature=temperature,
        max_tokens=max_tokens,
    )
    if not content or not content.strip():
        return None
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
    return re.sub(r"\{digest_input\}", payload, base)


# ─── 对外接口 ────────────────────────────────────────────────────────────────

async def generate_daily_digest_overview(db, digest_input: dict) -> Optional[str]:
    """当天综合日报 AI 整体分析，返回 HTML 片段；AI 不可用/失败返回 None。"""
    if not _ai_ready(db):
        return None
    try:
        prompt = _build_prompt(db, "ai_prompt_digest_daily", DEFAULT_PROMPT_DIGEST_DAILY, digest_input)
        return await _call_llm(db, prompt)
    except Exception as e:
        logger.warning("AI 综合日报分析失败: %s", e)
        return None


async def generate_trend_digest_overview(db, period_type: str, digest_input: dict) -> Optional[str]:
    """周报/月报 AI 总体分析 + 详细趋势分析，返回 HTML 片段；AI 不可用/失败返回 None。"""
    if not _ai_ready(db):
        return None
    period_label = "周报" if period_type == "weekly" else "月报"
    try:
        prompt = _build_prompt(db, "ai_prompt_digest_trend", DEFAULT_PROMPT_DIGEST_TREND,
                               digest_input, period_label=period_label)
        return await _call_llm(db, prompt)
    except Exception as e:
        logger.warning("AI %s趋势分析失败: %s", period_label, e)
        return None
