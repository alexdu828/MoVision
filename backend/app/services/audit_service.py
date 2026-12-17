"""审计日志统一写入与保留期清理（A4 审计扩展）。"""
import logging
from datetime import datetime, timedelta

from app.models.models import AuditLog

logger = logging.getLogger(__name__)

AUDIT_RETENTION_DAYS = 180


def audit(db, action: str, operator: str, target: str = "", detail: str = "", commit: bool = False) -> None:
    """写一条审计日志；失败不阻断业务（仅错误日志）。"""
    try:
        db.add(AuditLog(
            action=action[:50],
            operator=(operator or "")[:100],
            target=(target or "")[:100],
            detail=(detail or "")[:500],
        ))
        if commit:
            db.commit()
    except Exception as e:
        logger.warning("审计日志写入失败 action=%s: %s", action, e)
        if commit:
            db.rollback()


def cleanup_old_audit_logs(db, days: int = AUDIT_RETENTION_DAYS) -> int:
    """清理超过保留期的审计日志，返回删除条数。"""
    cutoff = datetime.now() - timedelta(days=days)
    try:
        deleted = db.query(AuditLog).filter(AuditLog.created_at < cutoff).delete(synchronize_session=False)
        db.commit()
        if deleted:
            logger.info("审计日志清理：删除 %d 条（早于 %s）", deleted, cutoff.date())
        return int(deleted or 0)
    except Exception as e:
        db.rollback()
        logger.warning("审计日志清理失败: %s", e)
        return 0
