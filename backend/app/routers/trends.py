"""趋势风险查询 API（七类趋势分析结果）。"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import TrendRisk
from app.routers.auth import TokenPayload, get_current_user

router = APIRouter()


def _row(r: TrendRisk) -> dict:
    return {
        "id": r.id, "task_id": r.task_id, "template_id": r.template_id,
        "template_name": r.template_name or "", "host_id": r.host_id,
        "host_name": r.host_name or "", "host_ip": r.host_ip or "",
        "check_type": r.check_type or "", "check_name": r.check_name or "",
        "item_id": r.item_id, "item_key": r.item_key or "",
        "instance": r.instance or "", "trend_type": r.trend_type or "",
        "trend_label": r.trend_label or "", "risk_level": r.risk_level or "ok",
        "current_value": r.current_value, "threshold": r.threshold,
        "forecast_value": r.forecast_value, "timeleft_days": r.timeleft_days,
        "source": r.source or "local", "algorithm": r.algorithm or "",
        "native_function": r.native_function, "fallback_reason": r.fallback_reason,
        "confidence": r.confidence, "backtest_mape": r.backtest_mape,
        "data_points": r.data_points or 0, "quality": r.quality or {},
        "details": r.details or {}, "detected_at": r.detected_at,
        "created_at": r.created_at,
    }


@router.get("/risks")
def list_trend_risks(
    task_id: int | None = Query(None),
    host_id: int | None = Query(None),
    trend_type: str | None = Query(None),
    risk_level: str | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    q = db.query(TrendRisk)
    if task_id is not None:
        q = q.filter(TrendRisk.task_id == task_id)
    if host_id is not None:
        q = q.filter(TrendRisk.host_id == host_id)
    if trend_type:
        q = q.filter(TrendRisk.trend_type == trend_type)
    if risk_level:
        q = q.filter(TrendRisk.risk_level == risk_level)
    total = q.count()
    rows = (q.order_by(TrendRisk.detected_at.desc(), TrendRisk.id.desc())
            .offset(offset).limit(limit).all())
    return {"total": total, "items": [_row(r) for r in rows]}
