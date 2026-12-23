"""巡检报告查询与导出路由"""

import asyncio
import io
import logging
import re
import zipfile
from datetime import datetime, timedelta
from typing import Dict, List, Set
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import InspectionTask, InspectionResult
from app.routers.auth import TokenPayload, get_current_user, require_role
from app.routers.reports.zabbix import _build_zabbix_alerts
from app.services.product_info import get_product_name
from app.services.report_service import ReportService
from app.services.thresholds import get_health_score_level

logger = logging.getLogger(__name__)
router = APIRouter()

report_service = ReportService()


# ─── 导出文件名工具 ───────────────────────────────────────
def _safe_name(value: str) -> str:
    """清洗文件名非法字符并限长（保留中文）。"""
    s = re.sub(r'[\\/:*?"<>|]', "_", value or "report")
    s = s.strip().strip("_")
    return s[:80] or "report"


def _inspection_filename(task: InspectionTask) -> str:
    """巡检报告文件名：模板名称_报告类型_日期（YYYYMMDD）。"""
    name = _safe_name(task.template_name or "巡检任务")
    tt = task.trigger_type or "manual"
    if tt == "manual":
        type_label = "手动巡检"
    elif tt.startswith("scheduled_"):
        suffix = tt[len("scheduled_"):]
        type_label = {"daily": "日报", "weekly": "周报", "monthly": "月报"}.get(suffix, suffix)
    else:
        type_label = "巡检"
    dt = task.finished_at or task.started_at or task.created_at
    date_str = dt.strftime("%Y%m%d") if dt else "unknown"
    return f"{name}_{type_label}_{date_str}"


def _content_disposition(disposition: str, base: str, ext: str) -> str:
    """RFC 6266 合规的中文文件名（filename*=UTF-8''）。"""
    return f"{disposition}; filename*=UTF-8''{quote(f'{base}.{ext}')}"


def _html_to_pdf(html: str) -> bytes:
    try:
        from weasyprint import HTML
        return HTML(string=html).write_pdf()
    except ImportError:
        raise HTTPException(status_code=500, detail="PDF 生成库未安装")
    except Exception as e:
        logger.exception("PDF 生成失败")
        raise HTTPException(status_code=500, detail=f"PDF 生成失败: {e}")


