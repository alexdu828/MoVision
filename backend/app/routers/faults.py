"""故障历史与巡检故障单处置路由。"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.models import (
    PatrolFaultCase, PatrolFaultLog, ZabbixRecoveryEvent,
)
from app.routers.auth import TokenPayload, get_current_user, require_role
from app.services import patrol_fault_service as svc
from app.services import zabbix_recovery_service as zsvc
from app.services.audit_service import audit

logger = logging.getLogger(__name__)
router = APIRouter()

LEVEL_LABELS = {
    "crit": "严重", "high": "错误 / 较高", "warn": "警告", "info": "信息",
}
ZABBIX_SEV_LABELS = {0: "未分类", 1: "信息", 2: "警告", 3: "一般严重", 4: "严重", 5: "灾难"}


class DispositionPayload(BaseModel):
    source_key: str = Field(..., max_length=400)
    title: str = Field(default="", max_length=500)
    host_id: int | None = None
    host_name: str = Field(default="", max_length=200)
    check_name: str = Field(default="", max_length=200)
    item_key: str = Field(default="", max_length=512)
    instance: str = Field(default="", max_length=200)
    severity: str = Field(default="warning", max_length=20)
    current_value: str = Field(default="", max_length=200)
    triggered_at: str | None = Field(default=None, max_length=40)
    root_cause: str = Field(default="", max_length=1000)
    action: str = Field(..., min_length=1, max_length=2000)
    verify_note: str = Field(default="", max_length=1000)
    owner: str = Field(default="", max_length=100)
    completed: bool = False


class CaseUpdatePayload(BaseModel):
    root_cause: str | None = Field(default=None, max_length=1000)
    action: str | None = Field(default=None, max_length=2000)
    verify_note: str | None = Field(default=None, max_length=1000)
    owner: str | None = Field(default=None, max_length=100)
    completed: bool | None = None


class DismissPayload(BaseModel):
    reason: str = Field(..., min_length=1, max_length=1000)

class BatchCaseItem(BaseModel):
    source_key: str = Field(..., min_length=1, max_length=400)
    title: str = Field(default="", max_length=500)
    host_id: int | None = None
    host_name: str = Field(default="", max_length=200)
    check_name: str = Field(default="", max_length=200)
    item_key: str = Field(default="", max_length=512)
    instance: str = Field(default="", max_length=200)
    severity: str = Field(default="warning", max_length=20)
    current_value: str = Field(default="", max_length=200)
    triggered_at: str | None = Field(default=None, max_length=40)


class BatchDispositionPayload(BaseModel):
    items: list[BatchCaseItem] = Field(..., min_length=1, max_length=200)
    root_cause: str = Field(default="", max_length=1000)
    action: str = Field(..., min_length=1, max_length=2000)
    verify_note: str = Field(default="", max_length=1000)
    owner: str = Field(default="", max_length=100)
    completed: bool = False


def _dt_to_epoch(dt: datetime | None) -> int:
    if dt is None:
        return 0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(settings.APP_TIMEZONE))
    return int(dt.timestamp())


def _patrol_level(sev: str) -> str:
    return "crit" if sev == "critical" else "high" if sev == "error" else "warn"


def _zabbix_level(sev: int) -> str:
    return "crit" if sev >= 4 else "high" if sev == 3 else "warn" if sev == 2 else "info"


def _serialize_patrol_resolved(c: PatrolFaultCase) -> dict:
    clock = _dt_to_epoch(c.first_seen_at)
    end_dt = c.recovered_at or c.closed_at
    r_clock = _dt_to_epoch(end_dt)
    duration = max(0, r_clock - clock) if clock and r_clock else None
    return {
        "source": "patrol",
        "key": f"patrol-case-{c.id}",
        "case_id": c.id,
        "status": c.status,
        "title": c.title or f"{c.host_name} — {c.check_name}",
        "severity": _patrol_level(c.severity or "warning"),
        "severity_raw": c.severity or "warning",
        "severity_label": svc.SEV_LABEL.get(c.severity or "", "警告"),
        "clock": clock,
        "r_clock": r_clock,
        "duration_seconds": duration,
        "first_seen_at": c.first_seen_at.strftime("%Y-%m-%d %H:%M:%S") if c.first_seen_at else "",
        "recovered_at": c.recovered_at.strftime("%Y-%m-%d %H:%M:%S") if c.recovered_at else "",
        "closed_at": c.closed_at.strftime("%Y-%m-%d %H:%M:%S") if c.closed_at else "",
        "hosts": [{"hostid": c.host_id, "name": c.host_name}] if c.host_name else [],
        "host_name": c.host_name or "",
        "check_name": c.check_name or "",
        "owner": c.owner or "",
        "root_cause": c.root_cause or "",
        "action": c.action or "",
        "verify_note": c.verify_note or "",
        "disposed_at": c.disposed_at.strftime("%Y-%m-%d %H:%M:%S") if c.disposed_at else "",
        "close_reason": c.close_reason or "",
        "prev_case_id": c.prev_case_id,
        "acknowledged": None,
    }


def _serialize_zabbix_resolved(r: ZabbixRecoveryEvent) -> dict:
    sev = int(r.severity or 0)
    hosts = r.hosts or []
    return {
        "source": "zabbix",
        "key": f"zabbix-rec-{r.recovery_eventid}",
        "eventid": str(r.problem_eventid or ""),
        "recovery_eventid": r.recovery_eventid,
        "problem_eventid": r.problem_eventid,
        "triggerid": r.triggerid,
        "title": r.name or "",
        "severity": _zabbix_level(sev),
        "severity_raw": sev,
        "severity_label": ZABBIX_SEV_LABELS.get(sev, "未知"),
        "clock": int(r.problem_clock or 0),
        "r_clock": int(r.recovery_clock or 0),
        "duration_seconds": r.duration_seconds,
        "acknowledged": bool(r.acknowledged),
        "hosts": hosts,
        "host_group_ids": r.host_group_ids or [],
        "close_reason": "auto_recovered",
    }


def _case_query(db: Session, days: int, keyword: str, level: str, include_dismissed: bool):
    cutoff = datetime.now() - timedelta(days=days)
    q = db.query(PatrolFaultCase).filter(
        PatrolFaultCase.closed_at.is_not(None),
        PatrolFaultCase.closed_at >= cutoff,
    )
    if include_dismissed:
        q = q.filter(PatrolFaultCase.status.in_(["handled", "recovered_unhandled", "dismissed"]))
    else:
        q = q.filter(PatrolFaultCase.status.in_(["handled", "recovered_unhandled"]))
    if level and level != "all":
        back = {"crit": "critical", "high": "error", "warn": "warning"}.get(level)
        if back:
            q = q.filter(PatrolFaultCase.severity == back)
        else:
            q = q.filter(PatrolFaultCase.id < 0)
    if keyword:
        like = f"%{keyword}%"
        q = q.filter(or_(
            PatrolFaultCase.title.ilike(like),
            PatrolFaultCase.host_name.ilike(like),
            PatrolFaultCase.check_name.ilike(like),
        ))
    return q


def _recovery_query(db: Session, days: int, keyword: str, level: str):
    cutoff = int(time.time()) - days * 86400
    q = db.query(ZabbixRecoveryEvent).filter(ZabbixRecoveryEvent.recovery_clock >= cutoff)
    if level and level != "all":
        if level == "crit":
            q = q.filter(ZabbixRecoveryEvent.severity >= 4)
        elif level == "high":
            q = q.filter(ZabbixRecoveryEvent.severity == 3)
        elif level == "warn":
            q = q.filter(ZabbixRecoveryEvent.severity == 2)
        else:
            q = q.filter(ZabbixRecoveryEvent.severity <= 1)
    if keyword:
        like = f"%{keyword}%"
        q = q.filter(or_(
            ZabbixRecoveryEvent.name.ilike(like),
            cast(ZabbixRecoveryEvent.hosts, String).ilike(like),
        ))
    return q


def _filter_groups_zabbix(items: list[dict], gids: set[str]) -> list[dict]:
    if not gids:
        return items
    return [i for i in items if gids.intersection(str(x) for x in (i.get("host_group_ids") or []))]


def _stats(db: Session, days: int) -> dict:
    """窗口内已处理故障统计（不含忽略），MTTR 按已知持续时长均值。"""
    patrol_cutoff = datetime.now() - timedelta(days=days)
    pcases = db.query(PatrolFaultCase).filter(
        PatrolFaultCase.status.in_(["handled", "recovered_unhandled"]),
        PatrolFaultCase.closed_at.is_not(None),
        PatrolFaultCase.closed_at >= patrol_cutoff,
    ).all()
    cutoff_epoch = int(time.time()) - days * 86400
    zrows = db.query(ZabbixRecoveryEvent).filter(
        ZabbixRecoveryEvent.recovery_clock >= cutoff_epoch
    ).all()
    durations: list[float] = []
    for c in pcases:
        if c.first_seen_at and (c.recovered_at or c.closed_at):
            end = _dt_to_epoch(c.recovered_at or c.closed_at)
            start = _dt_to_epoch(c.first_seen_at)
            if end >= start:
                durations.append(end - start)
    for r in zrows:
        if r.problem_clock is not None and r.duration_seconds is not None:
            durations.append(float(r.duration_seconds))
    return {
        "patrol_count": len(pcases),
        "zabbix_count": len(zrows),
        "total": len(pcases) + len(zrows),
        "mttr_seconds": round(sum(durations) / len(durations), 1) if durations else None,
    }


@router.get("/resolved")
def get_resolved_faults(
    days: int = Query(7, ge=1, le=180),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    source: str = Query("all", pattern="^(all|patrol|zabbix)$"),
    keyword: str = Query("", max_length=100),
    level: str = Query("all", pattern="^(all|crit|high|warn|info)$"),
    host_group_ids: str | None = Query(None, description="逗号分隔主机组ID，仅过滤 Zabbix 历史"),
    include_dismissed: bool = Query(False),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """已处理故障分页查询：巡检处置故障单 + 本地 Zabbix 恢复历史。"""
    kw = (keyword or "").strip()
    gids = {g.strip() for g in (host_group_ids or "").split(",") if g.strip()}
    offset = (page - 1) * page_size
    need = offset + page_size

    patrol_items: list[dict] = []
    zabbix_items: list[dict] = []
    patrol_total = 0
    zabbix_total = 0

    if source in ("all", "patrol"):
        q = _case_query(db, days, kw, level, include_dismissed)
        patrol_total = q.count()
        rows = q.order_by(PatrolFaultCase.closed_at.desc(), PatrolFaultCase.id.desc()).limit(need).all()
        patrol_items = [_serialize_patrol_resolved(c) for c in rows]

    if source in ("all", "zabbix"):
        q = _recovery_query(db, days, kw, level)
        if gids:
            # JSON 主机组过滤：候选限量后在内存过滤，保证口径与实时查询一致
            rows = q.order_by(ZabbixRecoveryEvent.recovery_clock.desc(),
                              ZabbixRecoveryEvent.recovery_eventid.desc()).limit(10000).all()
            all_items = _filter_groups_zabbix([_serialize_zabbix_resolved(r) for r in rows], gids)
            zabbix_total = len(all_items)
            zabbix_items = all_items[:need]
        else:
            zabbix_total = q.count()
            rows = q.order_by(ZabbixRecoveryEvent.recovery_clock.desc(),
                              ZabbixRecoveryEvent.recovery_eventid.desc()).limit(need).all()
            zabbix_items = [_serialize_zabbix_resolved(r) for r in rows]

    merged = patrol_items + zabbix_items
    merged.sort(key=lambda x: (int(x.get("r_clock") or 0), str(x.get("key") or "")), reverse=True)
    items = merged[offset:offset + page_size]
    state = zsvc.ensure_state_dict(db)
    return {
        "items": items,
        "total": patrol_total + zabbix_total,
        "page": page,
        "page_size": page_size,
        "days": days,
        "source_counts": {"patrol": patrol_total, "zabbix": zabbix_total},
        "stats": _stats(db, days),
        "sync": state,
    }


@router.post("/patrol-cases")
def create_or_update_case(
    payload: DispositionPayload,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(require_role("operator")),
):
    try:
        try:
            case = svc.dispose_case(db, payload.model_dump(), user.sub)
            db.commit()
        except IntegrityError:
            # 并发首次登记同一 source_key：唯一索引冲突后重查活跃单并更新
            db.rollback()
            case = svc.dispose_case(db, payload.model_dump(), user.sub)
            db.commit()
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    audit(db, "patrol_fault_dispose", user.sub, str(case.id),
          f"status={case.status} action={case.action[:80]}", commit=True)
    logs = db.query(PatrolFaultLog).filter(PatrolFaultLog.case_id == case.id).order_by(PatrolFaultLog.id.asc()).all()
    return svc.serialize_case(case, logs)


@router.post("/patrol-cases/batch")
def batch_dispose_cases(
    payload: BatchDispositionPayload,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(require_role("operator")),
):
    """批量登记巡检故障处置：同一组措施应用到多条巡检问题，单事务全成功或全回滚。"""
    shared = {
        "root_cause": payload.root_cause,
        "action": payload.action,
        "verify_note": payload.verify_note,
        "completed": payload.completed,
        "owner": payload.owner,
    }
    ids: list[int] = []
    try:
        for attempt in range(2):
            try:
                ids = []
                for item in payload.items:
                    data = {**item.model_dump(), **shared}
                    case = svc.dispose_case(db, data, user.sub)
                    ids.append(case.id)
                db.commit()
                break
            except IntegrityError:
                db.rollback()
                if attempt == 1:
                    raise
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except IntegrityError:
        raise HTTPException(status_code=409, detail="批量处置存在并发冲突，请重试")
    audit(db, "patrol_fault_batch_dispose", user.sub, f"count={len(ids)}",
          f"ids={','.join(str(i) for i in ids)[:300]} action={payload.action[:100]}", commit=True)
    return {"saved": len(ids), "ids": ids}


@router.patch("/patrol-cases/{case_id}")
def patch_case(
    case_id: int,
    payload: CaseUpdatePayload,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(require_role("operator")),
):
    case = db.get(PatrolFaultCase, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="故障单不存在")
    data = {k: v for k, v in payload.model_dump().items() if v is not None}
    try:
        case = svc.update_case(db, case, data, user.sub)
        db.commit()
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    audit(db, "patrol_fault_update", user.sub, str(case.id),
          f"status={case.status}", commit=True)
    logs = db.query(PatrolFaultLog).filter(PatrolFaultLog.case_id == case.id).order_by(PatrolFaultLog.id.asc()).all()
    return svc.serialize_case(case, logs)


@router.post("/patrol-cases/{case_id}/dismiss")
def dismiss_case(
    case_id: int,
    payload: DismissPayload,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(require_role("admin")),
):
    case = db.get(PatrolFaultCase, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="故障单不存在")
    try:
        case = svc.dismiss_case(db, case, payload.reason, user.sub)
        db.commit()
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    audit(db, "patrol_fault_dismiss", user.sub, str(case.id), payload.reason[:200], commit=True)
    logs = db.query(PatrolFaultLog).filter(PatrolFaultLog.case_id == case.id).order_by(PatrolFaultLog.id.asc()).all()
    return svc.serialize_case(case, logs)


@router.get("/sync-status")
def sync_status(
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    return zsvc.ensure_state_dict(db)


@router.post("/zabbix-sync")
async def sync_zabbix_now(
    force_full: bool = Query(False),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(require_role("operator")),
):
    try:
        res = await zsvc.sync_recovery_history(db, user=user, force_full=force_full)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Zabbix 恢复历史同步失败: {e}")
    audit(db, "zabbix_recovery_sync", user.sub, "", f"skipped={res.get('skipped')}", commit=True)
    return res
