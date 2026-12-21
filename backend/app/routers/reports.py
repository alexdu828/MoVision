"""报告生成路由"""

import io
import json
import logging
import re
import time
import zipfile
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Set
import asyncio
from urllib.parse import quote

from pydantic import BaseModel

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import InspectionTask, InspectionResult, TaskStatus, SystemSetting
from app.routers.auth import (
    get_current_user, require_role, TokenPayload, get_zabbix_client,
)
from app.services.thresholds import get_health_score_level
from app.services.report_service import ReportService
from app.services.product_info import get_product_name
from app.services.ai.tasks import BriefSuggestionGenerator, OverallSummaryGenerator
from app.services.ai.mcp import get_mcp_clients
from app.services.ai.followup import (
    FollowUpGenerator,
    MAX_ANSWER_CHARS,
    MAX_FOLLOWUP_FILES,
    MAX_FOLLOWUP_IMAGES,
    MAX_QUESTION_CHARS,
    MAX_UPLOAD_BYTES,
    build_followup_system_prompt,
    build_followup_user_message,
    build_initial_followup_messages,
    load_followup_session,
    parse_followup_attachment,
    save_followup_session,
)
from app.services.ai.contract import (
    normalize_suggestion_problem,
    normalize_summary_problem,
    summarize_problem_stats,
    build_summary_markdown,
    MAX_SUGGESTION_LEN,
    MAX_SUMMARY_PROBLEMS,
)
from app.services.ai_analyzer import AIAnalyzer
report_service = ReportService()
from app.zabbix.client import EventService

logger = logging.getLogger(__name__)
router = APIRouter()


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


async def _build_zabbix_alerts(results, user: TokenPayload = None) -> list:
    """拉取与本次巡检主机相关的当前 Zabbix 告警（查看/导出/邮件报告三入口统一口径，D2）。

    方向B：凭据统一走系统设置，由 get_zabbix_client 解析（不再区分会话态）。
    """
    zabbix_alerts = []
    client = None
    try:
        host_ids = list(set(int(r.host_id) for r in results if r.host_id))
        if not host_ids:
            return zabbix_alerts
        client = await get_zabbix_client(user)
        evt = EventService(client)

        # 获取问题列表
        problems = await evt.get_problems(host_ids=host_ids, limit=50) or []

        # 通过 trigger.get 获取关联主机名（仅触发器问题，object=="0"）
        trigger_hosts: dict[str, str] = {}  # trigger_id -> host_name
        trigger_ids = list(set(
            str(p.get("objectid"))
            for p in problems
            if str(p.get("object", "")) == "0" and p.get("objectid")
        ))
        if trigger_ids:
            try:
                tparams = {
                    "output": ["triggerid"],
                    "triggerids": trigger_ids,
                    "selectHosts": ["hostid", "host", "name"],
                }
                triggers = await client.call("trigger.get", tparams) or []
                for t in triggers:
                    tid = str(t.get("triggerid", ""))
                    hosts = t.get("hosts") or []
                    if hosts:
                        trigger_hosts[tid] = hosts[0].get("name") or hosts[0].get("host") or str(hosts[0].get("hostid", ""))
            except Exception:
                pass

        for p in problems:
            tid = str(p.get("objectid", ""))
            za_host = trigger_hosts.get(tid, "—")
            try:
                za_clock = int(float(p.get("clock", 0) or 0))
            except (TypeError, ValueError):
                za_clock = 0
            try:
                za_ack = bool(int(p.get("acknowledged", 0) or 0))
            except (TypeError, ValueError):
                za_ack = False
            try:
                za_sev = int(p.get("severity", 0) or 0)
            except (TypeError, ValueError):
                za_sev = 0
            zabbix_alerts.append({
                "source": "zabbix",
                "name": p.get("name", ""),
                "severity": za_sev,
                "host_name": za_host,
                "clock": za_clock,
                "acknowledged": za_ack,
            })
    except Exception as e:
        logger.warning(f"获取 Zabbix 告警失败: {e}")
    finally:
        if client is not None and getattr(client, "_client", None):
            try:
                await client._client.aclose()
            except Exception as e:
                logger.warning(f"关闭 Zabbix 客户端失败: {e}")
    return zabbix_alerts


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
    level = "健康" if overall_score is None else get_health_score_level(overall_score)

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
    db.query(InspectionResult).filter(InspectionResult.task_id == task_id).delete()
    db.delete(task)
    db.commit()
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
    return {"message": f"已删除 {len(ids)} 条报告"}

