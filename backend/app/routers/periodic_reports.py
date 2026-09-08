"""全局综合报告（日报/周报/月报，plan_id=0）路由。

v1.5.0 双轨：本路由默认只看全局轨（scope=global）；计划报告通过 scope=plan 或
plan_id 参数查同一张表。daily 子日报已废除，附件接口仅对周/月报的历史日报保留。
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session
from typing import List, Optional
from urllib.parse import quote

from app.database import get_db
from app.models.models import DigestReport
from app.services import digest_service
from app.routers.auth import get_current_user, TokenPayload

router = APIRouter()


def _digest_item(d: DigestReport) -> dict:
    return {
        "id": d.id,
        "period_type": d.period_type,
        "plan_id": d.plan_id or 0,
        "date_start": d.date_start.isoformat() if d.date_start else None,
        "date_end": d.date_end.isoformat() if d.date_end else None,
        "total_reports": d.total_reports or 0,
        "total_hosts": d.total_hosts or 0,
        "total_issues": d.total_issues or 0,
        "overall_avg_score": d.overall_avg_score,
        "status": d.status or "success",
        "created_at": d.created_at.isoformat() if d.created_at else None,
    }


@router.get("")
def list_digests(
    period_type: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    scope: str = Query("global", description="global=全局综合报告 / plan=计划报告 / all=全部"),
    plan_id: Optional[int] = Query(None, description="scope=plan 时限定具体计划"),
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    q = db.query(DigestReport)
    if scope == "global":
        q = q.filter(DigestReport.plan_id == 0)
    elif scope == "plan":
        q = q.filter(DigestReport.plan_id > 0)
        if plan_id is not None:
            q = q.filter(DigestReport.plan_id == plan_id)
    # scope=all 不加过滤
    if period_type:
        q = q.filter(DigestReport.period_type == period_type)
    if start_date:
        q = q.filter(func.date(DigestReport.date_end) >= start_date)
    if end_date:
        q = q.filter(func.date(DigestReport.date_end) <= end_date)
    total = q.count()
    items = (
        q.order_by(DigestReport.id.desc())
        .offset(max(0, offset))
        .limit(min(max(1, limit), 200))
        .all()
    )
    return {"total": total, "items": [_digest_item(d) for d in items]}


@router.get("/overview")
def digests_overview(
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    """今日报告发送状态总览（巡检概览页专用，v1.8.0）。

    计划报告「今日应发」按启用计划的发送日规则判定（daily 每天；weekly/monthly
    命中今日发送日列表）；实发按 DigestReport(biz_date=今天, plan_id>0) 去重计数。
    """
    from datetime import date, datetime
    from app.models.models import ReportPlan, ScheduleJob, SystemSetting
    today = date.today()

    def _sends_today(p: ReportPlan) -> bool:
        if p.period_type == "weekly":
            return today.weekday() in [d % 7 for d in (p.day_of_week or [0])]
        if p.period_type == "monthly":
            return today.day in list(p.day_of_month or [1])
        return True

    plans = db.query(ReportPlan).filter(ReportPlan.enabled == True).all()
    expected = [p for p in plans if _sends_today(p)]
    sent_rows = (
        db.query(DigestReport.plan_id)
        .filter(DigestReport.plan_id > 0, DigestReport.biz_date == today)
        .distinct().all()
    )
    sent_ids = {r[0] for r in sent_rows}
    global_daily = (
        db.query(DigestReport)
        .filter(DigestReport.period_type == "daily", DigestReport.plan_id == 0,
                DigestReport.biz_date == today)
        .first()
    )
    daily_time_row = db.query(SystemSetting).filter(SystemSetting.key == "digest_daily_time").first()
    daily_time = (daily_time_row.value if daily_time_row and daily_time_row.value else "23:55")
    return {
        "date": today.isoformat(),
        "plans_enabled": len(plans),
        "jobs_enabled": db.query(ScheduleJob).filter(ScheduleJob.enabled == True).count(),
        "expected_today": [
            {"plan_id": p.id, "name": p.name, "time": p.send_time, "sent": p.id in sent_ids}
            for p in expected
        ],
        "sent_today": len([p for p in expected if p.id in sent_ids]),
        "global_daily": {
            "generated": bool(global_daily),
            "digest_id": global_daily.id if global_daily else None,
            "time": daily_time,
        },
    }


@router.get("/{digest_id}")
def get_digest(
    digest_id: int,
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    d = db.query(DigestReport).filter(DigestReport.id == digest_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="综合报告不存在")
    item = _digest_item(d)
    item["ai_overview"] = d.ai_overview or ""
    item["report_html"] = d.report_html or ""
    item["trend_json"] = d.trend_json or []
    item["notify_snapshot"] = d.notify_snapshot or []
    item["children"] = digest_service.get_children_info(db, d)
    # Phase 2: 分类聚合数据
    item["category_json"] = d.category_json
    return item


@router.get("/{digest_id}/export")
def export_digest(
    digest_id: int,
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    d = db.query(DigestReport).filter(DigestReport.id == digest_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="综合报告不存在")
    if not d.report_html:
        raise HTTPException(status_code=404, detail="报告内容为空")
    label = digest_service.PERIOD_LABEL.get(d.period_type, d.period_type)
    filename = f"综合巡检{label}_{d.date_end.strftime('%Y%m%d') if d.date_end else d.id}.html"
    return Response(
        content=d.report_html,
        media_type="text/html; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=utf-8''{quote(filename)}"},
    )


@router.get("/{digest_id}/attachment/{child_id}")
def download_child(
    digest_id: int,
    child_id: int,
    inline: int = Query(0, description="1=inline 预览，0=attachment 下载"),
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    d = db.query(DigestReport).filter(DigestReport.id == digest_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="综合报告不存在")
    child = digest_service.get_child_html(db, d, child_id)
    if not child:
        raise HTTPException(status_code=404, detail="子报告不存在或无内容")
    filename, html_content = child
    disposition = "inline" if inline else "attachment"
    return Response(
        content=html_content,
        media_type="text/html; charset=utf-8",
        headers={"Content-Disposition": f"{disposition}; filename*=utf-8''{quote(filename)}"},
    )


class GenerateRequest(BaseModel):
    period_type: str = "daily"


@router.post("/generate")
async def generate_digest(
    req: GenerateRequest,
    db: Session = Depends(get_db),
    _user: TokenPayload = Depends(get_current_user),
):
    """手动生成综合报告（daily=近24小时，weekly=上一完整自然周，monthly=上一完整自然月）。

    手动触发会覆盖同周期已有实例。生成包含 AI 分析，可能耗时数十秒。
    """
    if req.period_type not in ("daily", "weekly", "monthly"):
        raise HTTPException(status_code=400, detail="period_type 仅支持 daily/weekly/monthly")
    try:
        digest = await digest_service.run_digest_pipeline(db, req.period_type, manual=True)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"生成失败: {e}")
    if not digest:
        label = digest_service.PERIOD_LABEL.get(req.period_type, req.period_type)
        raise HTTPException(status_code=400, detail=f"周期内无可汇总的巡检数据，未生成综合{label}")
    return _digest_item(digest)


@router.delete("/{digest_id}")
def delete_digest(
    digest_id: int,
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    d = db.query(DigestReport).filter(DigestReport.id == digest_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="综合报告不存在")
    db.delete(d)
    db.commit()
    return {"success": True}


class BatchDeleteRequest(BaseModel):
    ids: List[int]


@router.post("/batch-delete")
def batch_delete_digests(
    req: BatchDeleteRequest,
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    if not req.ids:
        return {"deleted": 0}
    deleted = (
        db.query(DigestReport)
        .filter(DigestReport.id.in_(req.ids))
        .delete(synchronize_session=False)
    )
    db.commit()
    return {"deleted": deleted}
