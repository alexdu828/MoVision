"""巡检执行路由 - 手动触发与结果查询"""

from datetime import datetime, date, time
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import InspectionTemplate, InspectionTask, InspectionResult, SystemSetting
from app.schemas.schemas import (
    InspectionTaskOut, InspectionResultOut, InspectionDetailOut,
)
from app.routers.auth import (
    get_current_user, require_role, TokenPayload, get_zabbix_client,
)
from app.services.inspector import InspectionEngine

router = APIRouter()


@router.post("/run/{template_id}", response_model=InspectionTaskOut)
async def run_inspection(
    template_id: int,
    schedule_job_id: Optional[int] = Query(None),
    test: bool = Query(False, description="模板测试：trigger_type=test，不进入周期报告聚合"),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """手动触发一次巡检，可选关联巡检计划（viewer 只读，禁止触发）"""
    template = db.query(InspectionTemplate).filter(
        InspectionTemplate.id == template_id,
        InspectionTemplate.enabled == True,
    ).first()
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在或已禁用")

    # 方向B：Zabbix 凭据统一走系统设置（zabbix_api_token / zabbix_username+password），
    # 由 get_zabbix_client 动态解析并做健康校验，不再依赖登录用户的会话态 token。
    zx_client = await get_zabbix_client(user)
    engine = InspectionEngine(zx_client._auth_token, api_url=zx_client.url,
                              timeout=zx_client.timeout, verify=zx_client.verify)
    task = await engine.run(template, db, trigger_type="test" if test else "manual")
    if not test:
        # 编排（周期报告生成发送 / 非周期一行摘要通知）下沉到 service 层，
        # router 仅做校验、鉴权与执行触发。
        from app.services.inspection_service import run_inspection_with_notify
        await run_inspection_with_notify(db, user, template, task, schedule_job_id)
    return task


@router.get("/tasks")
async def list_tasks(
    template_id: Optional[int] = Query(None),
    schedule_job_id: Optional[int] = Query(None),
    status: Optional[str] = Query(None),
    trigger_type: Optional[str] = Query(None, description="触发方式: manual / scheduled"),
    template_name: Optional[str] = Query(None, description="模板名称(模糊搜索)"),
    start_date: Optional[str] = Query(None, description="起始日期 YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="结束日期 YYYY-MM-DD"),
    scope: Optional[str] = Query(None, description="巡检范围: device / business"),
    include_test: bool = Query(False, description="是否包含模板测试记录（默认排除）"),
    limit: int = Query(20, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """查询巡检任务列表（支持分页、日期范围、触发方式、模板名称筛选）"""
    query = db.query(InspectionTask).order_by(InspectionTask.id.desc())
    if not include_test:
        query = query.filter(or_(InspectionTask.trigger_type.is_(None),
                                 InspectionTask.trigger_type != "test"))
    if scope:
        query = query.filter(InspectionTask.scope == scope)
    if template_id:
        query = query.filter(InspectionTask.template_id == template_id)
    if schedule_job_id:
        query = query.filter(InspectionTask.schedule_job_id == schedule_job_id)
    if status:
        query = query.filter(InspectionTask.status == status)
    if trigger_type:
        query = query.filter(InspectionTask.trigger_type == trigger_type)
    if template_name:
        query = query.filter(InspectionTask.template_name.ilike(f"%{template_name}%"))
    if start_date:
        try:
            start_dt = datetime.combine(date.fromisoformat(start_date), time.min)
            query = query.filter(InspectionTask.started_at >= start_dt)
        except ValueError:
            pass
    if end_date:
        try:
            end_dt = datetime.combine(date.fromisoformat(end_date), time.max)
            query = query.filter(InspectionTask.started_at <= end_dt)
        except ValueError:
            pass
    total = query.count()
    tasks = query.offset(offset).limit(limit).all()
    return {"items": tasks, "total": total}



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
                 InspectionTask.started_at <= end_dt,
                 or_(InspectionTask.trigger_type.is_(None),
                     InspectionTask.trigger_type != "test"))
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


class TestSendRequest(BaseModel):
    """模板测试弹窗：测试发送请求（邮件需 to_addr；IM 走系统 Webhook）"""
    channel: Literal["email", "wechat", "dingtalk"] = "email"
    to_addr: str = ""


@router.post("/tasks/{task_id}/test-send")
async def test_send_task_report(
    task_id: int,
    payload: TestSendRequest,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """模板测试弹窗的测试发送：邮件发完整巡检 HTML，IM 发摘要。"""
    task = db.query(InspectionTask).filter(InspectionTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    from app.services.notify_service import NotifyService
    notify = NotifyService()
    score_text = f"{task.overall_score} 分" if task.overall_score is not None else "无评分"
    title = f"【巡检模板测试】{task.template_name}（{score_text}）"
    channel_label = {"email": "邮件", "wechat": "企业微信", "dingtalk": "钉钉"}[payload.channel]

    try:
        if payload.channel == "email":
            to_addr = (payload.to_addr or "").strip()
            if not to_addr:
                row = db.query(SystemSetting).filter(SystemSetting.key == "smtp_test_email").first()
                to_addr = (row.value if row and row.value else "").strip()
            if not to_addr:
                raise HTTPException(status_code=400, detail="请填写收件邮箱，或先在系统设置配置测试邮箱")
            if "@" not in to_addr:
                raise HTTPException(status_code=400, detail="收件邮箱格式不正确")
            from app.routers.reports import _render_inspection_html
            _, html = await _render_inspection_html(db, user, task_id)
            ok = await notify.send_mail(title, html, to_addr)
            msg = "测试邮件已发送" if ok else "邮件发送失败，请检查系统设置的 SMTP 配置"
        else:
            results = db.query(InspectionResult).filter(
                InspectionResult.task_id == task_id
            ).all()
            rank = {"critical": 0, "error": 1, "warning": 2}
            bad = []
            for r in results:
                sev = r.severity.value if hasattr(r.severity, "value") else str(r.severity)
                if sev in rank:
                    bad.append((rank[sev], r))
            bad.sort(key=lambda x: x[0])
            lines = [
                f"> **模板**: {task.template_name}",
                f"> **评分**: {score_text}",
                f"> **主机 / 指标**: {task.total_hosts or 0} 台 / {task.total_checks or 0} 项",
                f"> **异常**: 告警 {task.warning_count or 0} / 错误 {task.error_count or 0} / 严重 {task.critical_count or 0}",
            ]
            if bad:
                lines.append("> **主要异常**:")
                for _, r in bad[:5]:
                    val = f"{r.current_value}{r.unit or ''}"
                    lines.append(f"> - {r.host_name} · {r.check_name}: {val}")
            content = "\n".join(lines)
            if payload.channel == "wechat":
                ok = await notify.send_wechat(title, content)
            else:
                ok = await notify.send_dingtalk(title, content)
            msg = f"测试消息已发送（{channel_label}）" if ok else f"{channel_label}发送失败，请检查系统设置的 Webhook 配置"
    except HTTPException:
        raise
    except Exception as e:
        return {"success": False, "message": f"{channel_label}发送异常：{str(e)[:160]}"}
    return {"success": ok, "message": msg}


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