async def _fetch_zabbix_problems(client, groupids=None, limit: int = 100) -> List[dict]:
    """共享：拉取与 Zabbix 界面「活跃问题」同口径的问题，并回查主机名。

    过滤规则与 Zabbix Monitoring → Problems 一致：
    - 仅未恢复的问题（recent=False），排除已抑制问题（suppressed=False）；
    - 仅启用触发器（trigger.status=0）且位于监控主机（host.status=0）；
    - 排除事件关联产生的从属问题（cause_eventid != 0）；
    - groupids 传 list 时按「命中任一主机组」过滤（problem.get 原生支持）。

    注意：Zabbix 7.4 已移除 problem.get 的 selectHosts 参数（unexpected parameter），
    改用 trigger.get 按 objectid（触发器 ID，object=='0'）回查主机与状态。
    """
    # 先多取一些再过滤，避免禁用触发器/未监控主机的问题挤占 limit 配额。
    fetch_limit = max(limit, 500)
    params = {
        "output": [
            "eventid", "name", "severity", "clock", "acknowledged",
            "source", "object", "objectid", "suppressed", "r_eventid", "cause_eventid",
        ],
        "sortfield": "eventid",
        "sortorder": "DESC",
        "limit": fetch_limit,
        "source": 0,
        "object": 0,
        "suppressed": False,
        "recent": False,
    }
    if groupids:
        params["groupids"] = groupids if isinstance(groupids, list) else [groupids]
    problems = await client.call("problem.get", params)

    # Zabbix JSON 里的 object/objectid 可能是字符串或数字（如 object=0/objectid=123），
    # 统一转成字符串再比对，否则数字型响应会漏查主机名。
    trigger_ids = [
        str(p.get("objectid"))
        for p in (problems or [])
        if str(p.get("object", "")) == "0" and p.get("objectid")
    ]
    host_map: Dict[str, list] = {}
    if trigger_ids:
        triggers = await client.call(
            "trigger.get",
            {
                "triggerids": trigger_ids,
                "output": ["triggerid", "status"],
                "selectHosts": ["hostid", "host", "name", "status"],
            },
        )
        for t in (triggers or []):
            # status=0 表示触发器启用；只保留监控中的主机（status=0）。
            if str(t.get("status", "0")) != "0":
                host_map[str(t.get("triggerid"))] = []
                continue
            host_map[str(t.get("triggerid"))] = [
                h for h in (t.get("hosts") or [])
                if str(h.get("status", "0")) == "0"
            ]

    sev_map = {0: "未分类", 1: "信息", 2: "警告", 3: "一般严重", 4: "严重", 5: "灾难"}
    items = []
    for p in (problems or []):
        # 防御性二次校验：桩数据或旧版 API 可能未按服务端参数过滤。
        if str(p.get("source", "0")) != "0" or str(p.get("object", "0")) != "0":
            continue
        if str(p.get("suppressed", "0")).lower() in ("1", "true"):
            continue
        if str(p.get("r_eventid", "0")) not in ("", "0", "None"):
            continue
        if str(p.get("cause_eventid", "0")) not in ("", "0", "None"):
            continue
        hosts = host_map.get(str(p.get("objectid"))) or []
        if not hosts:
            continue
        items.append({
            "eventid": p.get("eventid"),
            "name": p.get("name", ""),
            "severity": int(p.get("severity", 0)),
            "severity_label": sev_map.get(int(p.get("severity", 0)), "未知"),
            "clock": int(p.get("clock", 0)),
            "acknowledged": bool(int(p.get("acknowledged", 0))),
            "hosts": [{"hostid": h.get("hostid"), "name": h.get("name") or h.get("host")} for h in hosts],
        })
        if len(items) >= limit:
            break
    return items