async def _render_inspection_html(db: Session, user, task_id: int):
    """渲染单次巡检报告 HTML；拉取当前 Zabbix 告警，与导出/邮件报告口径统一（D2）。"""
    task = db.query(InspectionTask).filter(InspectionTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    results = db.query(InspectionResult).filter(InspectionResult.task_id == task_id).all()
    zabbix_alerts = await _build_zabbix_alerts(results, user)
    html = report_service.generate_html(
        task, results, zabbix_alerts, system_title=get_product_name(db))
    return task, html


def _zip_write(zf: zipfile.ZipFile, name: str, data: str | bytes) -> None:
    info = zipfile.ZipInfo(name)
    info.flag_bits |= 0x800  # 声明 UTF-8 文件名，避免中文乱码
    if isinstance(data, str):
        data = data.encode("utf-8")
    zf.writestr(info, data)


def _latest_device_tasks_per_template(db: Session, time_from: datetime) -> List[InspectionTask]:
    """窗口内每个模板最近一次完成的设备巡检任务（按完成时间倒序）。

    设备聚合口径复用 report_scope.device_task_conditions：仅 scope=device、
    completed、非 test，排除业务链与巡检预览。template_id 为空的历史任务
    单独归为一个分组，避免静默丢失。
    """
    from app.services.report_scope import device_task_conditions

    rows = (
        db.query(InspectionTask.id, InspectionTask.template_id)
        .filter(
            *device_task_conditions(),
            InspectionTask.finished_at >= time_from,
        )
        .order_by(InspectionTask.finished_at.desc(), InspectionTask.id.desc())
        .all()
    )
    latest_ids: Dict = {}
    for task_id, template_id in rows:
        latest_ids.setdefault(template_id, task_id)
    ordered_ids = list(latest_ids.values())
    if not ordered_ids:
        return []
    tasks = (
        db.query(InspectionTask)
        .filter(InspectionTask.id.in_(ordered_ids))
        .all()
    )
    by_id = {t.id: t for t in tasks}
    return [by_id[task_id] for task_id in ordered_ids if task_id in by_id]


def _count_distinct_hosts(db: Session, tasks: List[InspectionTask]) -> int:
    """汇总多模板任务的主机数：有结果明细按 host_id 去重，无结果回退 total_hosts。"""
    task_ids = [t.id for t in tasks]
    if not task_ids:
        return 0
    rows = (
        db.query(InspectionResult.task_id, InspectionResult.host_id)
        .filter(
            InspectionResult.task_id.in_(task_ids),
            InspectionResult.host_id.isnot(None),
        )
        .distinct()
        .all()
    )
    hosts_by_task: Dict[int, set] = {}
    for task_id, host_id in rows:
        hosts_by_task.setdefault(task_id, set()).add(host_id)
    distinct_hosts: Set = set()
    for hosts in hosts_by_task.values():
        distinct_hosts.update(hosts)
    fallback_hosts = sum(
        int(t.total_hosts or 0)
        for t in tasks
        if not hosts_by_task.get(t.id)
    )
    return len(distinct_hosts) + fallback_hosts


@router.get("/health-score")
async def get_health_score(
    days: int = Query(7, description="回溯天数"),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """近 N 天健康度总览：各模板最新一次设备巡检汇总 + 时间正序趋势序列。"""
    time_from = datetime.now() - timedelta(days=days)
    from app.services.report_scope import device_task_conditions

    latest_tasks = _latest_device_tasks_per_template(db, time_from)
    if not latest_tasks:
        return {
            "overall_score": None,
            "level": "暂无数据",
            "healthy_count": 0,
            "warning_count": 0,
            "error_count": 0,
            "critical_count": 0,
            "total_checks": 0,
            "total_hosts": 0,
            "latest_task_id": None,
            "latest_time": None,
            "template_count": 0,
            "trend": [],
        }

    scores = [
        float(t.overall_score)
        for t in latest_tasks
        if t.overall_score is not None
    ]
    overall_score = round(sum(scores) / len(scores), 1) if scores else None
    # 级别统一由 thresholds.get_health_score_level 计算，禁止再硬编码 90/70/60
    level = "暂无数据" if overall_score is None else get_health_score_level(overall_score)

    def _sum(field: str) -> int:
        return sum(int(getattr(t, field) or 0) for t in latest_tasks)

    trend_tasks = (
        db.query(InspectionTask)
        .filter(
            *device_task_conditions(),
            InspectionTask.finished_at >= time_from,
        )
        .order_by(InspectionTask.finished_at.desc(), InspectionTask.id.desc())
        .limit(50)
        .all()
    )
    trend = [
        {
            "id": t.id,
            "date": t.finished_at.strftime("%m-%d %H:%M") if t.finished_at else "",
            "score": t.overall_score,
            "template_name": t.template_name,
        }
        for t in trend_tasks
        if t.overall_score is not None
    ]
    # tasks 按 finished_at DESC（新→旧）排列，而趋势图 x 轴需从左到右递增（旧→新），
    # 故此处将 trend 反转为升序，保证时间轴方向正确（最左=最早，最右=最新）。
    trend = list(reversed(trend))

    latest = latest_tasks[0]
    latest_time = max(
        (t.finished_at for t in latest_tasks if t.finished_at),
        default=None,
    )
    return {
        "overall_score": overall_score,
        "level": level,
        "healthy_count": _sum("healthy_count"),
        "warning_count": _sum("warning_count"),
        "error_count": _sum("error_count"),
        "critical_count": _sum("critical_count"),
        "total_checks": _sum("total_checks"),
        "total_hosts": _count_distinct_hosts(db, latest_tasks),
        "latest_task_id": latest.id,
        "latest_time": latest_time,
        "template_count": len(latest_tasks),
        "trend": trend,
    }


@router.get("/export/{task_id}")
async def export_report(
    task_id: int,
    fmt: str = Query("html", pattern="^(html|json|pdf)$"),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """导出巡检报告（html / json / pdf），文件名：巡检任务名称_报告类型_日期"""
    task = db.query(InspectionTask).filter(InspectionTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    base = _inspection_filename(task)

    results = db.query(InspectionResult).filter(InspectionResult.task_id == task_id).all()
    zabbix_alerts = await _build_zabbix_alerts(results, user)

    from app.services.audit_service import audit
    audit(db, "report_export", user.sub, str(task_id), f"fmt={fmt}", commit=True)
    if fmt == "json":
        data = report_service.generate_json(task, results, zabbix_alerts)
        return Response(content=data, media_type="application/json",
                        headers={"Content-Disposition": _content_disposition("attachment", base, "json")})

    html = report_service.generate_html(
        task, results, zabbix_alerts, system_title=get_product_name(db))

    if fmt == "pdf":
        pdf_bytes = await asyncio.to_thread(_html_to_pdf, html)
        return Response(content=pdf_bytes, media_type="application/pdf",
                        headers={"Content-Disposition": _content_disposition("inline", base, "pdf")})

    return Response(content=html, media_type="text/html",
                    headers={"Content-Disposition": _content_disposition("inline", base, "html")})


class BatchExportItem(BaseModel):
    """批量导出条目：kind 仅支持 task（巡检报告，周期报告已由综合报告体系替代）。"""
    kind: str = "task"            # 仅支持巡检报告（周期报告已由综合报告体系替代）
    id: int


class BatchExportRequest(BaseModel):
    """批量导出请求体：待导出条目列表。"""
    items: List[BatchExportItem]


@router.post("/export-batch")
async def export_batch_reports(
    req: BatchExportRequest,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """批量导出选中报告为 zip（每份含 HTML + PDF）"""
    if not req.items:
        raise HTTPException(status_code=400, detail="未选择任何报告")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for it in req.items:
            task, html = await _render_inspection_html(db, user, it.id)
            base = _inspection_filename(task)
            _zip_write(zf, f"{base}.html", html)
            _zip_write(zf, f"{base}.pdf", await asyncio.to_thread(_html_to_pdf, html))
    buf.seek(0)
    from app.services.audit_service import audit
    audit(db, "report_export_batch", user.sub, "batch",
          f"count={len(req.items)} ids={','.join(str(i.id) for i in req.items[:20])}", commit=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": _content_disposition("attachment", f"patrol_reports_{ts}", "zip")},
    )


@router.get("/recent-issues")
async def get_recent_issues(
    limit: int = Query(20, le=100),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """获取近期巡检发现的问题详情（仅含巡检阈值告警，与"巡检报告-告警列表"口径一致；Zabbix 实时告警见 Reports 的「Zabbix 当前问题」面板）"""
    from app.services.issue_service import build_recent_issues
    return await build_recent_issues(db, user, limit)


@router.delete("/task/{task_id}")
async def delete_task(
    task_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """删除单条巡检报告（viewer 只读，禁止删除）"""
    task = db.query(InspectionTask).filter(InspectionTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    task_name = task.template_name
    db.query(InspectionResult).filter(InspectionResult.task_id == task_id).delete()
    db.delete(task)
    db.commit()
    from app.services.audit_service import audit
    audit(db, "report_delete", user.sub, str(task_id), f"name={task_name}", commit=True)
    return {"message": "已删除"}


@router.post("/tasks/batch-delete")
async def batch_delete_tasks(
    ids: list[int],
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """批量删除巡检报告（viewer 只读，禁止删除）"""
    if not ids:
        raise HTTPException(status_code=400, detail="请选择要删除的报告")
    db.query(InspectionResult).filter(InspectionResult.task_id.in_(ids)).delete(synchronize_session=False)
    db.query(InspectionTask).filter(InspectionTask.id.in_(ids)).delete(synchronize_session=False)
    db.commit()
    from app.services.audit_service import audit
    audit(db, "report_batch_delete", user.sub, "batch",
          f"count={len(ids)} ids={','.join(str(i) for i in ids[:20])}", commit=True)
    return {"message": f"已删除 {len(ids)} 条报告"}
