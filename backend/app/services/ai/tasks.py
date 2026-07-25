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


# ─── 进程内状态注册表（仅 pending/done/failed，不落库） ───────────────

class AISuggestionTaskRegistry:
    """AI 建议生成状态注册表（模块级 dict）。

    仅用于前端轮询「某条 result 的 AI 建议是否已生成」，
    状态不持久化；进程重启后全部回落到 pending（视为尚未生成）。
    """

    _status: dict[int, str] = {}

    @classmethod
    def mark_pending(cls, result_id: int) -> None:
        cls._status[result_id] = "pending"

    @classmethod
    def mark_done(cls, result_id: int) -> None:
        cls._status[result_id] = "done"

    @classmethod
    def mark_failed(cls, result_id: int) -> None:
        cls._status[result_id] = "failed"

    @classmethod
    def get_status(cls, result_ids: list[int]) -> dict[int, str]:
        """返回 {result_id: pending|done|failed}，未登记项默认 pending。"""
        return {rid: cls._status.get(rid, "pending") for rid in result_ids}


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


# ─── 单条结果幂等生成（被 enqueue_* 复用） ───────────────────────

async def _generate_for_result(db, result, cfg: dict) -> None:
    """对单条结果生成并幂等 upsert AI 建议；失败不写 source='ai'。

    降级硬约束：generate_one 返回 None（AI 失败）时只 mark_failed，
    绝不写入 InspectionSuggestion(source='ai')。
    """
    result_data = {
        "id": result.id,
        "host_name": result.host_name,
        "check_name": result.check_name,
        "current_value": result.current_value,
        "unit": result.unit,
        "severity": getattr(result.severity, "value", str(result.severity)),
        "warning_threshold": result.warning_threshold,
        "error_threshold": result.error_threshold,
    }
    generator = BriefSuggestionGenerator(
        cfg["ai_api_url"], cfg["ai_api_key"], cfg["ai_model"],
        temperature=cfg["ai_temperature"], max_tokens=cfg["ai_max_tokens"], timeout=cfg["ai_timeout"],
    )
    detail = await generator.generate_one(result_data)
    if detail is None:
        AISuggestionTaskRegistry.mark_failed(result.id)
        return

    # 一句话建议硬截断到统一长度（与面板按需分析一致）；结构化 JSON 整份落库
    summary = (detail.get("summary") or "")[:MAX_SUGGESTION_LEN]

    try:
        existing = db.query(InspectionSuggestion).filter(
            InspectionSuggestion.result_id == result.id,
        ).first()
        if existing:
            existing.suggestion = summary
            existing.detail_json = detail
            existing.source = "ai"
            existing.generated_at = datetime.now()
        else:
            db.add(InspectionSuggestion(
                result_id=result.id,
                suggestion=summary,
                detail_json=detail,
                source="ai",
                generated_at=datetime.now(),
            ))
        db.commit()
        AISuggestionTaskRegistry.mark_done(result.id)
    except Exception as e:
        db.rollback()
        logger.error("AI 建议写入失败 result_id=%s: %s", result.id, e)
        AISuggestionTaskRegistry.mark_failed(result.id)


# ─── 入口：按任务 / 按结果 触发 ─────────────────────────────────

async def enqueue_task_suggestions(task_id: int) -> None:
    """对单条巡检任务的全部结果触发 AI 建议生成（异步，自建 SessionLocal）。

    仅对 severity in (warning, error, critical) 的结果生成。
    由调用方通过 asyncio.create_task(...) 触发，本函数不自行调度。
    """
    db = None
    try:
        db = SessionLocal()
        cfg = load_ai_config(db)
        if not cfg:
            logger.info("AI 未启用或缺少配置，跳过巡检任务 %s 的建议生成", task_id)
            return
        results = db.query(InspectionResult).filter(
            InspectionResult.task_id == task_id,
            InspectionResult.severity.in_(["warning", "error", "critical"]),
        ).all()
        for r in results:
            AISuggestionTaskRegistry.mark_pending(r.id)
            await _generate_for_result(db, r, cfg)
    except Exception as e:
        logger.exception("enqueue_task_suggestions 失败 task_id=%s: %s", task_id, e)
    finally:
        if db is not None:
            db.close()


async def enqueue_result_suggestions(result_ids: list[int]) -> None:
    """对指定 result_ids 触发 AI 建议重算（异步，自建 SessionLocal）。

    仅对 severity in (warning, error, critical) 的结果生成。
    供 /generate-suggestions 手动异步重算端点 fire-and-forget 调用。
    """
    if not result_ids:
        return
    db = None
    try:
        db = SessionLocal()
        cfg = load_ai_config(db)
        if not cfg:
            logger.info("AI 未启用或缺少配置，跳过手动建议重算")
            return
        results = db.query(InspectionResult).filter(
            InspectionResult.id.in_(result_ids),
            InspectionResult.severity.in_(["warning", "error", "critical"]),
        ).all()
        for r in results:
            AISuggestionTaskRegistry.mark_pending(r.id)
            await _generate_for_result(db, r, cfg)
    except Exception as e:
        logger.exception("enqueue_result_suggestions 失败: %s", e)
    finally:
        if db is not None:
            db.close()