@router.get("/zabbix-problems")
async def get_zabbix_problems(
    host_group_ids: str = Query(None, description="按主机组过滤(逗号分隔多个ID)；不传则返回全局当前活跃问题"),
    limit: int = Query(100, le=500),
    user: TokenPayload = Depends(get_current_user),
):
    """只读：拉取 Zabbix 当前活跃问题（problem.get + selectHosts）。

    与巡检采集逻辑完全解耦，仅做展示用途；凭据由 get_zabbix_client
    统一从系统设置解析（API Token 优先，其次用户名/密码），与登录会话无关。
    """
    try:
        client = await get_zabbix_client(user)
    except HTTPException:
        raise   # 凭据不可用已是 502，原样透传（勿再包成 401 触发前端退登）
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"无法解析 Zabbix 凭据: {e}")
    try:
        gids = None
        if host_group_ids:
            try:
                gids = [int(x) for x in str(host_group_ids).split(",") if x.strip()]
            except ValueError:
                raise HTTPException(status_code=400, detail="host_group_ids 需为逗号分隔的数字 ID")
        items = await _fetch_zabbix_problems(client, groupids=gids, limit=limit)
    except HTTPException:
        raise
    except Exception as e:
        logger.warning("拉取 Zabbix 当前问题失败: %s", e)
        raise HTTPException(status_code=502, detail=f"Zabbix 问题拉取失败: {e}")
    finally:
        if client._client:
            await client._client.aclose()
    return {"total": len(items), "items": items}


async def _fetch_zabbix_resolved_problems(
    client,
    groupids=None,
    limit: int = 100,
    days: int = 7,
) -> List[dict]:
    """共享：拉取近期已恢复（已处理）的 Zabbix 触发器问题。

    Zabbix 7.4 的 problem.get 只保留当前活跃问题，历史恢复需从 event.get 获取：
    - 先查时间窗口内的恢复事件（value=0），排除已抑制事件；
    - 再按触发器和 eventid 匹配对应的问题事件（value=1，r_eventid == 恢复事件 eventid），
      取得发生时间、级别、确认状态；问题可能早于窗口开始，因此向前回看 90 天；
    - 与活跃问题保持同一过滤口径：启用触发器、监控主机、非从属事件；
    - 结果按恢复时间倒序，受 days 时间窗口和 limit 限制，避免拉取全量历史。
    """
    since = int(time.time()) - days * 86400
    fetch_limit = min(max(limit * 4, 500), 2000)
    recovery_params = {
        "output": ["eventid", "objectid", "clock", "name", "suppressed"],
        "source": 0,
        "object": 0,
        "value": 0,
        "time_from": since,
        "sortfield": "clock",
        "sortorder": "DESC",
        "limit": fetch_limit,
    }
    if groupids:
        recovery_params["groupids"] = groupids if isinstance(groupids, list) else [groupids]
    recoveries = await client.call("event.get", recovery_params)
    recoveries = [
        r for r in (recoveries or [])
        if str(r.get("suppressed", "0")).lower() not in ("1", "true")
    ]
    recoveries.sort(key=lambda r: int(r.get("clock", 0) or 0), reverse=True)
    if not recoveries:
        return []

    trigger_ids = sorted({
        str(r.get("objectid")) for r in recoveries if r.get("objectid")
    })
    problem_params = {
        "output": [
            "eventid", "objectid", "clock", "name", "severity", "acknowledged",
            "r_eventid", "suppressed", "cause_eventid",
        ],
        "source": 0,
        "object": 0,
        "value": 1,
        "objectids": trigger_ids,
        "time_from": since - 90 * 86400,
        "sortfield": "clock",
        "sortorder": "DESC",
        "limit": fetch_limit * 2,
    }
    if groupids:
        problem_params["groupids"] = groupids if isinstance(groupids, list) else [groupids]
    problem_events = await client.call("event.get", problem_params)
    problem_by_recovery: Dict[str, dict] = {}
    for p in (problem_events or []):
        rid = str(p.get("r_eventid", "0"))
        if rid in ("", "0", "None"):
            continue
        if str(p.get("suppressed", "0")).lower() in ("1", "true"):
            continue
        if str(p.get("cause_eventid", "0")) not in ("", "0", "None"):
            continue
        problem_by_recovery[rid] = p

    matched = []
    for r in recoveries:
        p = problem_by_recovery.get(str(r.get("eventid")))
        if p:
            matched.append((r, p))
    if not matched:
        return []

    matched_trigger_ids = sorted({
        str(p.get("objectid")) for _, p in matched if p.get("objectid")
    })
    triggers = await client.call(
        "trigger.get",
        {
            "triggerids": matched_trigger_ids,
            "output": ["triggerid", "status"],
            "selectHosts": ["hostid", "host", "name", "status"],
        },
    )
    host_map: Dict[str, list] = {}
    for t in (triggers or []):
        if str(t.get("status", "0")) != "0":
            host_map[str(t.get("triggerid"))] = []
            continue
        host_map[str(t.get("triggerid"))] = [
            h for h in (t.get("hosts") or [])
            if str(h.get("status", "0")) == "0"
        ]

    sev_map = {0: "未分类", 1: "信息", 2: "警告", 3: "一般严重", 4: "严重", 5: "灾难"}
    items = []
    for r, p in matched:
        hosts = host_map.get(str(p.get("objectid"))) or []
        if not hosts:
            continue
        clock = int(p.get("clock", 0) or 0)
        r_clock = int(r.get("clock", 0) or 0)
        severity = int(p.get("severity", 0) or 0)
        items.append({
            "eventid": p.get("eventid"),
            "recovery_eventid": r.get("eventid"),
            "name": p.get("name") or r.get("name") or "",
            "severity": severity,
            "severity_label": sev_map.get(severity, "未知"),
            "clock": clock,
            "r_clock": r_clock,
            "duration_seconds": max(0, r_clock - clock),
            "acknowledged": bool(int(p.get("acknowledged", 0) or 0)),
            "hosts": [{"hostid": h.get("hostid"), "name": h.get("name") or h.get("host")} for h in hosts],
        })
        if len(items) >= limit:
            break
    return items


