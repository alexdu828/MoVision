"""AI 建议异步任务层 — fire-and-forget 的薄编排。

职责边界（与 AIAnalyzer 区分）：
- AIAnalyzer（ai_analyzer.py）：负责「整段巡检分析报告 / 批量结构化建议」，
  走 analyze / analyze_suggestions，失败整体降级、整次不落库（刀二 guard）。
- 本模块（tasks.py）：负责「单条告警一句话 brief 处置建议」，异步、幂等 upsert、
  失败绝不写 source='ai'（与刀二一致）。

全局约定：
- 写入 source 固定 "ai"；读取侧过滤 source == "ai"。
- 仅对 severity in (warning, error, critical) 的结果生成。
- 一句式中文，超长硬截断到 MAX_SUGGESTION_LEN（见 contract，与面板一致）。
- 异步：由调用方 asyncio.create_task(...) 触发，主流程不 await；
  后台任务自建 SessionLocal，不依赖请求级 db。
- 幂等：按 result_id upsert（先查后更/插），避免 unique 冲突。
- 降级硬约束：AI 失败 → 绝不写 source='ai'；BriefSuggestionGenerator try/except
  失败返 None + mark_failed。
"""

import logging
from datetime import datetime
from typing import Optional

from app.database import SessionLocal
from app.models.models import InspectionResult, InspectionSuggestion, SystemSetting
from app.services.ai.provider import OpenAICompatibleProvider
from app.services.ai.contract import (
    MAX_SUGGESTION_LEN,
    build_suggestion_messages,
    parse_suggestion_json,
)

logger = logging.getLogger(__name__)


def _num(value, default, cast):
    """把 SystemSetting 的字符值安全转成数值；空/非法回退 default。"""
    try:
        return cast(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        return default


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
        except Exception as e:  # 刀二兜底：失败返 None，由调用方 mark_failed
            logger.warning(
                "BriefSuggestionGenerator 生成失败 id=%s: %s",
                problem.get("id"), e,
            )
            return None


# ─── 配置读取 ───────────────────────────────────────────────────

def load_ai_config(db) -> Optional[dict]:
    """读取 AI 配置（SystemSetting）。

    未启用（ai_enabled != "true"）或缺少 API Key 时返回 None，
    调用方据此跳过生成。
    """
    enabled = db.query(SystemSetting).filter(SystemSetting.key == "ai_enabled").first()
    if not enabled or enabled.value != "true":
        return None
    api_key_row = db.query(SystemSetting).filter(SystemSetting.key == "ai_api_key").first()
    if not api_key_row or not api_key_row.value:
        return None
    api_url_row = db.query(SystemSetting).filter(SystemSetting.key == "ai_api_url").first()
    model_row = db.query(SystemSetting).filter(SystemSetting.key == "ai_model").first()
    timeout_row = db.query(SystemSetting).filter(SystemSetting.key == "ai_timeout").first()
    max_tokens_row = db.query(SystemSetting).filter(SystemSetting.key == "ai_max_tokens").first()
    temperature_row = db.query(SystemSetting).filter(SystemSetting.key == "ai_temperature").first()
    return {
        "ai_api_url": api_url_row.value if api_url_row else "",
        "ai_api_key": api_key_row.value,
        "ai_model": model_row.value if model_row else "",
        "ai_temperature": _num(temperature_row.value if temperature_row else None, 0.3, float),
        "ai_max_tokens": _num(max_tokens_row.value if max_tokens_row else None, 1500, int),
        "ai_timeout": _num(timeout_row.value if timeout_row else None, 60, int),
    }
