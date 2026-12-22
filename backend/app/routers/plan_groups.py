"""任务分组路由（v1.11.0）：分组为纯组织概念，仅用于任务的归类展示。

分组与执行/报告语义无关：列表附带组下任务数（task_count）；组内有任务时
删除被 409 拒绝（前端按钮同步置灰），需先移出任务。任务侧引用分组时校验
组存在（report_plans 路由 400）；组被外部直删时任务 group_id 经 FK SET NULL
自动置空，读取面回落「未分组」，不 500。
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import PlanGroup, ReportPlan
from app.routers.auth import get_current_user, require_role, TokenPayload
from app.schemas.report_plans import PlanGroupCreate, PlanGroupUpdate, PlanGroupOut

router = APIRouter()


def _counts(db: Session) -> dict:
    """组下任务数统计：{group_id: count}（一次 group-by，避免 N+1）。"""
    rows = (db.query(ReportPlan.group_id, func.count(ReportPlan.id))
            .filter(ReportPlan.group_id.isnot(None))
            .group_by(ReportPlan.group_id).all())
    return {gid: n for gid, n in rows}


def _group_out(g: PlanGroup, task_count: int = 0) -> dict:
    return {
        "id": g.id,
        "name": g.name,
        "description": g.description or "",
        "task_count": task_count,
        "created_at": g.created_at,
        "updated_at": g.updated_at,
    }


def _get_group_or_404(db: Session, group_id: int) -> PlanGroup:
    g = db.query(PlanGroup).filter(PlanGroup.id == group_id).first()
    if not g:
        raise HTTPException(status_code=404, detail="分组不存在")
    return g


@router.get("", response_model=list[PlanGroupOut])
async def list_groups(
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """分组列表（含组下任务数）。"""
    counts = _counts(db)
    groups = db.query(PlanGroup).order_by(PlanGroup.id.asc()).all()
    return [_group_out(g, counts.get(g.id, 0)) for g in groups]


@router.post("", response_model=PlanGroupOut, status_code=201)
async def create_group(
    data: PlanGroupCreate,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """创建分组。重名拒绝。"""
    name = (data.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="分组名称不能为空")
    if db.query(PlanGroup).filter(PlanGroup.name == name).first():
        raise HTTPException(status_code=400, detail="分组名称已存在")
    g = PlanGroup(name=name, description=(data.description or "").strip())
    db.add(g)
    db.commit()
    db.refresh(g)
    from app.services.audit_service import audit
    audit(db, "plan_group_create", user.sub, str(g.id), f"name={g.name}", commit=True)
    return _group_out(g, 0)


@router.put("/{group_id}", response_model=PlanGroupOut)
async def update_group(
    group_id: int,
    data: PlanGroupUpdate,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """更新分组（部分字段）。改名时重名拒绝。"""
    g = _get_group_or_404(db, group_id)
    patch = data.model_dump(exclude_unset=True)
    if "name" in patch:
        name = (patch["name"] or "").strip()
        if not name:
            raise HTTPException(status_code=400, detail="分组名称不能为空")
        dup = db.query(PlanGroup).filter(PlanGroup.name == name,
                                         PlanGroup.id != group_id).first()
        if dup:
            raise HTTPException(status_code=400, detail="分组名称已存在")
        g.name = name
    if "description" in patch:
        g.description = (patch["description"] or "").strip()
    db.commit()
    db.refresh(g)
    from app.services.audit_service import audit
    audit(db, "plan_group_update", user.sub, str(g.id),
          f"name={g.name} keys={','.join(sorted(patch))}", commit=True)
    return _group_out(g, _counts(db).get(g.id, 0))


@router.delete("/{group_id}")
async def delete_group(
    group_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """删除分组。组下有任务时拒绝（409）——需先把任务移出分组。

    本端点不触碰任务行；任务删除/改组走各自路由与 FK SET NULL。
    """
    g = _get_group_or_404(db, group_id)
    group_name = g.name
    n = _counts(db).get(group_id, 0)
    if n:
        raise HTTPException(status_code=409,
                            detail=f"分组下还有 {n} 个任务，无法删除；请先将其移出分组")
    db.delete(g)
    db.commit()
    from app.services.audit_service import audit
    audit(db, "plan_group_delete", user.sub, str(group_id), f"name={group_name}", commit=True)
    return {"message": "已删除"}