@router.get("/zabbix-resolved-problems")
async def get_zabbix_resolved_problems(
    host_group_ids: str = Query(None, description="按主机组过滤(逗号分隔多个ID)；不传则返回全局已处理故障"),
    days: int = Query(7, ge=1, le=30, description="回看天数，默认近 7 天"),
    limit: int = Query(100, le=500),
    user: TokenPayload = Depends(get_current_user),
):
    """只读：拉取 Zabbix 近期已恢复（已处理）故障，独立于当前活跃问题。"""
    try:
        client = await get_zabbix_client(user)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"无法解析 Zabbix 凭据: {e}")
    try:
        gids = None
        if host_group_ids:
            try:
                gids = [int(x) for x in str(host_group_ids).split(",") if x.strip()]
            except ValueError:
                raise HTTPException(status_code=400, detail="host_group_ids 需为逗号分隔的数字 ID")
        items = await _fetch_zabbix_resolved_problems(client, groupids=gids, limit=limit, days=days)
    except HTTPException:
        raise
    except Exception as e:
        logger.warning("拉取 Zabbix 已处理故障失败: %s", e)
        raise HTTPException(status_code=502, detail=f"Zabbix 已处理故障拉取失败: {e}")
    finally:
        if client._client:
            await client._client.aclose()
    return {"total": len(items), "days": days, "items": items}


