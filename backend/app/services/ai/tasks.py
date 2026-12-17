"""AI 一句话处置建议生成器。

职责边界（与 AIAnalyzer 区分）：
- AIAnalyzer（ai_analyzer.py）：负责「整段巡检分析报告」（analyze），
  失败降级为兜底 HTML，不落库。
- 本模块（tasks.py）：只提供 BriefSuggestionGenerator —— 为单条告警生成
  结构化 brief 处置建议（纯生成，不落库、不读配置）；调用方（reports.py
  的按需分析端点等）自行读取 AI 配置、await generate_one 并处理落库/展示。

全局约定：
- prompt 构造 / 输入归一 / 解析与截断统一走 app.services.ai.contract，
  与「Zabbix 当前问题」面板共用同一契约（口径一致）。
- 降级硬约束：任何异常（网络/解析）均被兜住返回 None，失败路径绝不写库。
"""

import logging
from typing import Optional

from app.services.ai.provider import OpenAICompatibleProvider
from app.services.ai.contract import (
    build_suggestion_messages,
    build_summary_messages,
    parse_summary_report,
    parse_suggestion_json,
)

logger = logging.getLogger(__name__)


# ─── 单条告警一句话处置建议生成器 ─────────────────────────────────

class BriefSuggestionGenerator:
    """运维专家口吻的 brief 处置建议生成器（单条告警一句话）。

    复用 ai_analyzer 里同款 OpenAICompatibleProvider，本类只负责
    prompt 构造与降级兜底，不直接持有 httpx。
    """

    def __init__(self, api_url: str, api_key: str, model: str,
                 temperature: float = 0.2, max_tokens: int = 600, timeout: int = 60) -> None:
        self._provider = OpenAICompatibleProvider(api_url, api_key, model, timeout=timeout)
        self.temperature = temperature
        self.max_tokens = max_tokens

    async def generate_one(self, problem: dict) -> Optional[dict]:
        """为单条告警生成结构化处置建议（dict）。

        - 运维专家口吻、单条告警一句话处置建议、不要序号。
        - prompt 与截断长度由 ``app.services.ai.contract`` 统一提供，
          与「Zabbix 当前问题」面板的按需分析共用同一契约（口径一致）。
        - 成功返回 dict（经 ``parse_suggestion_json`` 解析，必含 summary 等字段）。
        - 任何异常（网络/解析）均被 try/except 兜住，返回 None（绝不在失败路径写库）。
        """
        system_prompt, user_prompt = build_suggestion_messages(problem)

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        try:
            text = await self._provider.chat_completion(
                messages, max_tokens=self.max_tokens, temperature=self.temperature,
            )
            if not text:
                return None
            # P2: 解析为结构化 dict（与 prompt 同文件=同真相源，健壮兜底）
            return parse_suggestion_json(text)
        except Exception as e:  # 兜底：失败返 None，由调用方决定降级展示
            logger.warning(
                "BriefSuggestionGenerator 生成失败 id=%s: %s",
                problem.get("id"), e,
            )
            return None


class OverallSummaryGenerator:
    """问题清单整体汇总生成器（故障分析「查看汇总」）。

    输入为前端筛选/选中后的问题列表（已归一），模型直接输出 Markdown 故障链
    分析报告（首行风险等级），解析后返回 summary / risk_level / report_markdown，
    由前端渲染为结构化报告；失败返回 None，由调用方降级提示。
    """

    def __init__(self, api_url: str, api_key: str, model: str,
                 temperature: float = 0.2, max_tokens: int = 600, timeout: int = 60) -> None:
        self._provider = OpenAICompatibleProvider(api_url, api_key, model, timeout=timeout)
        self.temperature = temperature
        self.max_tokens = max_tokens

    async def generate(self, problems: list[dict], stats: dict) -> Optional[dict]:
        system_prompt, user_prompt = build_summary_messages(problems, stats)
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        try:
            text = await self._provider.chat_completion(
                messages, max_tokens=max(self.max_tokens, 1600), temperature=self.temperature,
            )
            if not text:
                return None
            return parse_summary_report(text)
        except Exception as e:
            logger.warning("OverallSummaryGenerator 生成失败 count=%d: %s", len(problems), e)
            return None
