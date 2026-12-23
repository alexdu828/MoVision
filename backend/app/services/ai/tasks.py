"""AI 一句话处置建议生成器。

职责边界（与 AIAnalyzer 区分）：
- AIAnalyzer（ai_analyzer.py）：负责「整段巡检分析报告」（analyze），
  失败降级为兜底 HTML，不落库。
- 本模块（tasks.py）：提供 BriefSuggestionGenerator（单条结构化 brief 建议）、
  OverallSummaryGenerator（问题清单整体汇总）与单次巡检问题建议批处理入口。
  按需分析端点自行读取 AI 配置、await generate_one 并处理落库/展示；
  巡检任务完成后由 enqueue_task_suggestions 异步批量生成并写入缓存。

全局约定：
- prompt 构造 / 输入归一 / 解析与截断统一走 app.services.ai.contract，
  与「Zabbix 当前问题」面板共用同一契约（口径一致）。
- 降级硬约束：任何异常（网络/解析）均被兜住返回 None，失败路径绝不写库。
"""

import asyncio
import logging
from datetime import datetime
from typing import Optional

from app.database import SessionLocal
from app.models.models import InspectionResult, InspectionSuggestion
from app.services.ai.config import load_ai_config
from app.services.ai.provider import OpenAICompatibleProvider, chat_completion_with_meta
from app.services.ai.contract import (
    MAX_SUGGESTION_LEN,
    build_suggestion_messages,
    build_summary_messages,
    normalize_suggestion_problem,
    parse_summary_report,
    parse_suggestion_json,
)

logger = logging.getLogger(__name__)

SUMMARY_MIN_MAX_TOKENS = 4000
SUMMARY_CONTINUE_PROMPT = (
    "请从上述报告的中断处继续输出剩余内容，不要重复已经输出的内容，也不要重复输出风险等级行；"
    "必须补全剩余章节，保持标准 Markdown 结构，直接输出续写正文，不要输出解释文字。"
)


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

    async def generate(self, problems: list[dict], stats: dict,
                       continue_from: str = "") -> Optional[dict]:
        system_prompt, user_prompt = build_summary_messages(problems, stats)
        previous = (continue_from or "").strip()
        if previous:
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
                {"role": "assistant", "content": previous},
                {"role": "user", "content": SUMMARY_CONTINUE_PROMPT},
            ]
        else:
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ]
        try:
            text, finish_reason = await chat_completion_with_meta(
                self._provider,
                messages,
                max_tokens=max(self.max_tokens, SUMMARY_MIN_MAX_TOKENS),
                temperature=self.temperature,
            )
            if previous:
                text = f"{previous.rstrip()}\n\n{(text or '').lstrip()}".strip()
            if not text:
                return None
            detail = parse_summary_report(text)
            detail["finish_reason"] = finish_reason
            detail["truncated"] = finish_reason == "length"
            detail["truncated_reason"] = "model_length" if finish_reason == "length" else ""
            return detail
        except Exception as e:
            logger.warning("OverallSummaryGenerator 生成失败 count=%d: %s", len(problems), e)
            return None


# ─── 单次巡检问题建议批处理 ─────────────────────────────────────

async def _generate_one_suggestion(result: InspectionResult, generator: BriefSuggestionGenerator):
    """生成单条结果的 AI 建议；失败返回 None，绝不写入 AI 来源记录。"""
    problem = normalize_suggestion_problem({
        "id": result.id,
        "host_name": result.host_name,
        "check_name": result.check_name,
        "current_value": result.current_value,
        "unit": result.unit,
        "severity": getattr(result.severity, "value", str(result.severity)),
    })
    detail = await generator.generate_one(problem)
    if not detail:
        return None
    summary = (detail.get("summary") or "").strip()[:MAX_SUGGESTION_LEN]
    if not summary:
        return None
    return result.id, summary, detail


async def enqueue_task_suggestions(task_id: int) -> None:
    """异步批量为单次巡检任务的异常结果生成 AI 建议。

    调用方通过 asyncio.create_task 触发，本函数自建 SessionLocal，不依赖请求事务。
    仅当 AI 总开关、问题建议开关开启时执行；失败结果跳过，不写 source='ai'；
    已有模板建议（source != 'ai'）绝不覆盖。成功结果在一次事务内批量写入。
    """
    db = None
    try:
        db = SessionLocal()
        cfg = load_ai_config(db)
        if not cfg or not cfg["use_suggestions"]:
            logger.info("AI 问题建议未启用，跳过巡检任务 %s 的建议生成", task_id)
            return
        results = db.query(InspectionResult).filter(
            InspectionResult.task_id == task_id,
            InspectionResult.severity.in_(["warning", "error", "critical"]),
        ).all()
        if not results:
            return

        existing = {
            s.result_id: s
            for s in db.query(InspectionSuggestion).filter(
                InspectionSuggestion.result_id.in_([r.id for r in results]),
            ).all()
        }
        candidates = [
            r for r in results
            if existing.get(r.id) is None or existing[r.id].source == "ai"
        ]
        if not candidates:
            return

        generator = BriefSuggestionGenerator(
            cfg["api_url"], cfg["api_key"], cfg["model"],
            temperature=cfg["temperature"], max_tokens=cfg["max_tokens"],
            timeout=cfg["timeout"],
        )
        sem = asyncio.Semaphore(4)

        async def _guarded(r: InspectionResult):
            async with sem:
                try:
                    return await _generate_one_suggestion(r, generator)
                except Exception as e:
                    logger.warning("AI 问题建议生成失败 result_id=%s: %s", r.id, e)
                    return None

        generated = await asyncio.gather(*[_guarded(r) for r in candidates])
        successes = [item for item in generated if item]
        if not successes:
            return

        # 生成期间可能已有模板建议写入：落库前再次校验，模板建议优先。
        current = {
            s.result_id: s
            for s in db.query(InspectionSuggestion).filter(
                InspectionSuggestion.result_id.in_([rid for rid, _, _ in successes]),
            ).all()
        }
        now = datetime.now()
        for rid, summary, detail in successes:
            row = current.get(rid)
            if row is not None and row.source != "ai":
                continue
            if row is None:
                db.add(InspectionSuggestion(
                    result_id=rid,
                    suggestion=summary,
                    detail_json=detail,
                    source="ai",
                    generated_at=now,
                ))
            else:
                row.suggestion = summary
                row.detail_json = detail
                row.source = "ai"
                row.generated_at = now
        db.commit()
        logger.info("AI 问题建议批量写入完成 task_id=%s count=%d", task_id, len(successes))
    except Exception as e:
        if db is not None:
            db.rollback()
        logger.exception("enqueue_task_suggestions 失败 task_id=%s: %s", task_id, e)
    finally:
        if db is not None:
            db.close()
