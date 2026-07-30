"""定时任务调度路由"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from app.routers.auth import require_role
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import ScheduleJob, InspectionTemplate
from app.schemas.schemas import ScheduleCreate, ScheduleUpdate, ScheduleOut
from app.routers.auth import get_current_user, TokenPayload
from app.services.scheduler_service import SchedulerService

router = APIRouter()


def get_scheduler() -> SchedulerService:
    """获取调度器单例"""
    return SchedulerService()


@router.get("", response_model=list[ScheduleOut])
async def list_schedules(
    enabled: Optional[bool] = Query(None),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """获取所有定时任务"""
    query = db.query(ScheduleJob).order_by(ScheduleJob.id.desc())
    if enabled is not None:
        query = query.filter(ScheduleJob.enabled == enabled)
    jobs = query.all()
    return jobs


@router.get("/{job_id}", response_model=ScheduleOut)
async def get_schedule(
    job_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """获取单个定时任务"""
    job = db.query(ScheduleJob).filter(ScheduleJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="调度任务不存在")
    return job


@router.post("", response_model=ScheduleOut, status_code=201)
async def create_schedule(
    data: ScheduleCreate,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """创建定时任务"""
    # 验证模板存在且已启用
    template = db.query(InspectionTemplate).filter(InspectionTemplate.id == data.template_id).first()
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    if not template.enabled:
        raise HTTPException(status_code=400, detail="所选巡检模板已禁用，请先启用模板或更换其他模板")

    job = ScheduleJob(
        name=data.name,
        template_id=data.template_id,
        schedule_type=data.schedule_type,
        cron_expression=data.cron_expression,
        interval_seconds=data.interval_seconds,
        enabled=data.enabled,
        notify_method=data.notify_method,
        notify_target=data.notify_target,
        report_period=data.report_period,
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    # 注册到 APScheduler
    scheduler = get_scheduler()
    await scheduler.add_job(job)

    return job


@router.put("/{job_id}", response_model=ScheduleOut)
async def update_schedule(
    job_id: int,
    data: ScheduleUpdate,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """更新定时任务"""
    job = db.query(ScheduleJob).filter(ScheduleJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="调度任务不存在")

    update_data = data.model_dump(exclude_unset=True)

    # 若提供了 template_id，需校验模板是否存在且已启用
    if "template_id" in update_data and update_data["template_id"] is not None:
        tmpl = db.query(InspectionTemplate).filter(
            InspectionTemplate.id == update_data["template_id"]
        ).first()
        if not tmpl:
            raise HTTPException(status_code=404, detail="关联的巡检模板不存在")
        if not tmpl.enabled:
            raise HTTPException(status_code=400, detail="所选巡检模板已禁用，请先启用模板或更换其他模板")

    for key, value in update_data.items():
        setattr(job, key, value)
    db.commit()
    db.refresh(job)

    # 重新注册调度
    scheduler = get_scheduler()
    await scheduler.remove_job(job.id)
    if job.enabled:
        await scheduler.add_job(job)

    return job


@router.delete("/{job_id}")
async def delete_schedule(
    job_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """删除定时任务"""
    job = db.query(ScheduleJob).filter(ScheduleJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="调度任务不存在")

    # 从调度器中移除
    scheduler = get_scheduler()
    await scheduler.remove_job(job.id)

    db.delete(job)
    db.commit()
    return {"message": "已删除"}