@router.get("/zabbix-problem-groups")
async def get_zabbix_problem_groups(
    user: TokenPayload = Depends(get_current_user),
):
    """只读：返回当前有活跃问题的主机组列表（含问题数），供前端下拉多选。

    仅统计存在未恢复问题的主机组，不展示「干净」的主机组，避免用户盲选。
    """
    try:
        client = await get_zabbix_client(user)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"无法解析 Zabbix 凭据: {e}")
    try:
        items = await _fetch_zabbix_problems(client, groupids=None, limit=1000)
        # 收集所有 hostid -> 主机组映射。
        # 注意：本环境 host.get 的 selectGroups 不返回数据，故改用
        # hostgroup.get 按 hostids 过滤 + selectHosts 反向构建主机->组关系（已验证可用）。
        host_ids: Set[str] = set()
        for it in items:
            for h in (it.get("hosts") or []):
                if h.get("hostid"):
                    host_ids.add(str(h.get("hostid")))
        host_to_groups: Dict[str, List[dict]] = {}
        if host_ids:
            groups = await client.call(
                "hostgroup.get",
                {"hostids": list(host_ids), "output": ["groupid", "name"], "selectHosts": ["hostid"]},
            )
            for g in (groups or []):
                for h in (g.get("hosts") or []):
                    hid = str(h.get("hostid"))
                    host_to_groups.setdefault(hid, []).append({"groupid": g.get("groupid"), "name": g.get("name")})
        group_meta: Dict[str, str] = {}
        for gs in host_to_groups.values():
            for g in gs:
                gid = str(g.get("groupid"))
                g["groupid"] = gid
                group_meta[gid] = g.get("name")
        # 聚合：问题所属主机所在的主机组均计入（同一问题可命中多个组）
        agg: Dict[str, dict] = {}
        for it in items:
            gids: Set[str] = set()
            for h in (it.get("hosts") or []):
                for g in host_to_groups.get(str(h.get("hostid")), []):
                    gids.add(str(g.get("groupid")))
            for gid in gids:
                if gid not in agg:
                    agg[gid] = {"groupid": gid, "name": group_meta.get(gid, gid), "problem_count": 0}
                agg[gid]["problem_count"] += 1
        result = sorted(agg.values(), key=lambda x: -x["problem_count"])
    except Exception as e:
        logger.warning("拉取 Zabbix 问题主机组失败: %s", e)
        raise HTTPException(status_code=502, detail=f"Zabbix 主机组拉取失败: {e}")
    finally:
        if client._client:
            await client._client.aclose()
    return {"total": len(result), "items": result}


def _load_ai_config(db: Session):
    """从 SystemSetting 读取 AI 配置；总开关关闭或三件套不全返回 None（与报告层 _ai_ready 同口径）。"""
    from app.services.secret_box import decrypt_setting
    rows = {r.key: decrypt_setting(r.key, r.value) for r in db.query(SystemSetting).all()}
    if (rows.get("ai_enabled") or "").strip().lower() != "true":
        return None
    api_url = (rows.get("ai_api_url") or "").strip()
    api_key = (rows.get("ai_api_key") or "").strip()
    model = (rows.get("ai_model") or "").strip()
    if not (api_url and api_key and model):
        return None
    timeout = (rows.get("ai_timeout") or 60) or 60
    max_tokens = (rows.get("ai_max_tokens") or 600) or 600
    temperature = (rows.get("ai_temperature") or 0.3) or 0.3
    try:
        timeout = int(timeout)
    except (TypeError, ValueError):
        timeout = 60
    try:
        max_tokens = int(max_tokens)
    except (TypeError, ValueError):
        max_tokens = 600
    try:
        temperature = float(temperature)
    except (TypeError, ValueError):
        temperature = 0.3
    return {
        "api_url": api_url,
        "api_key": api_key,
        "model": model,
        "timeout": timeout,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }


class ZabbixProblemAIReq(BaseModel):
    """聚合后的 Zabbix 当前问题（点击「AI 分析」按钮时提交，按问题名聚合）。"""
    name: str = ""
    severity_label: str = ""
    hosts: list = []
    count: int = 1


class ProblemSummaryItem(BaseModel):
    """故障分析问题清单的一行（巡检报告问题或 Zabbix 聚合问题）。"""
    source: str = "patrol"
    title: str = ""
    level: str = "info"
    level_label: str = ""
    hosts: str = ""
    value: str = ""
    context: str = ""
    time: str = ""


class ProblemSummaryReq(BaseModel):
    """整体分析请求：前端已按「选中优先，否则当前筛选结果」收敛问题范围。"""
    problems: list[ProblemSummaryItem] = []


