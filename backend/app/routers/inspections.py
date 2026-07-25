"""巡检执行路由 - 手动触发与结果查询"""

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from datetime import datetime, timedelta, date, time
import logging

from app.database import get_db
from app.models.models import SystemSetting, InspectionTemplate, InspectionTask, InspectionResult, TaskStatus, ScheduleJob
from app.schemas.schemas import (
    InspectionTaskOut, InspectionResultOut, InspectionDetailOut,
)
from app.routers.auth import get_current_user, TokenPayload, get_zabbix_client
from app.services.inspector import InspectionEngine

router = APIRouter()


@router.post("/run/{template_id}", response_model=InspectionTaskOut)
async def run_inspection(
    template_id: int,
    schedule_job_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """手动触发一次巡检，可选关联巡检计划"""
    template = db.query(InspectionTemplate).filter(
        InspectionTemplate.id == template_id,
        InspectionTemplate.enabled == True,
    ).first()
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在或已禁用")

    # 动态解析 Zabbix 凭据：优先会话态，会话丢失（后端重启/重新部署）时
    # 自动回退系统设置中的 zabbix_api_token / zabbix_username+password，
    # 避免重启后会话态清空导致 user.zabbix_token 为空，host.get 报
    # [-32602] Invalid params（Zabbix 7.4 对空 Bearer token 的伪装错误）。
    zx_client = get_zabbix_client(user)
    engine = InspectionEngine(zx_client._auth_token)
    task = await engine.run(template, db)
    # 编排（周期报告生成发送 / 非周期一行摘要通知）下沉到 service 层，
    # router 仅做校验、鉴权与执行触发。
    from app.services.inspection_service import run_inspection_with_notify, trigger_ai_suggestions, trigger_ai_overview
    await run_inspection_with_notify(db, user, template, task, schedule_job_id)
    # 双触发编排：engine.run() 后 fire-and-forget 触发 AI 建议生成（主流程不 await）
    trigger_ai_suggestions(task.id)
    # 报告真 AI：同步 fire-and-forget 生成整段概览
    trigger_ai_overview(task.id)
    return task


@router.get("/tasks", response_model=list[InspectionTaskOut])
async def list_tasks(
    template_id: Optional[int] = Query(None),
    schedule_job_id: Optional[int] = Query(None),
    status: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """查询巡检任务列表"""
    query = db.query(InspectionTask).order_by(InspectionTask.id.desc())
    if template_id:
        query = query.filter(InspectionTask.template_id == template_id)
    if schedule_job_id:
        query = query.filter(InspectionTask.schedule_job_id == schedule_job_id)
    if status:
        query = query.filter(InspectionTask.status == status)
    tasks = query.limit(limit).all()
    return tasks



@router.get("/tasks/by-range", response_model=list[InspectionTaskOut])
async def list_tasks_by_range(
    start: str = Query(..., description="起始日期 YYYY-MM-DD"),
    end: str = Query(..., description="结束日期 YYYY-MM-DD"),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """按日期范围查询巡检任务（周日历视图用）"""
    try:
        start_dt = datetime.combine(date.fromisoformat(start), time.min)
        end_dt = datetime.combine(date.fromisoformat(end), time.max)
    except ValueError:
        raise HTTPException(status_code=400, detail="start/end 需为 YYYY-MM-DD 格式")
    tasks = (
        db.query(InspectionTask)
        .filter(InspectionTask.started_at >= start_dt,
                 InspectionTask.started_at <= end_dt)
        .order_by(InspectionTask.started_at.asc())
        .all()
    )
    return tasks


@router.get("/tasks/{task_id}", response_model=InspectionDetailOut)
async def get_task_detail(
    task_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """获取巡检任务详情（包含检查结果）"""
    task = db.query(InspectionTask).filter(InspectionTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    results = db.query(InspectionResult).filter(
        InspectionResult.task_id == task_id
    ).order_by(InspectionResult.severity.desc(), InspectionResult.host_name).all()
    return InspectionDetailOut(
        task=InspectionTaskOut.model_validate(task),
        results=[InspectionResultOut.model_validate(r) for r in results],
    )


@router.get("/tasks/{task_id}/summary")
async def get_task_summary(
    task_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """获取巡检任务统计摘要"""
    task = db.query(InspectionTask).filter(InspectionTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    results = db.query(InspectionResult).filter(
        InspectionResult.task_id == task_id
    ).all()

    # 按主机统计
    host_summary = {}
    for r in results:
        if r.host_name not in host_summary:
            host_summary[r.host_name] = {
                "host_name": r.host_name,
                "host_id": r.host_id,
                "total": 0, "healthy": 0, "warning": 0, "error": 0, "critical": 0,
            }
        host_summary[r.host_name]["total"] += 1
        if r.severity == "healthy":
            host_summary[r.host_name]["healthy"] += 1
        elif r.severity == "warning":
            host_summary[r.host_name]["warning"] += 1
        elif r.severity == "error":
            host_summary[r.host_name]["error"] += 1
        elif r.severity == "critical":
            host_summary[r.host_name]["critical"] += 1

    # 按检查类型统计
    type_summary = {}
    for r in results:
        if r.check_type not in type_summary:
            type_summary[r.check_type] = {
                "check_type": r.check_type,
                "check_name": r.check_name,
                "total": 0, "healthy": 0, "warning": 0, "error": 0, "critical": 0,
            }
        type_summary[r.check_type]["total"] += 1
        if r.severity == "healthy":
            type_summary[r.check_type]["healthy"] += 1
        elif r.severity == "warning":
            type_summary[r.check_type]["warning"] += 1
        elif r.severity == "error":
            type_summary[r.check_type]["error"] += 1
        elif r.severity == "critical":
            type_summary[r.check_type]["critical"] += 1

    return {
        "task_id": task_id,
        "status": task.status,
        "overall_score": task.overall_score,
        "total_hosts": task.total_hosts,
        "total_checks": task.total_checks,
        "healthy_count": task.healthy_count,
        "warning_count": task.warning_count,
        "error_count": task.error_count,
        "critical_count": task.critical_count,
        "host_summary": list(host_summary.values()),
        "type_summary": list(type_summary.values()),
    }
