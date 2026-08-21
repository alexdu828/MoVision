"""周期性报告路由（日/周/月）"""

import logging
from datetime import datetime, timedelta, date, time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import PeriodicReport, PeriodicReportTask
from app.routers.auth import get_current_user, TokenPayload
from app.services.periodic_aggregator import PeriodicAggregator

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/configs")
async def list_configs(
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """列出所有周期性报告配置"""
    configs = db.query(PeriodicReport).order_by(PeriodicReport.id.desc()).all()
    return [
        {
            "id": c.id, "name": c.name, "period": c.period,
            "plan_ids": c.plan_ids, "cron_expression": c.cron_expression,
            "compare_enabled": c.compare_enabled, "enabled": c.enabled,
            "notify_method": c.notify_method, "notify_target": c.notify_target,
            "last_run_at": c.last_run_at.isoformat() if c.last_run_at else None,
            "created_at": c.created_at.isoformat() if c.created_at else None,
        }
        for c in configs
    ]


@router.post("/configs")
async def create_config(
    data: dict,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """创建周期性报告配置"""
    period = data.get("period", "daily")
    cron = data.get("cron_expression", "0 8 * * *")
    if not cron:
        cron = {"daily": "0 8 * * *", "weekly": "0 9 * * 1", "monthly": "0 9 1 * *"}.get(period, "0 8 * * *")

    cfg = PeriodicReport(
        name=data["name"], period=period,
        plan_ids=data.get("plan_ids", []),
        cron_expression=cron,
        compare_enabled=data.get("compare_enabled", True),
        notify_method=data.get("notify_method", ""),
        notify_target=data.get("notify_target", ""),
        enabled=data.get("enabled", True),
    )
    db.add(cfg)
    db.commit()
    db.refresh(cfg)
    return {"id": cfg.id, "name": cfg.name}


@router.put("/configs/{cid}")
async def update_config(
    cid: int, data: dict,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """更新周期性报告配置"""
    cfg = db.query(PeriodicReport).filter(PeriodicReport.id == cid).first()
    if not cfg:
        raise HTTPException(status_code=404, detail="配置不存在")
    for k in ("name", "period", "plan_ids", "cron_expression", "compare_enabled", "notify_method", "notify_target", "enabled"):
        if k in data:
            setattr(cfg, k, data[k])
    db.commit()
    return {"message": "已更新"}


@router.delete("/configs/{cid}")
async def delete_config(
    cid: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """删除周期性报告配置"""
    cfg = db.query(PeriodicReport).filter(PeriodicReport.id == cid).first()
    if not cfg:
        raise HTTPException(status_code=404, detail="配置不存在")
    db.query(PeriodicReportTask).filter(PeriodicReportTask.config_id == cid).delete()
    db.delete(cfg)
    db.commit()
    return {"message": "已删除"}


@router.post("/generate/{cid}")
async def generate_report(
    cid: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """手动生成周期性报告"""
    cfg = db.query(PeriodicReport).filter(PeriodicReport.id == cid).first()
    if not cfg:
        raise HTTPException(status_code=404, detail="配置不存在")

    now = datetime.now()
    period_days = {"daily": 1, "weekly": 7, "monthly": 30}.get(cfg.period, 1)
    date_start = now - timedelta(days=period_days)
    date_end = now

    # 聚合
    agg = PeriodicAggregator(db, cfg.plan_ids or [], date_start, date_end)
    data = agg.aggregate()

    # 上周期对比
    prev_start = date_start - timedelta(days=period_days)
    prev_agg = PeriodicAggregator(db, cfg.plan_ids or [], prev_start, date_start)
    prev_data = prev_agg.aggregate()
    delta = agg.calc_delta(prev_data)

    # 保存任务记录
    task = PeriodicReportTask(
        config_id=cid, period_type=cfg.period,
        date_start=date_start, date_end=date_end,
        avg_score=data["avg_score"], total_tasks=data["total_tasks"],
        total_hosts=data["total_hosts"], total_issues=data["total_issues"],
        recovered_count=data["recovered_count"],
        prev_avg_score=prev_data.get("avg_score"),
        score_delta=delta.get("score_delta"),
        summary_json={"current": data, "previous": prev_data, "delta": delta},
    )
    db.add(task)
    cfg.last_run_at = now
    db.commit()
    db.refresh(task)

    return {
        "task_id": task.id, "period": cfg.period,
        "date_range": f"{date_start.strftime('%m-%d')} ~ {date_end.strftime('%m-%d')}",
        "avg_score": data["avg_score"], "total_tasks": data["total_tasks"],
        "total_hosts": data["total_hosts"], "total_issues": data["total_issues"],
        "recovered_count": data["recovered_count"],
        "score_delta": delta.get("score_delta"), "issue_delta": delta.get("issue_delta"),
        "trend": data["trend"],
        "host_ranking": data["host_ranking"][:5],
        "recurring_issues": data["recurring_issues"][:5],
    }


@router.get("/tasks")
async def list_tasks(
    period_type: Optional[str] = Query(None),
    config_name: Optional[str] = Query(None, description="配置名称(模糊搜索)"),
    start_date: Optional[str] = Query(None, description="起始日期 YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="结束日期 YYYY-MM-DD"),
    limit: int = Query(20, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """列出生成的报告实例（支持分页、日期范围、周期类型、配置名称筛选）"""
    query = db.query(PeriodicReportTask).order_by(PeriodicReportTask.id.desc())
    if period_type:
        query = query.filter(PeriodicReportTask.period_type == period_type)
    if start_date:
        try:
            start_dt = datetime.combine(date.fromisoformat(start_date), time.min)
            query = query.filter(PeriodicReportTask.date_start >= start_dt)
        except ValueError:
            pass
    if end_date:
        try:
            end_dt = datetime.combine(date.fromisoformat(end_date), time.max)
            query = query.filter(PeriodicReportTask.date_start <= end_dt)
        except ValueError:
            pass
    if config_name:
        query = query.join(PeriodicReport, PeriodicReportTask.config_id == PeriodicReport.id, isouter=True).filter(
            PeriodicReport.name.ilike(f"%{config_name}%")
        )
    total = query.count()
    tasks = query.offset(offset).limit(limit).all()
    # 批量查询 config_name
    config_ids = {t.config_id for t in tasks if t.config_id}
    config_map = {}
    if config_ids:
        configs = db.query(PeriodicReport).filter(PeriodicReport.id.in_(list(config_ids))).all()
        config_map = {c.id: c.name for c in configs}
    items = [
        {
            "id": t.id, "config_id": t.config_id, "config_name": config_map.get(t.config_id, ""),
            "period_type": t.period_type,
            "date_start": t.date_start.isoformat() if t.date_start else None,
            "date_end": t.date_end.isoformat() if t.date_end else None,
            "avg_score": t.avg_score, "total_tasks": t.total_tasks,
            "total_hosts": t.total_hosts, "total_issues": t.total_issues,
            "recovered_count": t.recovered_count,
            "score_delta": t.score_delta, "prev_avg_score": t.prev_avg_score,
            "created_at": t.created_at.isoformat() if t.created_at else None,
        }
        for t in tasks
    ]
    return {"items": items, "total": total}

@router.post("/test-generate/{schedule_id}")
async def test_generate(
    schedule_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """测试：手动触发某个巡检计划的报告生成（聚合最近7/30天数据）"""
    from app.models.models import ScheduleJob
    sj = db.query(ScheduleJob).filter(ScheduleJob.id == schedule_id).first()
    if not sj or not sj.report_period:
        return {"error": "计划未配置报告类型"}

    period = sj.report_period
    days = {"daily": 1, "weekly": 7, "monthly": 30}.get(period, 1)
    now = datetime.now()
    date_start = now - timedelta(days=days)

    from app.services.periodic_aggregator import PeriodicAggregator
    from app.models.models import PeriodicReportTask
    agg = PeriodicAggregator(db, schedule_id, date_start, now, template_id=sj.template_id)
    data = agg.aggregate()
    prev = PeriodicAggregator(db, schedule_id, date_start - timedelta(days=days), date_start,
                             template_id=sj.template_id).aggregate()
    delta = agg.calc_delta(prev)

    from app.services.report_service import report_service
    ptask, data = report_service.build_periodic_report(db, sj.id, period, config_id=None)
    # 报告真 AI：生成整段概览并落库（须在生成/发送报告前完成，失败降级）
    from app.services.ai.overview import generate_overview_for_periodic
    overview = await generate_overview_for_periodic(db, period, data)
    if overview:
        ptask.ai_overview = overview
        db.commit()
    await report_service.notify_periodic_report(db, sj, ptask, data)

    return {"task_id": ptask.id, "period": period, "avg_score": data["avg_score"], "total_tasks": data["total_tasks"], "total_issues": data["total_issues"]}

@router.delete("/tasks/{task_id}")
async def delete_periodic_task(task_id: int, db: Session = Depends(get_db), user: TokenPayload = Depends(get_current_user)):
    """删除周期性报告任务"""
    task = db.query(PeriodicReportTask).filter(PeriodicReportTask.id == task_id).first()
    if not task: raise HTTPException(status_code=404, detail="不存在")
    db.delete(task); db.commit()
    return {"message": "已删除"}

@router.post("/tasks/batch")
async def batch_delete_periodic_tasks(ids: list[int], db: Session = Depends(get_db), user: TokenPayload = Depends(get_current_user)):
    """批量删除周期性报告任务"""
    c = db.query(PeriodicReportTask).filter(PeriodicReportTask.id.in_(ids)).delete(synchronize_session=False)
    db.commit()
    return {"deleted": c}
