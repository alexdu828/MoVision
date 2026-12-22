"""采集日志与游标查询（P1 可靠性：增量/全量采集可观测）。"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import CollectionCursor, CollectionRun, InspectionTemplate
from app.routers.auth import TokenPayload, get_current_user, require_role

router = APIRouter()


@router.get("/runs")
async def list_runs(
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    _u: TokenPayload = Depends(get_current_user),
):
    rows = db.query(CollectionRun).order_by(CollectionRun.id.desc()).limit(limit).all()
    return [{
        "id": r.id, "trigger_type": r.trigger_type, "mode": r.mode,
        "template_ids": r.template_ids, "status": r.status,
        "started_at": r.started_at, "finished_at": r.finished_at,
        "collected_count": r.collected_count, "skipped_count": r.skipped_count,
        "task_ids": r.task_ids or [], "error": r.error,
    } for r in rows]


@router.get("/cursors")
async def list_cursors(
    db: Session = Depends(get_db),
    _u: TokenPayload = Depends(get_current_user),
):
    names = {t.id: t.name for t in db.query(InspectionTemplate.id, InspectionTemplate.name).all()}
    rows = db.query(CollectionCursor).order_by(CollectionCursor.template_id.asc()).all()
    return [{
        "template_id": c.template_id,
        "template_name": names.get(c.template_id, "已删除模板"),
        "last_task_id": c.last_task_id,
        "last_collected_at": c.last_collected_at,
        "updated_at": c.updated_at,
    } for c in rows]


@router.post("/run")
async def trigger_collection(
    mode: str = Query("incremental"),
    template_id: int | None = Query(None),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """手动触发增量/全量采集。"""
    from fastapi import HTTPException
    if mode not in ("incremental", "full"):
        raise HTTPException(status_code=400, detail="mode 仅支持 incremental/full")
    from app.services.scheduler_service import collect_templates
    try:
        task_ids = await collect_templates(
            db, [template_id] if template_id else None,
            mode=mode, trigger_type="manual")
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"采集失败: {e}")
    from app.services.audit_service import audit
    audit(db, "collection_run", user.sub, str(template_id or "all"),
          f"mode={mode} tasks={len(task_ids)}", commit=True)
    return {"message": f"采集完成，共 {len(task_ids)} 个任务",
            "task_ids": task_ids, "mode": mode}
