"""定时任务调度路由"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from app.routers.auth import require_role
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import ScheduleJob, InspectionTemplate
from app.schemas.schedules import ScheduleCreate, ScheduleUpdate, ScheduleOut
from app.routers.auth import get_current_user, TokenPayload
from app.services.scheduler_service import SchedulerService, validate_schedule_input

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
    # M12：digest 调度观测行由全局报告配置管理，不混入巡检调度列表
    query = db.query(ScheduleJob).filter(ScheduleJob.kind == "inspection").order_by(ScheduleJob.id.desc())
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
    job = db.query(ScheduleJob).filter(ScheduleJob.id == job_id, ScheduleJob.kind == "inspection").first()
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

    # 评审 M5：预校验调度参数（与注册路径同一解析器），非法直接 400，不留僵尸 DB 行
    err = validate_schedule_input(data.schedule_type, data.cron_expression, data.interval_seconds, data.run_at)
    if err:
        raise HTTPException(status_code=400, detail=err)

    job = ScheduleJob(
        name=data.name,
        kind="inspection",
        template_id=data.template_id,
        schedule_type=data.schedule_type,
        cron_expression=data.cron_expression,
        interval_seconds=data.interval_seconds,
        run_at=data.run_at if data.schedule_type == "once" else None,
        enabled=data.enabled,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    from app.services.audit_service import audit
    audit(db, "schedule_create", user.sub, str(job.id), f"name={job.name} cron={job.cron_expression or job.interval_seconds}s", commit=True)

    # 注册到 APScheduler（评审 M5：注册失败不吞——撤销 DB 行并报 5xx，
    # 避免"列表里有、实际永不触发"的僵尸任务）
    scheduler = get_scheduler()
    try:
        await scheduler.add_job(job)
    except Exception as e:
        db.delete(job)
        db.commit()
        raise HTTPException(status_code=500, detail=f"调度注册失败，任务已撤销: {e}")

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
    if job.kind != "inspection":
        raise HTTPException(status_code=400, detail="全局综合报告调度由系统设置维护，不可在此修改")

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

    # 评审 M5：更新后的调度配置预校验（与注册路径同一解析器），非法 400。
    # 校验合并后的生效配置：遗留坏行在任何编辑时都会被要求修正，僵尸任务无法续命
    err = validate_schedule_input(
        update_data.get("schedule_type", job.schedule_type),
        update_data.get("cron_expression", job.cron_expression),
        update_data.get("interval_seconds", job.interval_seconds),
        update_data.get("run_at", job.run_at),
        require_future=("run_at" in update_data or "schedule_type" in update_data),
    )
    if err:
        raise HTTPException(status_code=400, detail=err)

    # 切换到非单次类型时清空 run_at，避免遗留字段干扰展示/重排
    effective_type = update_data.get("schedule_type", job.schedule_type)
    effective_type = getattr(effective_type, "value", effective_type)
    if effective_type != "once":
        update_data["run_at"] = None

    for key, value in update_data.items():
        setattr(job, key, value)
    db.commit()
    db.refresh(job)
    from app.services.audit_service import audit
    audit(db, "schedule_update", user.sub, str(job.id), f"keys={','.join(sorted(update_data))}", commit=True)

    # 重新注册调度（评审 M5：注册失败不吞——配置已入库但调度器未生效时如实报 5xx，
    # 重启后端会按 DB 重放注册自愈）
    scheduler = get_scheduler()
    await scheduler.remove_job(job.id)
    if job.enabled:
        try:
            await scheduler.add_job(job)
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"配置已保存，但调度重新注册失败（重启后端可恢复）: {e}",
            )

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
    if job.kind != "inspection":
        raise HTTPException(status_code=400, detail="全局综合报告调度由系统设置维护，不可在此删除")

    # 从调度器中移除
    scheduler = get_scheduler()
    await scheduler.remove_job(job.id)

    name = job.name
    db.delete(job)
    db.commit()
    from app.services.audit_service import audit
    audit(db, "schedule_delete", user.sub, str(job_id), f"name={name}", commit=True)
    return {"message": "已删除"}
