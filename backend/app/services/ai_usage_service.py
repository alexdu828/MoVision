"""AI 调用审计、Token 用量统计与额度预警。"""
import logging
from datetime import datetime, timedelta

from app.config import settings
from app.models.models import AICallLog

logger = logging.getLogger(__name__)


def _int(v) -> int:
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


def budget_status(used: int, budget: int) -> dict:
    """月度额度状态：>=80% warning，>=100% exceeded；budget<=0 表示未设置。"""
    used = _int(used)
    budget = _int(budget)
    if budget <= 0:
        return {"ratio": None, "status": "unset", "warning": "", "over_budget": False}
    ratio = round(used / budget, 4)
    if used >= budget:
        return {
            "ratio": ratio, "status": "exceeded", "over_budget": True,
            "warning": f"AI Token 月度用量已达 {ratio * 100:.0f}%（{used}/{budget}），已超出额度",
        }
    if used >= budget * 0.8:
        return {
            "ratio": ratio, "status": "warning", "over_budget": False,
            "warning": f"AI Token 月度用量已达 {ratio * 100:.0f}%（{used}/{budget}），接近额度上限",
        }
    return {"ratio": ratio, "status": "ok", "over_budget": False, "warning": ""}


def record_ai_call(db, *, scene: str, model: str, success: bool,
                   usage: dict | None = None, duration_ms: int = 0,
                   degrade_reason: str = "") -> None:
    """写入一条 AI 调用日志（独立提交，失败不影响主流程；触发月度额度预警）。"""
    usage = usage or {}
    prompt = _int(usage.get("prompt_tokens"))
    completion = _int(usage.get("completion_tokens"))
    total = _int(usage.get("total_tokens")) or (prompt + completion)
    nested = None
    try:
        if db.in_transaction():
            nested = db.begin_nested()
        db.add(AICallLog(
            scene=(scene or "")[:50],
            model=(model or "")[:120],
            success=bool(success),
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=total,
            duration_ms=_int(duration_ms),
            degrade_reason=(degrade_reason or "")[:500],
        ))
        db.flush()
        if nested is not None and nested.is_active:
            nested.commit()
    except Exception as e:
        if nested is not None and nested.is_active:
            nested.rollback()
        else:
            db.rollback()
        logger.warning("AI 调用日志写入失败: %s", e)
        return

    budget = int(getattr(settings, "AI_MONTHLY_TOKEN_BUDGET", 0) or 0)
    if budget > 0:
        try:
            month_start = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            used = db.query(AICallLog).filter(AICallLog.created_at >= month_start).with_entities(
                AICallLog.total_tokens).all()
            used_total = sum(r.total_tokens or 0 for r in used)
            used_before = max(0, used_total - total)
            state = budget_status(used_total, budget)
            if state["status"] == "exceeded" and used_before < budget:
                logger.warning("AI Token 月度用量达到 100%% 额度：已用 %d / 额度 %d", used_total, budget)
            elif used_total >= budget * 0.8 and used_before < budget * 0.8:
                logger.warning("AI Token 月度用量达到 80%% 预警线：已用 %d / 额度 %d", used_total, budget)
        except Exception as e:
            logger.debug("AI 额度统计失败: %s", e)


def mark_degraded(db, scene: str, reason: str, model: str = "") -> None:
    """记录一次未发起/失败降级的 AI 场景（不占用 token）。"""
    record_ai_call(db, scene=scene, model=model, success=False, degrade_reason=reason)


def usage_summary(db, days: int = 30) -> dict:
    """返回近 N 天 Token 汇总 + 当月额度 + 最近降级明细。"""
    since = datetime.now() - timedelta(days=max(1, min(days, 365)))
    month_start = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    rows = db.query(AICallLog).filter(AICallLog.created_at >= since).all()
    month_rows = db.query(AICallLog).filter(AICallLog.created_at >= month_start).all()

    def _sum(items):
        return {
            "calls": len(items),
            "success": sum(1 for x in items if x.success),
            "failed": sum(1 for x in items if not x.success),
            "prompt_tokens": sum(x.prompt_tokens or 0 for x in items),
            "completion_tokens": sum(x.completion_tokens or 0 for x in items),
            "total_tokens": sum(x.total_tokens or 0 for x in items),
        }

    budget = int(getattr(settings, "AI_MONTHLY_TOKEN_BUDGET", 0) or 0)
    month = _sum(month_rows)
    recent = db.query(AICallLog).order_by(AICallLog.id.desc()).limit(20).all()
    budget_state = budget_status(month["total_tokens"], budget)
    return {
        "days": days,
        "summary": _sum(rows),
        "month": month,
        "monthly_budget": budget,
        "monthly_budget_ratio": budget_state["ratio"],
        "budget_status": budget_state["status"],
        "budget_warning": budget_state["warning"],
        "over_budget": budget_state["over_budget"],
        "recent": [
            {
                "id": r.id, "scene": r.scene, "model": r.model, "success": r.success,
                "prompt_tokens": r.prompt_tokens, "completion_tokens": r.completion_tokens,
                "total_tokens": r.total_tokens, "duration_ms": r.duration_ms,
                "degrade_reason": r.degrade_reason,
                "created_at": r.created_at.isoformat(timespec="seconds") if r.created_at else "",
            }
            for r in recent
        ],
        "recent_degraded": [
            {"id": r.id, "scene": r.scene, "reason": r.degrade_reason,
             "created_at": r.created_at.isoformat(timespec="seconds") if r.created_at else ""}
            for r in recent if not r.success
        ],
    }