@router.post("/zabbix-problems/ai-analyze")
async def analyze_zabbix_problem(
    body: ZabbixProblemAIReq,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """按需 AI 分析单条 Zabbix 当前问题（惰性调用：仅在用户点击「AI 分析」按钮时触发）。

    与巡检报告落库的「一句话建议」共用同一契约（app.services.ai.contract）：
    同一个 BriefSuggestionGenerator + 同一个 prompt 模板 + 同一个 severity 归一
    + 同一个截断长度，保证两处建议口径一致。失败兜底「AI 未配置 / AI 分析失败」。
    """
    cfg = _load_ai_config(db)
    if cfg is None:
        raise HTTPException(status_code=400, detail="AI 未启用或未配置，请在「系统设置 → AI 分析」中开启并配置模型后重试")

    # 归一为统一契约输入（面板态 → 规范字段）
    norm = normalize_suggestion_problem({
        "severity_label": body.severity_label,
        "name": body.name,
        "hosts": body.hosts,
        "count": body.count,
    })
    generator = BriefSuggestionGenerator(
        cfg["api_url"], cfg["api_key"], cfg["model"],
        temperature=cfg["temperature"], max_tokens=cfg["max_tokens"], timeout=cfg["timeout"],
    )
    try:
        detail = await generator.generate_one(norm)
    except Exception as e:
        logger.warning("Zabbix 问题 AI 分析失败: %s", e)
        raise HTTPException(status_code=502, detail=f"AI 分析失败，请检查系统设置中的 AI 模型配置: {e}")
    if not detail:
        raise HTTPException(status_code=502, detail="AI 未返回有效建议，请检查系统设置中的 AI 模型配置")
    return {"suggestion": (detail.get("summary") or "")[:MAX_SUGGESTION_LEN], "detail": detail}


@router.post("/problems/ai-summary")
async def summarize_problems(
    body: ProblemSummaryReq,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """对故障分析问题清单中筛选/选中的问题生成整体分析（非逐条清单）。

    输入范围由前端决定：有勾选时用勾选问题，否则用当前筛选结果；
    后端做字段裁剪与统计，要求模型归并共性根因、风险链和处置优先级。
    """
    cfg = _load_ai_config(db)
    if cfg is None:
        raise HTTPException(status_code=400, detail="AI 未启用或未配置，请在「系统设置 → AI 分析」中开启并配置模型后重试")
    raw_items = [p.model_dump() for p in body.problems if (p.title or "").strip()]
    if not raw_items:
        raise HTTPException(status_code=400, detail="请先筛选或勾选至少一条问题，再生成整体汇总")
    if len(raw_items) > MAX_SUMMARY_PROBLEMS:
        raise HTTPException(status_code=400,
                            detail=f"一次整体分析最多支持 {MAX_SUMMARY_PROBLEMS} 条问题，请缩小筛选范围或减少勾选")
    problems = [normalize_summary_problem(x) for x in raw_items]
    stats = summarize_problem_stats(problems)
    generator = OverallSummaryGenerator(
        cfg["api_url"], cfg["api_key"], cfg["model"],
        temperature=cfg["temperature"], max_tokens=cfg["max_tokens"], timeout=cfg["timeout"],
    )
    detail = await generator.generate(problems, stats)
    if not detail or not (detail.get("summary") or "").strip():
        raise HTTPException(status_code=502, detail="AI 未返回有效汇总，请检查系统设置中的 AI 模型配置")
    # 统一将结构化结果归一化为标准 Markdown 故障链报告，再走现有白名单转换；
    # 前端仍会经 DOMPurify 兜底消毒后渲染。
    report_markdown = build_summary_markdown(detail)
    report_html = AIAnalyzer(
        cfg["api_url"], cfg["api_key"], cfg["model"],
    )._markdown_to_html(report_markdown)
    return {
        "suggestion": detail["summary"],
        "detail": detail,
        "stats": stats,
        "html": report_html,
    }


@router.post("/problems/ai-summary/followup")
async def followup_problem_summary(
    question: str = Form(""),
    context: str = Form("{}"),
    conversation_id: str = Form(""),
    history: str = Form("[]"),
    files: Optional[List[UploadFile]] = File(default=None),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """基于初步深度根因分析结果继续追问，支持图片与文本类附件证据。

    - 图片走 OpenAI 兼容多模态 image_url（需当前模型支持视觉）；
    - 日志/配置/CSV 等文本附件提取文本后随本次追问发送；
    - 返回 answer（Markdown）与经白名单转换的 html，前端仍经 DOMPurify 消毒。
    """
    cfg = _load_ai_config(db)
    if cfg is None:
        raise HTTPException(status_code=400, detail="AI 未启用或未配置，请在「系统设置 → AI 分析」中开启并配置模型后重试")

    q = (question or "").strip()
    if len(q) > MAX_QUESTION_CHARS:
        raise HTTPException(status_code=400, detail=f"追问内容不能超过 {MAX_QUESTION_CHARS} 字")
    uploads = files or []
    if len(uploads) > MAX_FOLLOWUP_FILES:
        raise HTTPException(status_code=400, detail=f"一次追问最多上传 {MAX_FOLLOWUP_FILES} 个附件")
    if not q and not uploads:
        raise HTTPException(status_code=400, detail="请输入追问内容或上传附件")

    try:
        context_obj = json.loads(context) if context else {}
    except Exception:
        raise HTTPException(status_code=400, detail="初步分析上下文格式无效")
    if not isinstance(context_obj, dict):
        raise HTTPException(status_code=400, detail="初步分析上下文格式无效")
    try:
        history_items = json.loads(history) if history else []
    except Exception:
        history_items = []
    if not isinstance(history_items, list):
        history_items = []

    attachments: list = []
    image_count = 0
    for upload in uploads:
        name = upload.filename or "附件"
        try:
            data = await upload.read(MAX_UPLOAD_BYTES + 1)
        except Exception:
            raise HTTPException(status_code=400, detail=f"读取附件「{name}」失败")
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=400, detail=f"附件「{name}」超过 5MB 限制")
        try:
            att = parse_followup_attachment(name, upload.content_type or "", data)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if att["kind"] == "image":
            image_count += 1
            if image_count > MAX_FOLLOWUP_IMAGES:
                raise HTTPException(status_code=400, detail=f"一次追问最多上传 {MAX_FOLLOWUP_IMAGES} 张图片")
        attachments.append(att)

    owner = getattr(user, "sub", "") or ""
    system_prompt = build_followup_system_prompt(context_obj)
    stored_cid = (conversation_id or "").strip()
    stored_messages = load_followup_session(stored_cid, owner) if stored_cid else None
    if stored_messages is not None:
        messages = stored_messages
        cid = stored_cid
    else:
        messages = build_initial_followup_messages(system_prompt, history_items)
        cid = ""
    messages.append(build_followup_user_message(q, attachments))

    mcp_clients = get_mcp_clients()
    generator = FollowUpGenerator(
        cfg["api_url"], cfg["api_key"], cfg["model"],
        temperature=cfg["temperature"], max_tokens=cfg["max_tokens"], timeout=cfg["timeout"],
        mcp_clients=mcp_clients,
    )
    try:
        answer, tool_calls = await generator.answer_with_tools(messages)
    except Exception as exc:
        logger.warning("深度根因分析追问失败: %s", exc)
        hints = []
        if image_count:
            hints.append("当前模型可能不支持图片输入，请更换支持视觉的模型或改用文本附件")
        if mcp_clients:
            hints.append("当前模型可能不支持工具调用（tools），请更换支持 Function Calling 的模型")
        hint = f"；{'；'.join(hints)}" if hints else ""
        raise HTTPException(status_code=502, detail=f"追问失败：{exc}{hint}")
    if not answer:
        raise HTTPException(status_code=502, detail="AI 未返回有效回答，请检查系统设置中的 AI 模型配置后重试")

    answer = answer[:MAX_ANSWER_CHARS]
    messages.append({"role": "assistant", "content": answer})
    cid = save_followup_session(cid, owner, messages)
    answer_html = AIAnalyzer(
        cfg["api_url"], cfg["api_key"], cfg["model"],
    )._markdown_to_html(answer)
    return {
        "conversation_id": cid,
        "answer": answer,
        "html": answer_html,
        "tool_calls": tool_calls,
        "mcp_available": bool(mcp_clients),
    }
