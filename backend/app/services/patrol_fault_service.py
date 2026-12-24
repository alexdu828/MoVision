"""巡检故障单生命周期与处置服务。"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.models.models import (
    InspectionResult, PatrolFaultCase, PatrolFaultLog, Severity,
)

logger = logging.getLogger(__name__)

UNHEALTHY = {"warning", "error", "critical"}
SEV_RANK = {"warning": 1, "error": 2, "critical": 3}
SEV_LABEL = {"warning": "警告", "error": "错误", "critical": "严重"}
ACTIVE_STATUSES = ("pending", "disposing", "pending_recovery")
TEXT_LIMITS = {"root_cause": 1000, "action": 2000, "verify_note": 1000}


def sev_value(v: Any) -> str:
    return v.value if isinstance(v, Severity) else str(v or "").lower()


def issue_source_key(
    host_id: int | None, host_name: str | None,
    item_key: str | None, check_name: str | None,
    instance: str | None = None,
) -> str:
    """稳定身份键：host_id:item_key(或 check_name):instance，长度截断到 400。"""
    host_part = str(host_id) if host_id is not None else (host_name or "").strip()
    key_part = (item_key or check_name or "").strip()
    inst_part = (instance or "").strip()
    return f"{host_part}:{key_part}:{inst_part}"[:400]


def result_source_key(r: Any) -> str:
    return issue_source_key(
        getattr(r, "host_id", None), getattr(r, "host_name", None),
        getattr(r, "item_key", None), getattr(r, "check_name", None),
        getattr(r, "instance", None),
    )


def _title_for(host_name: str, check_name: str, value: str, unit: str = "") -> str:
    val = f"{value or ''}{unit or ''}"
    return f"{host_name or '—'} — {check_name or '巡检项'}：{val}"[:500]


def add_log(db: Session, case_id: int, actor: str, kind: str, detail: str = "",
            at: datetime | None = None) -> None:
    db.add(PatrolFaultLog(
        case_id=case_id, actor=(actor or "system")[:100], kind=kind[:30],
        detail=(detail or "")[:2000], at=at or datetime.now(),
    ))


def serialize_case(c: PatrolFaultCase, logs: list[PatrolFaultLog] | None = None) -> dict:
    return {
        "id": c.id,
        "source_key": c.source_key,
        "host_id": c.host_id,
        "host_name": c.host_name or "",
        "check_name": c.check_name or "",
        "item_key": c.item_key or "",
        "instance": c.instance or "",
        "title": c.title or "",
        "severity": c.severity or "warning",
        "severity_label": SEV_LABEL.get(c.severity or "", "警告"),
        "current_value": c.current_value or "",
        "first_seen_at": c.first_seen_at.strftime("%Y-%m-%d %H:%M:%S") if c.first_seen_at else "",
        "last_seen_at": c.last_seen_at.strftime("%Y-%m-%d %H:%M:%S") if c.last_seen_at else "",
        "recovered_at": c.recovered_at.strftime("%Y-%m-%d %H:%M:%S") if c.recovered_at else "",
        "closed_at": c.closed_at.strftime("%Y-%m-%d %H:%M:%S") if c.closed_at else "",
        "status": c.status,
        "owner": c.owner or "",
        "root_cause": c.root_cause or "",
        "action": c.action or "",
        "verify_note": c.verify_note or "",
        "disposed_at": c.disposed_at.strftime("%Y-%m-%d %H:%M:%S") if c.disposed_at else "",
        "close_reason": c.close_reason or "",
        "prev_case_id": c.prev_case_id,
        "logs": [
            {
                "id": lg.id, "at": lg.at.strftime("%Y-%m-%d %H:%M:%S") if lg.at else "",
                "actor": lg.actor or "", "kind": lg.kind or "", "detail": lg.detail or "",
            }
            for lg in (logs or [])
        ],
    }


def _find_active(db: Session, source_key: str) -> PatrolFaultCase | None:
    return db.query(PatrolFaultCase).filter(
        PatrolFaultCase.source_key == source_key,
        PatrolFaultCase.closed_at.is_(None),
    ).first()


def _last_closed(db: Session, source_key: str) -> PatrolFaultCase | None:
    return db.query(PatrolFaultCase).filter(
        PatrolFaultCase.source_key == source_key,
        PatrolFaultCase.closed_at.is_not(None),
    ).order_by(PatrolFaultCase.closed_at.desc(), PatrolFaultCase.id.desc()).first()


def sync_results(db: Session, results: list, now: datetime | None = None) -> dict:
    """根据一次巡检任务的结果更新故障单生命周期（不 commit，由调用方提交）。

    同一 key 在一批结果中取 checked_at 最新一条（同时间取 id 最大）。
    - 非健康：无活跃单则新建，有则刷新 last_seen/level/value（复发关联上一单）
    - 健康：关闭活跃单；已有处置措施 → handled，否则 recovered_unhandled
    """
    now = now or datetime.now()
    latest: dict[str, Any] = {}
    for r in results or []:
        key = result_source_key(r)
        checked = getattr(r, "checked_at", None) or now
        rid = getattr(r, "id", 0) or 0
        cur = latest.get(key)
        if cur is None:
            latest[key] = r
        else:
            cur_time = getattr(cur, "checked_at", None) or now
            if (checked, rid) >= (cur_time, getattr(cur, "id", 0) or 0):
                latest[key] = r

    opened = closed = updated = 0
    for key, r in latest.items():
        sev = sev_value(getattr(r, "severity", ""))
        checked = getattr(r, "checked_at", None) or now
        host_name = (getattr(r, "host_name", "") or "")[:200]
        check_name = (getattr(r, "check_name", "") or "")[:200]
        current_value = f"{getattr(r, 'current_value', '') or ''}{getattr(r, 'unit', '') or ''}"[:200]
        title = _title_for(host_name, check_name, current_value)
        case = _find_active(db, key)

        if sev in UNHEALTHY:
            if case is None:
                prev = _last_closed(db, key)
                case = PatrolFaultCase(
                    source_key=key,
                    host_id=getattr(r, "host_id", None),
                    host_name=host_name, check_name=check_name,
                    item_key=(getattr(r, "item_key", "") or "")[:512],
                    instance=(getattr(r, "instance", "") or "")[:200],
                    title=title, severity=sev, current_value=current_value,
                    first_seen_at=checked, last_seen_at=checked,
                    status="pending", prev_case_id=prev.id if prev else None,
                )
                db.add(case)
                db.flush()
                add_log(db, case.id, "system", "created",
                        "复发（关联上一周期）" if prev else "巡检发现异常", at=checked)
                opened += 1
            else:
                if case.last_seen_at and checked < case.last_seen_at:
                    continue  # 乱序到达的旧任务结果，不回退最新状态
                case.last_seen_at = checked
                case.current_value = current_value
                case.title = title
                case.host_name = host_name
                case.check_name = check_name
                if SEV_RANK.get(sev, 0) > SEV_RANK.get(case.severity or "", 0):
                    case.severity = sev
                updated += 1
        elif sev == "healthy" and case is not None:
            # 若之后已有更新的异常结果，不因旧任务/乱序健康结果误关单
            newer_abnormal = db.query(InspectionResult.id).filter(
                InspectionResult.host_id == getattr(r, "host_id", None),
                InspectionResult.item_key == (getattr(r, "item_key", "") or ""),
                InspectionResult.checked_at > checked,
                InspectionResult.severity.in_(UNHEALTHY),
            ).first()
            if newer_abnormal:
                continue
            case.recovered_at = checked
            case.closed_at = checked
            has_action = bool((case.action or "").strip())
            if case.status in ("disposing", "pending_recovery") and has_action:
                case.status = "handled"
                case.close_reason = "auto_handled"
                add_log(db, case.id, "system", "recovered", "巡检结果恢复健康，自动结单", at=checked)
            else:
                case.status = "recovered_unhandled"
                case.close_reason = "auto_unhandled"
                add_log(db, case.id, "system", "recovered", "巡检结果恢复健康，尚未登记处置记录", at=checked)
            closed += 1
    db.flush()
    return {"opened": opened, "updated": updated, "closed": closed}


def apply_hook(db: Session, results: list) -> None:
    """巡检完成钩子：同步故障单并提交（失败只记日志，不影响巡检）。"""
    try:
        sync_results(db, results)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.warning("巡检故障单同步失败: %s", e)


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    text = str(value).strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def _clean_text(field: str, value: Any) -> str:
    limit = TEXT_LIMITS.get(field, 1000)
    return str(value or "").strip()[:limit]


def _upsert_active_case(db: Session, payload: dict) -> PatrolFaultCase:
    key = str(payload.get("source_key") or "").strip()[:400]
    if not key:
        raise ValueError("source_key 不能为空")
    case = _find_active(db, key)
    if case is None:
        prev = _last_closed(db, key)
        first_seen = _parse_dt(payload.get("triggered_at")) or _parse_dt(payload.get("first_seen_at")) or datetime.now()
        case = PatrolFaultCase(
            source_key=key,
            host_id=payload.get("host_id"),
            host_name=str(payload.get("host_name") or "")[:200],
            check_name=str(payload.get("check_name") or "")[:200],
            item_key=str(payload.get("item_key") or "")[:512],
            instance=str(payload.get("instance") or "")[:200],
            title=str(payload.get("title") or payload.get("description") or "")[:500],
            severity=str(payload.get("severity") or "warning")[:20],
            current_value=str(payload.get("current_value") or "")[:200],
            first_seen_at=first_seen, last_seen_at=first_seen,
            status="pending", prev_case_id=prev.id if prev else None,
        )
        db.add(case)
        db.flush()
        add_log(db, case.id, str(payload.get("actor") or "system"), "created",
                "平台登记处置" if payload.get("action") else "主动登记故障单")
    else:
        # 用活跃问题行的最新快照修正字段
        for attr, src, lim in (
            ("host_name", "host_name", 200), ("check_name", "check_name", 200),
            ("title", "title", 500), ("severity", "severity", 20),
            ("current_value", "current_value", 200),
        ):
            if payload.get(src):
                setattr(case, attr, str(payload.get(src))[:lim])
        if payload.get("item_key"):
            case.item_key = str(payload["item_key"])[:512]
        if payload.get("instance"):
            case.instance = str(payload["instance"])[:200]
        if payload.get("host_id") is not None:
            case.host_id = payload.get("host_id")
    return case


def _log_detail(case: PatrolFaultCase) -> str:
    parts = []
    if case.root_cause:
        parts.append(f"根因：{case.root_cause}")
    if case.action:
        parts.append(f"措施：{case.action}")
    if case.verify_note:
        parts.append(f"验证：{case.verify_note}")
    return "；".join(parts)[:2000]


def _apply_disposition_fields(case: PatrolFaultCase, payload: dict) -> None:
    if "root_cause" in payload:
        case.root_cause = _clean_text("root_cause", payload.get("root_cause"))
    if "action" in payload:
        case.action = _clean_text("action", payload.get("action"))
    if "verify_note" in payload:
        case.verify_note = _clean_text("verify_note", payload.get("verify_note"))


def dispose_case(db: Session, payload: dict, actor: str) -> PatrolFaultCase:
    """登记/更新巡检故障单处置（未结单 upsert）。返回故障单，不 commit。"""
    action = _clean_text("action", payload.get("action"))
    if not action:
        raise ValueError("处置措施不能为空")
    payload = {**payload, "actor": actor, "action": action}
    case = _upsert_active_case(db, payload)
    if case.closed_at is not None:
        raise ValueError("该故障单已结单，不能修改处置")
    _apply_disposition_fields(case, payload)
    case.owner = str(payload.get("owner") or actor or case.owner or "")[:100]
    now = datetime.now()
    case.disposed_at = now
    case.status = "pending_recovery" if payload.get("completed") else "disposing"
    add_log(db, case.id, actor, "disposed",
            ("措施已完成，等待恢复；" if payload.get("completed") else "登记处置；") + _log_detail(case),
            at=now)
    db.flush()
    return case


def update_case(db: Session, case: PatrolFaultCase, payload: dict, actor: str) -> PatrolFaultCase:
    """更新处置记录 / 标记待恢复 / 补录已恢复故障。"""
    if case.status == "dismissed":
        raise ValueError("已忽略的故障单不能修改")

    # 已恢复未登记：补录后转已处理，恢复时间/结单时间保持原值
    if case.status == "recovered_unhandled":
        _apply_disposition_fields(case, payload)
        if not (case.action or "").strip():
            raise ValueError("补录处置记录时处置措施不能为空")
        case.owner = str(payload.get("owner") or actor or case.owner or "")[:100]
        case.disposed_at = datetime.now()
        case.status = "handled"
        case.close_reason = "manual_backfill"
        add_log(db, case.id, actor, "closed", "补录处置记录：" + _log_detail(case))
        db.flush()
        return case

    _apply_disposition_fields(case, payload)
    if payload.get("owner"):
        case.owner = str(payload["owner"])[:100]
    if "completed" in payload and case.closed_at is None:
        if payload.get("completed"):
            if not (case.action or "").strip():
                raise ValueError("标记处置完成前需填写处置措施")
            case.status = "pending_recovery"
        else:
            case.status = "disposing"
    if case.status == "pending" and (case.action or "").strip():
        case.status = "disposing"
    if (case.action or "").strip() and case.disposed_at is None:
        case.disposed_at = datetime.now()
    add_log(db, case.id, actor, "updated", _log_detail(case) or "更新处置记录")
    db.flush()
    return case


def dismiss_case(db: Session, case: PatrolFaultCase, reason: str, actor: str) -> PatrolFaultCase:
    reason = str(reason or "").strip()[:1000]
    if not reason:
        raise ValueError("忽略原因不能为空")
    if case.closed_at is not None:
        raise ValueError("该故障单已结单，不能忽略")
    now = datetime.now()
    case.status = "dismissed"
    case.close_reason = "dismissed"
    case.closed_at = now
    case.verify_note = reason[:1000]
    add_log(db, case.id, actor, "dismissed", f"忽略原因：{reason}", at=now)
    db.flush()
    return case


def latest_cases_by_key(db: Session, keys: list[str]) -> dict[str, PatrolFaultCase]:
    """按 source_key 返回最新一条故障单（含已结单），用于活跃列表状态覆盖。"""
    if not keys:
        return {}
    rows = db.query(PatrolFaultCase).filter(
        PatrolFaultCase.source_key.in_(keys)
    ).order_by(PatrolFaultCase.id.asc()).all()
    out: dict[str, PatrolFaultCase] = {}
    for row in rows or []:
        out[row.source_key] = row
    return out


def cleanup_fault_history(db: Session, days: int | None = None) -> dict[str, int]:
    """清理超过保留期的故障单、日志与 Zabbix 恢复历史。"""
    from app.config import settings
    from app.models.models import ZabbixRecoveryEvent
    keep = settings.FAULT_HISTORY_RETENTION_DAYS if days is None else int(days)
    cutoff = datetime.now() - timedelta(days=keep)
    counts = {"patrol_fault_cases": 0, "patrol_fault_logs": 0, "zabbix_recovery_events": 0}
    try:
        old_ids = [r[0] for r in db.query(PatrolFaultCase.id).filter(
            PatrolFaultCase.closed_at.is_not(None),
            PatrolFaultCase.closed_at < cutoff,
        ).all()]
        if old_ids:
            counts["patrol_fault_logs"] = int(
                db.query(PatrolFaultLog).filter(PatrolFaultLog.case_id.in_(old_ids))
                .delete(synchronize_session=False) or 0)
            counts["patrol_fault_cases"] = int(
                db.query(PatrolFaultCase).filter(PatrolFaultCase.id.in_(old_ids))
                .delete(synchronize_session=False) or 0)
        from zoneinfo import ZoneInfo
        cutoff_epoch = int(cutoff.replace(tzinfo=ZoneInfo(settings.APP_TIMEZONE)).timestamp())
        counts["zabbix_recovery_events"] = int(
            db.query(ZabbixRecoveryEvent)
            .filter(ZabbixRecoveryEvent.recovery_clock < cutoff_epoch)
            .delete(synchronize_session=False) or 0)
        db.commit()
        return counts
    except Exception as e:
        db.rollback()
        logger.warning("故障历史清理失败: %s", e)
        return {k: 0 for k in counts}
