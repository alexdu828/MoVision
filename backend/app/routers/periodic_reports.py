"""全局综合报告（v1.9.0 起仅周报/月报，plan_id=0；全局日报已下线）路由。

v1.5.0 双轨：本路由默认只看全局轨（scope=global）；计划报告通过 scope=plan 或
plan_id 参数查同一张表。历史 daily 行（plan_id=0）仅作存量保留：默认列表隐藏，
显式 period_type=daily 过滤或详情/附件接口仍可访问（旧报告钻取用）。
"""
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session
from typing import List, Optional
from urllib.parse import quote

from app.database import get_db
from app.models.models import DigestReport, ReportPlan
from app.services import digest_service
from app.routers.auth import get_current_user, require_role, TokenPayload

router = APIRouter()


def _digest_is_chain(d: DigestReport, plan: ReportPlan | None = None) -> bool:
    """计划报告是否为业务链快照：优先看计划类型，计划已删除时看节点快照结构。"""
    if plan is not None and d.plan_id:
        return (plan.target_type or "templates") == "chain"
    rows = d.trend_json if isinstance(d.trend_json, list) else []
    first = rows[0] if rows else None
    return isinstance(first, dict) and "node_id" in first and "template_name" not in first


def _digest_item(d: DigestReport, plan: ReportPlan | None = None) -> dict:
    is_chain = _digest_is_chain(d, plan) if d.plan_id else False
    if is_chain:
        target_type = "chain"
        object_count = len(d.trend_json) if isinstance(d.trend_json, list) else 0
    else:
        target_type = "templates" if d.plan_id else ""
        object_count = d.total_reports or 0
    return {
        "id": d.id,
        "period_type": d.period_type,
        "plan_id": d.plan_id or 0,
        "plan_name": d.plan_name or "",
        "target_type": target_type,
        "object_count": object_count,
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
    """综合报告列表（双轨共表查询：scope=global/plan/all × period_type 过滤）。

    v1.9.0：未显式按 period_type 过滤时，默认隐藏历史全局日报行（plan_id=0 且
    period_type=daily）；显式 period_type=daily 仍可查询存量，供历史钻取。
    """
    q = db.query(DigestReport)
    if scope == "global":
        q = q.filter(DigestReport.plan_id == 0)
    elif scope == "plan":
        q = q.filter(DigestReport.plan_id > 0)
        if plan_id is not None:
            q = q.filter(DigestReport.plan_id == plan_id)
    # v1.9.0 全局日报下线：默认列表（未显式按 period_type 过滤时）隐藏历史全局日报行；
    # scope=plan 不受影响（计划日报照常展示）；显式 period_type=daily 仍可查存量。
    if not period_type:
        if scope == "global":
            q = q.filter(DigestReport.period_type != "daily")
        elif scope == "all":
            q = q.filter(~((DigestReport.plan_id == 0) & (DigestReport.period_type == "daily")))
    if period_type:
        q = q.filter(DigestReport.period_type == period_type)
    # 报告窗口为半开 [date_start, date_end)：日报按 report day（date_start）匹配；
    # 周/月报按包含末日（date_end - 1 天）匹配，使结束日筛选能命中当周/当月报告。
    is_daily = DigestReport.period_type == "daily"
    is_periodic = or_(DigestReport.period_type.is_(None), DigestReport.period_type != "daily")
    if start_date:
        q = q.filter(or_(
            and_(is_daily, func.date(DigestReport.date_start) >= start_date),
            and_(is_periodic, func.date(DigestReport.date_end) > start_date),
        ))
    if end_date:
        try:
            end_exclusive = (date.fromisoformat(end_date) + timedelta(days=1)).isoformat()
        except ValueError:
            end_exclusive = end_date
        q = q.filter(or_(
            and_(is_daily, func.date(DigestReport.date_start) <= end_date),
            and_(is_periodic, func.date(DigestReport.date_end) <= end_exclusive),
        ))
    total = q.count()
    items = (
        q.order_by(DigestReport.id.desc())
        .offset(max(0, offset))
        .limit(min(max(1, limit), 200))
        .all()
    )
    plan_ids = {d.plan_id for d in items if d.plan_id}
    plans = {
        p.id: p for p in db.query(ReportPlan).filter(ReportPlan.id.in_(plan_ids)).all()
    } if plan_ids else {}
    return {"total": total, "items": [_digest_item(d, plans.get(d.plan_id)) for d in items]}


@router.get("/plan-groups")
def list_plan_report_groups(
    plan_id: Optional[int] = Query(None, description="限定具体计划"),
    per_plan: int = Query(5, ge=1, le=20, description="每个计划返回的最近报告数"),
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    """计划报告按计划分组：每组返回计划名、最近报告与最近 N 份报告。

    分组键为 plan_id；计划已删除时仍保留分组，使用报告中的 plan_name 快照
    并标记 is_deleted。计划存在时优先显示当前计划名。
    """
    count_q = db.query(DigestReport.plan_id, func.count(DigestReport.id)).filter(
        DigestReport.plan_id > 0
    )
    if plan_id is not None:
        count_q = count_q.filter(DigestReport.plan_id == plan_id)
    counts = {
        pid: cnt for pid, cnt in count_q.group_by(DigestReport.plan_id).all()
    }

    ranked = (
        db.query(
            DigestReport.id.label("id"),
            DigestReport.plan_id.label("plan_id"),
            func.row_number().over(
                partition_by=DigestReport.plan_id,
                order_by=DigestReport.id.desc(),
            ).label("rn"),
        )
        .filter(DigestReport.plan_id > 0)
    )
    if plan_id is not None:
        ranked = ranked.filter(DigestReport.plan_id == plan_id)
    sub = ranked.subquery()
    recent_ids = [
        rid for (rid,) in db.query(sub.c.id).filter(sub.c.rn <= per_plan).all()
    ]
    rows = (
        db.query(DigestReport)
        .filter(DigestReport.id.in_(recent_ids))
        .order_by(DigestReport.id.desc())
        .all()
        if recent_ids else []
    )

    groups: dict[int, list[DigestReport]] = {}
    for d in rows:
        groups.setdefault(d.plan_id, []).append(d)
    plans = {
        p.id: p
        for p in db.query(ReportPlan).filter(ReportPlan.id.in_(list(groups.keys()))).all()
    } if groups else {}

    items = []
    for pid, ds in sorted(groups.items(), key=lambda kv: kv[1][0].id, reverse=True):
        plan = plans.get(pid)
        latest = ds[0]
        latest_item = _digest_item(latest, plan)
        items.append({
            "plan_id": pid,
            "plan_name": plan.name if plan else (latest.plan_name or ""),
            "is_deleted": plan is None,
            "target_type": plan.target_type if plan else latest_item["target_type"],
            "total": counts.get(pid, len(ds)),
            "latest": latest_item,
            "recent": [_digest_item(x, plan) for x in ds],
        })
    return {"total": len(items), "per_plan": per_plan, "items": items}


def _today():
    """概览"今天"取值（模块级可注入，测试冻结时钟用，避免午夜跨天翻转）。"""
    from datetime import date
    return date.today()


@router.get("/recipients")
def digest_recipients(
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    """N15：返回全局综合报告实际收件人并集及来源构成（计划/全局补充）。"""
    return digest_service.collect_recipient_sources(db)


@router.get("/overview")
def digests_overview(
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    """今日报告发送状态总览（巡检概览页专用，v1.8.0；v1.9.0 起仅计划轨）。

    计划报告「今日应发」按启用任务的已选周期判定（v1.11.0 多周期：任一已选周期
    今日命中即应发——daily 每天；weekly/monthly 命中各自发送日列表）；
    实发按 DigestReport(biz_date=今天, plan_id>0) 去重计数。
    全局综合报告仅周/月报（由调度按周期触发，不在此逐日总览内）。
    """
    from app.models.models import ReportPlan, ScheduleJob
    from app.services.plan_service import normalize_periods
    today = _today()

    def _period_sends_today(pt: dict) -> bool:
        # normalize_periods 保证 weekly/monthly 的 days 非空（回落默认）
        if pt["type"] == "weekly":
            return today.weekday() in pt["days"]
        if pt["type"] == "monthly":
            return today.day in pt["days"]
        return True

    def _times_today(p: ReportPlan) -> list:
        """今日应发周期的发送时刻列表（空 = 今日不应发）。"""
        return [pt["send_time"] for pt in normalize_periods(p) if _period_sends_today(pt)]

    plans = db.query(ReportPlan).filter(ReportPlan.enabled == True).all()
    expected = [(p, times) for p in plans if (times := _times_today(p))]
    report_rows = (
        db.query(DigestReport.plan_id, DigestReport.status)
        .filter(DigestReport.plan_id > 0, DigestReport.biz_date == today)
        .all()
    )
    delivered_ids = {pid for pid, status in report_rows if status != "send_failed"}
    failed_ids = {pid for pid, _ in report_rows if pid not in delivered_ids}
    return {
        "date": today.isoformat(),
        "plans_enabled": len(plans),
        "jobs_enabled": db.query(ScheduleJob).filter(ScheduleJob.enabled == True).count(),
        "expected_today": [
            {"plan_id": p.id, "name": p.name, "time": "、".join(times),
             "sent": p.id in delivered_ids, "failed": p.id in failed_ids}
            for p, times in expected
        ],
        "sent_today": len([p for p, _ in expected if p.id in delivered_ids]),
        "failed_today": len([p for p, _ in expected if p.id in failed_ids]),
    }


@router.get("/batch-export")
def batch_export_digests(
    ids: str = Query(..., description="逗号分隔的报告 ID"),
    format: str = Query("both", description="json / html / both"),
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    """批量导出报告 zip：每个报告包含 JSON 快照与 HTML（按 format 选择）。"""
    import io
    import zipfile
    from datetime import datetime
    from app.services.report_export_service import (
        dump_json, report_export_basename, report_json_for,
    )

    if format not in ("json", "html", "both"):
        raise HTTPException(status_code=400, detail="format 仅支持 json/html/both")
    try:
        id_list = [int(x) for x in ids.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(status_code=400, detail="报告 ID 格式无效")
    id_list = list(dict.fromkeys(id_list))
    if not id_list:
        raise HTTPException(status_code=400, detail="请选择要导出的报告")
    if len(id_list) > 200:
        raise HTTPException(status_code=400, detail="单次最多导出 200 份报告")
    rows = db.query(DigestReport).filter(DigestReport.id.in_(id_list)).all()
    by_id = {d.id: d for d in rows}
    missing = [i for i in id_list if i not in by_id]
    if missing:
        raise HTTPException(status_code=404, detail=f"报告不存在: {missing}")
    plans = {
        p.id: p for p in db.query(ReportPlan).filter(
            ReportPlan.id.in_({d.plan_id for d in rows if d.plan_id})).all()
    } if any(d.plan_id for d in rows) else {}

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for did in id_list:
            d = by_id[did]
            plan = plans.get(d.plan_id)
            base = report_export_basename(d, plan)
            if format in ("json", "both"):
                zf.writestr(f"{base}.json", dump_json(report_json_for(d, plan)))
            if format in ("html", "both") and d.report_html:
                zf.writestr(f"{base}.html", d.report_html)
    from app.services.audit_service import audit
    audit(db, "digest_export_zip", _user.sub, ",".join(map(str, id_list)),
          f"count={len(id_list)} format={format}", commit=True)
    filename = f"综合巡检报告_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=utf-8''{quote(filename)}"},
    )


@router.get("/{digest_id}")
def get_digest(
    digest_id: int,
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    """综合报告详情（AI 结论 / 完整 HTML / 逐日序列 / 分类数据 / 历史子项）。"""
    d = db.query(DigestReport).filter(DigestReport.id == digest_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="综合报告不存在")
    plan = db.query(ReportPlan).filter(ReportPlan.id == d.plan_id).first() if d.plan_id else None
    item = _digest_item(d, plan)
    item["ai_overview"] = d.ai_overview or ""
    item["report_html"] = d.report_html or ""
    item["trend_json"] = d.trend_json or []
    item["notify_snapshot"] = d.notify_snapshot or []
    item["send_attempts"] = d.send_attempts or []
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
    """导出报告完整 HTML 文件（文件名含报告类型与日期）。"""
    d = db.query(DigestReport).filter(DigestReport.id == digest_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="综合报告不存在")
    if not d.report_html:
        raise HTTPException(status_code=404, detail="报告内容为空")
    from app.services.audit_service import audit
    audit(db, "digest_export_html", _user.sub, str(digest_id), f"plan_id={d.plan_id}", commit=True)
    label = digest_service.PERIOD_LABEL.get(d.period_type, d.period_type)
    end_day = digest_service.report_end_date(d)
    filename = f"综合巡检{label}_{end_day.strftime('%Y%m%d') if end_day else d.id}.html"
    return Response(
        content=d.report_html,
        media_type="text/html; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=utf-8''{quote(filename)}"},
    )


@router.get("/{digest_id}/export-json")
def export_digest_json(
    digest_id: int,
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    """导出报告 JSON（优先读取生成时快照，历史报告兼容已落库字段）。"""
    from app.services.report_export_service import (
        dump_json, report_export_basename, report_json_for,
    )
    d = db.query(DigestReport).filter(DigestReport.id == digest_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="综合报告不存在")
    plan = db.query(ReportPlan).filter(ReportPlan.id == d.plan_id).first() if d.plan_id else None
    content = dump_json(report_json_for(d, plan))
    from app.services.audit_service import audit
    audit(db, "digest_export_json", _user.sub, str(digest_id),
          f"plan_id={d.plan_id}", commit=True)
    filename = f"{report_export_basename(d, plan)}.json"
    return Response(
        content=content,
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=utf-8''{quote(filename)}"},
    )


@router.get("/{digest_id}/export-pdf")
def export_digest_pdf(
    digest_id: int,
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    """导出报告 PDF（A4，含页眉/页脚页码）。"""
    d = db.query(DigestReport).filter(DigestReport.id == digest_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="综合报告不存在")
    if not d.report_html:
        raise HTTPException(status_code=404, detail="报告内容为空")
    try:
        from weasyprint import HTML
        pdf = HTML(string=d.report_html).write_pdf()
    except Exception as exc:
        # WeasyPrint 依赖系统 Pango/Cairo；缺失或渲染失败时回退纯 Python
        # A4 PDF（仍带页眉、页脚页码），保证导出可用。
        import logging
        logging.getLogger(__name__).warning(
            "WeasyPrint 不可用，改用纯 Python PDF 兜底: digest=%s err=%s", digest_id, exc)
        from app.services.pdf_fallback import build_simple_pdf
        pdf = build_simple_pdf(d.report_html, header="Zabbix Patrol Report")
    from app.services.audit_service import audit
    audit(db, "digest_export_pdf", _user.sub, str(digest_id), f"plan_id={d.plan_id}", commit=True)
    label = digest_service.PERIOD_LABEL.get(d.period_type, d.period_type)
    end_day = digest_service.report_end_date(d)
    filename = f"综合巡检{label}_{end_day.strftime('%Y%m%d') if end_day else d.id}.pdf"
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename*=utf-8''{quote(filename)}"},
    )


@router.get("/{digest_id}/export-detail")
def export_digest_detail(
    digest_id: int,
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    """导出任务报告合并明细 Excel（摘要、设备×指标矩阵、异常矩阵、覆盖与未知）。"""
    from app.services.report_detail_export_service import (
        DetailExportUnavailable, XLSX_MEDIA_TYPE, build_digest_detail_workbook,
        digest_detail_filename,
    )
    d = db.query(DigestReport).filter(DigestReport.id == digest_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="综合报告不存在")
    if not d.plan_id:
        raise HTTPException(status_code=404, detail="仅任务报告支持导出明细 Excel")
    try:
        content = build_digest_detail_workbook(db, d)
    except DetailExportUnavailable as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception:
        import logging
        logging.getLogger(__name__).exception(
            "任务报告明细 Excel 导出失败: digest=%s", digest_id)
        raise HTTPException(status_code=500, detail="明细 Excel 生成失败，请查看服务端日志")
    filename = digest_detail_filename(d)
    return Response(
        content=content,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f"attachment; filename*=utf-8''{quote(filename)}"},
    )


@router.post("/{digest_id}/resend")
async def resend_digest(
    digest_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """手动重试发送投递失败的计划报告（仅 send_failed，复用自动补发逻辑）。"""
    d = (
        db.query(DigestReport)
        .filter(DigestReport.id == digest_id)
        .with_for_update()
        .first()
    )
    if not d:
        raise HTTPException(status_code=404, detail="报告不存在")
    if not d.plan_id:
        raise HTTPException(status_code=400, detail="仅计划报告支持重试发送")
    if d.status != "send_failed":
        raise HTTPException(status_code=400, detail="仅发送失败的报告可重试发送")
    plan = db.query(ReportPlan).filter(ReportPlan.id == d.plan_id).first()
    if not plan:
        raise HTTPException(status_code=400, detail="关联计划已删除，无法重试发送")

    from app.services.plan_report_service import resend_failed_plan_report
    sent, failed = await resend_failed_plan_report(db, plan, d)
    if not sent:
        reasons = failed or ["未配置通知渠道"]
        return {
            "success": False,
            "status": d.status,
            "sent": [],
            "failed": reasons,
            "message": "重试发送失败：" + "；".join(reasons),
        }

    from app.services.audit_service import audit
    audit(db, "digest_resend", user.sub, str(digest_id),
          f"plan={plan.id} period={d.period_type} sent={len(sent)}", commit=True)
    return {
        "success": True,
        "status": d.status,
        "sent": sent,
        "failed": failed,
        "message": "重试发送成功" if not failed else "部分渠道重试发送成功",
    }


@router.get("/{digest_id}/attachment/{child_id}")
def download_child(
    digest_id: int,
    child_id: int,
    inline: int = Query(0, description="1=inline 预览，0=attachment 下载"),
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    """存量周/月报的历史「每日全局日报」附件（v1.9.0 起不再落库新子项）。"""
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
    """手动生成全局报告请求体（v1.9.0 起仅 weekly/monthly）。"""

    period_type: str = "weekly"


@router.post("/generate")
async def generate_digest(
    req: GenerateRequest,
    db: Session = Depends(get_db),
    _user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """手动生成全局综合报告（weekly=上一完整自然周，monthly=上一完整自然月）。

    v1.9.0：全局日报已下线（日报职责由计划轨承担），手动仅支持周/月报。
    手动触发会覆盖同周期已有实例。生成包含 AI 分析，可能耗时数十秒（viewer 禁止：触发 AI 计费）。
    """
    if req.period_type not in ("weekly", "monthly"):
        raise HTTPException(status_code=400, detail="全局日报已下线；period_type 仅支持 weekly/monthly")
    try:
        digest = await digest_service.run_digest_pipeline(db, req.period_type, manual=True)
    except Exception:
        # 不回显内部异常原文（避免泄漏 SQL/上游细节），细节进服务端日志
        import logging
        logging.getLogger(__name__).exception("综合报告手动生成失败")
        raise HTTPException(status_code=500, detail="综合报告生成失败，请查看服务端日志")
    if not digest:
        label = digest_service.PERIOD_LABEL.get(req.period_type, req.period_type)
        raise HTTPException(status_code=400, detail=f"周期内无可汇总的巡检数据，未生成综合{label}")
    from app.services.audit_service import audit
    audit(db, "digest_generate", _user.sub, str(digest.id), f"period={req.period_type} manual=true", commit=True)
    return _digest_item(digest)


@router.delete("/{digest_id}")
def delete_digest(
    digest_id: int,
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """删除单份综合报告（全局/计划报告同表，删除后不可恢复）。"""
    d = db.query(DigestReport).filter(DigestReport.id == digest_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="综合报告不存在")
    detail = f"period={d.period_type} biz={d.biz_date}"
    db.delete(d)
    db.commit()
    from app.services.audit_service import audit
    audit(db, "digest_delete", _user.sub, str(digest_id), detail, commit=True)
    return {"success": True}


class BatchDeleteRequest(BaseModel):
    """批量删除综合报告请求体。"""

    ids: List[int]


@router.post("/batch-delete")
def batch_delete_digests(
    req: BatchDeleteRequest,
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """按 ID 批量删除综合报告（viewer 只读，禁止删除），返回实际删除条数。"""
    if not req.ids:
        return {"deleted": 0}
    deleted = (
        db.query(DigestReport)
        .filter(DigestReport.id.in_(req.ids))
        .delete(synchronize_session=False)
    )
    db.commit()
    from app.services.audit_service import audit
    audit(db, "digest_batch_delete", _user.sub,
          ",".join(str(i) for i in req.ids)[:100],
          f"requested={len(req.ids)} deleted={deleted}", commit=True)
    return {"deleted": deleted}
