"""业务数据 90 天保留期清理（P1 可靠性）。"""

import logging
from datetime import datetime, timedelta

from app.config import settings
from app.models.models import (
    CollectionRun, DigestReport, InspectionResult, InspectionTask, TrendRisk,
)

logger = logging.getLogger(__name__)


def cleanup_expired_data(db, days: int | None = None) -> dict[str, int]:
    """清理超过保留期的巡检任务/结果/趋势风险/报告/采集日志，返回各类删除条数。

    先删结果/趋势再删任务，避免外键悬挂；审计日志保留期仍由 audit_service 单独管理。
    """
    keep_days = settings.DATA_RETENTION_DAYS if days is None else int(days)
    cutoff = datetime.now() - timedelta(days=keep_days)
    counts = {"trend_risks": 0, "results": 0, "tasks": 0, "digests": 0,
              "collection_runs": 0}
    try:
        old_task_ids = [
            row[0] for row in db.query(InspectionTask.id)
            .filter(InspectionTask.created_at < cutoff).all()
        ]
        if old_task_ids:
            counts["results"] = int(
                db.query(InspectionResult)
                .filter(InspectionResult.task_id.in_(old_task_ids))
                .delete(synchronize_session=False) or 0)
            counts["trend_risks"] = int(
                db.query(TrendRisk)
                .filter(TrendRisk.task_id.in_(old_task_ids))
                .delete(synchronize_session=False) or 0)
            counts["tasks"] = int(
                db.query(InspectionTask)
                .filter(InspectionTask.id.in_(old_task_ids))
                .delete(synchronize_session=False) or 0)
        # 兜底清理孤儿结果/趋势（task_id 为空或任务已不存在）
        counts["results"] += int(
            db.query(InspectionResult)
            .filter(InspectionResult.checked_at < cutoff)
            .delete(synchronize_session=False) or 0)
        counts["trend_risks"] += int(
            db.query(TrendRisk)
            .filter(TrendRisk.created_at < cutoff)
            .delete(synchronize_session=False) or 0)
        counts["digests"] = int(
            db.query(DigestReport)
            .filter(DigestReport.created_at < cutoff)
            .delete(synchronize_session=False) or 0)
        counts["collection_runs"] = int(
            db.query(CollectionRun)
            .filter(CollectionRun.started_at < cutoff)
            .delete(synchronize_session=False) or 0)
        db.commit()
        if any(counts.values()):
            logger.info("业务数据保留期清理（%d 天，早于 %s）: %s",
                        keep_days, cutoff.date(), counts)
        return counts
    except Exception as e:
        db.rollback()
        logger.warning("业务数据保留期清理失败: %s", e)
        return {k: 0 for k in counts}
