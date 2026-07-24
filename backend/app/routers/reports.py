"""报告生成路由"""

import io
import logging
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Set
from pydantic import BaseModel

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import InspectionTask, InspectionResult, PeriodicReportTask, TaskStatus, SystemSetting
from app.routers.auth import get_current_user, TokenPayload, get_zabbix_client
from app.config import settings
from app.services.thresholds import get_health_score_level
from app.services.report_service import ReportService
from app.services.ai.tasks import BriefSuggestionGenerator
from app.services.ai.contract import (
    normalize_suggestion_problem,
    MAX_SUGGESTION_LEN,
)
report_service = ReportService()
from app.zabbix.client import ZabbixClient, EventService

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/health-score")
async def get_health_score(
    days: int = Query(7, description="回溯天数"),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    time_from = datetime.now() - timedelta(days=days)
    tasks = db.query(InspectionTask).filter(
        InspectionTask.status == TaskStatus.COMPLETED,
        InspectionTask.finished_at >= time_from,
    ).order_by(InspectionTask.finished_at.desc()).limit(50).all()
    if not tasks:
        return {"overall_score": None, "level": "暂无数据", "trend": []}
    latest = tasks[0]
    # 级别统一由 thresholds.get_health_score_level 计算，禁止再硬编码 90/70/60
    level = "健康" if latest.overall_score is None else get_health_score_level(latest.overall_score)
    trend = [{"id": t.id, "date": t.finished_at.strftime("%m-%d %H:%M") if t.finished_at else "", "score": t.overall_score, "template_name": t.template_name} for t in tasks if t.overall_score is not None]
    # tasks 按 finished_at DESC（新→旧）排列，而趋势图 x 轴需从左到右递增（旧→新），
    # 故此处将 trend 反转为升序，保证时间轴方向正确（最左=最早，最右=最新）。
    trend = list(reversed(trend))
    return {"overall_score": latest.overall_score, "level": level, "healthy_count": latest.healthy_count, "warning_count": latest.warning_count, "error_count": latest.error_count, "critical_count": latest.critical_count, "total_checks": latest.total_checks, "total_hosts": latest.total_hosts, "latest_task_id": latest.id, "latest_time": latest.finished_at, "trend": trend}


@router.get("/export/{task_id}")
async def export_report(
    task_id: int,
    fmt: str = Query("html", pattern="^(html|json|pdf)$"),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """导出巡检报告（html / json / pdf）"""
    task = db.query(InspectionTask).filter(InspectionTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    results = db.query(InspectionResult).filter(InspectionResult.task_id == task_id).all()
    svc = ReportService()

    # 获取 Zabbix 当前告警（动态凭据：会话态丢失时回退系统设置，重启/重部署后也能拉到，不再依赖会失效的 user.zabbix_token）
    zabbix_alerts = []
    if fmt != "json":
        try:
            host_ids = list(set(int(r.host_id) for r in results if r.host_id))
            if host_ids:
                client = get_zabbix_client(user)
                evt = EventService(client)
                problems = await evt.get_problems(host_ids=host_ids, limit=50)
                if client._client:
                    await client._client.aclose()
                for p in problems:
                    zabbix_alerts.append({
                        "source": "zabbix",
                        "name": p.get("name", ""),
                        "severity": int(p.get("severity", 0)),
                    })
        except Exception as e:
            logger.warning(f"获取 Zabbix 告警失败: {e}")

    if fmt == "json":
        data = svc.generate_json(task, results)
        return Response(content=data, media_type="application/json",
                        headers={"Content-Disposition": f"attachment; filename=patrol_report_{task_id}.json"})


    html = svc.generate_html(task, results, zabbix_alerts, "")

    if fmt == "pdf":
        try:
            from weasyprint import HTML
            pdf_bytes = HTML(string=html).write_pdf()
            return Response(content=pdf_bytes, media_type="application/pdf",
                            headers={"Content-Disposition": f"inline; filename=patrol_report_{task_id}.pdf"})
        except ImportError:
            raise HTTPException(status_code=500, detail="PDF 生成库未安装")
        except Exception as e:
            logger.exception("PDF 生成失败")
            raise HTTPException(status_code=500, detail=f"PDF 生成失败: {e}")

    return Response(content=html, media_type="text/html",
                    headers={"Content-Disposition": f"inline; filename=patrol_report_{task_id}.html"})
    
@router.get("/periodic/{periodic_task_id}")
async def export_periodic_report(
    periodic_task_id: int,
    fmt: str = Query("html", pattern="^(html|json|pdf)$"),
    period: str = Query("daily", pattern="^(daily|weekly|monthly)$"),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """导出日/周/月报聚合报告"""
    from app.models.models import PeriodicReportTask
    import json as json_mod
    task = db.query(PeriodicReportTask).filter(PeriodicReportTask.id == periodic_task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="聚合报告不存在")
    if fmt == "json":
        return Response(content=json_mod.dumps(task.summary_json or {}, ensure_ascii=False, default=str), media_type="application/json")
    html = report_service.generate_periodic_html(task, period)
    if fmt == "pdf":
        try:
            pdf_data = __import__("weasyprint").HTML(string=html).write_pdf()
            return Response(content=pdf_data, media_type="application/pdf", headers={"Content-Disposition": f"inline; filename=periodic_report_{period}_{periodic_task_id}.pdf"})
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"PDF生成失败: {e}")
    return Response(content=html, media_type="text/html")

@router.get("/recent-issues")
async def get_recent_issues(
    limit: int = Query(20, le=100),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """获取近期巡检发现的问题详情（包含巡检阈值告警 + Zabbix 告警）"""
    from app.services.issue_service import build_recent_issues
    return await build_recent_issues(db, user, limit)

@router.delete("/task/{task_id}")
async def delete_task(
    task_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """删除单条巡检报告"""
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
):
    """批量删除巡检报告"""
    if not ids:
        raise HTTPException(status_code=400, detail="请选择要删除的报告")
    db.query(InspectionResult).filter(InspectionResult.task_id.in_(ids)).delete(synchronize_session=False)
    db.query(InspectionTask).filter(InspectionTask.id.in_(ids)).delete(synchronize_session=False)
    db.commit()
    return {"message": f"已删除 {len(ids)} 条报告"}

@router.post("/generate-suggestions")
async def generate_ai_suggestions(
    data: dict,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """手动异步重算巡检结果 AI 建议（fire-and-forget）。

    修复契约：读 result_ids（而非旧版 task_ids），仅对
    severity in (warning, error, critical) 的结果提交异步生成任务；
    主流程立即返回，不 await AI 调用（与双触发编排 / 异步任务层一致）。
    不新增前端按钮，仅作为 AI 恢复后的手动 / 脚本触发入口。
    """
    result_ids = data.get("result_ids", [])
    if not result_ids:
        raise HTTPException(status_code=400, detail="请提供 result_ids 列表")

    # 仅接受 warning/error/critical 范围（与异步任务层生成范围一致）
    results = db.query(InspectionResult).filter(
        InspectionResult.id.in_(result_ids),
        InspectionResult.severity.in_(["warning", "error", "critical"]),
    ).all()
    ids = [r.id for r in results]
    if not ids:
        return {"success": True, "message": "无符合条件的待生成项", "enqueued": 0}

    # fire-and-forget：标记 pending 后由事件循环异步执行，主流程不 await
    import asyncio
    from app.services.ai.tasks import enqueue_result_suggestions, AISuggestionTaskRegistry
    for rid in ids:
        AISuggestionTaskRegistry.mark_pending(rid)
    asyncio.create_task(enqueue_result_suggestions(ids))
    return {"success": True, "message": f"已提交 {len(ids)} 条建议生成任务", "enqueued": len(ids)}


async def _fetch_zabbix_problems(client, groupids=None, limit: int = 100) -> List[dict]:
    """共享：拉取 Zabbix 当前活跃问题，并回查主机名。

    - Zabbix 7.4 已移除 problem.get 的 selectHosts 参数（unexpected parameter），
      改用 trigger.get 按 objectid（触发器 ID，object=='0'）回查主机名。
    - groupids 传 list 时按「命中任一主机组」过滤（problem.get 原生支持）。
    """
    params = {
        "output": ["eventid", "name", "severity", "clock", "acknowledged", "source", "object", "objectid"],
        "sortfield": "eventid",
        "sortorder": "DESC",
        "limit": limit,
    }
    if groupids:
        params["groupids"] = groupids if isinstance(groupids, list) else [groupids]
    problems = await client.call("problem.get", params)

    trigger_ids = [
        p.get("objectid")
        for p in (problems or [])
        if p.get("object") == "0" and p.get("objectid")
    ]
    host_map: Dict[str, list] = {}
    if trigger_ids:
        triggers = await client.call(
            "trigger.get",
            {
                "triggerids": trigger_ids,
                "output": ["triggerid"],
                "selectHosts": ["hostid", "host", "name"],
            },
        )
        for t in (triggers or []):
            host_map[t.get("triggerid")] = t.get("hosts") or []

    sev_map = {0: "未分类", 1: "信息", 2: "警告", 3: "一般严重", 4: "严重", 5: "灾难"}
    items = []
    for p in (problems or []):
        hosts = host_map.get(p.get("objectid")) or []
        items.append({
            "eventid": p.get("eventid"),
            "name": p.get("name", ""),
            "severity": int(p.get("severity", 0)),
            "severity_label": sev_map.get(int(p.get("severity", 0)), "未知"),
            "clock": int(p.get("clock", 0)),
            "acknowledged": bool(int(p.get("acknowledged", 0))),
            "hosts": [{"hostid": h.get("hostid"), "name": h.get("name") or h.get("host")} for h in hosts],
        })
    return items


@router.get("/zabbix-problems")
async def get_zabbix_problems(
    host_group_ids: str = Query(None, description="按主机组过滤(逗号分隔多个ID)；不传则返回全局当前活跃问题"),
    limit: int = Query(100, le=500),
    user: TokenPayload = Depends(get_current_user),
):
    """只读：拉取 Zabbix 当前活跃问题（problem.get + selectHosts）。

    与巡检采集逻辑完全解耦，仅做展示用途；凭据走 get_zabbix_client
    动态解析（会话态优先、系统设置兜底），重启/重部署后同样可用。
    """
    try:
        client = get_zabbix_client(user)
    except Exception as e:
        raise HTTPException(status_code=401, detail=f"无法解析 Zabbix 凭据: {e}")
    try:
        gids = None
        if host_group_ids:
            gids = [int(x) for x in str(host_group_ids).split(",") if x.strip()]
        items = await _fetch_zabbix_problems(client, groupids=gids, limit=limit)
    except Exception as e:
        logger.warning("拉取 Zabbix 当前问题失败: %s", e)
        raise HTTPException(status_code=502, detail=f"Zabbix 问题拉取失败: {e}")
    finally:
        if client._client:
            await client._client.aclose()
    return {"total": len(items), "items": items}


@router.get("/zabbix-problem-groups")
async def get_zabbix_problem_groups(
    user: TokenPayload = Depends(get_current_user),
):
    """只读：返回当前有活跃问题的主机组列表（含问题数），供前端下拉多选。

    仅统计存在未恢复问题的主机组，不展示「干净」的主机组，避免用户盲选。
    """
    try:
        client = get_zabbix_client(user)
    except Exception as e:
        raise HTTPException(status_code=401, detail=f"无法解析 Zabbix 凭据: {e}")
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
                group_meta[g.get("groupid")] = g.get("name")
        # 聚合：问题所属主机所在的主机组均计入（同一问题可命中多个组）
        agg: Dict[str, dict] = {}
        for it in items:
            gids: Set[str] = set()
            for h in (it.get("hosts") or []):
                for g in host_to_groups.get(str(h.get("hostid")), []):
                    gids.add(g.get("groupid"))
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
    """从 SystemSetting 读取 AI 三件套（api_url/api_key/model）；未配置返回 None。"""
    rows = {r.key: r.value for r in db.query(SystemSetting).all()}
    api_url = (rows.get("ai_api_url") or "").strip()
    api_key = (rows.get("ai_api_key") or "").strip()
    model = (rows.get("ai_model") or "").strip()
    if not (api_url and api_key and model):
        return None
    return {
        "api_url": api_url,
        "api_key": api_key,
        "model": model,
        "timeout": int((rows.get("ai_timeout") or 60) or 60),
    }


class ZabbixProblemAIReq(BaseModel):
    """单条 Zabbix 当前问题（点击「AI 分析」按钮时提交）。"""
    eventid: str | int
    name: str = ""
    severity_label: str = ""
    hosts: list = []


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
        raise HTTPException(status_code=400, detail="AI 未配置，请在「系统设置 → AI 分析」中配置模型后重试")

    # 归一为统一契约输入（面板态 → 规范字段）
    norm = normalize_suggestion_problem({
        "eventid": body.eventid,
        "severity_label": body.severity_label,
        "name": body.name,
        "hosts": body.hosts,
    })
    generator = BriefSuggestionGenerator(
        cfg["api_url"], cfg["api_key"], cfg["model"], timeout=cfg["timeout"],
    )
    try:
        detail = await generator.generate_one(norm)
    except Exception as e:
        logger.warning("Zabbix 问题 AI 分析失败: %s", e)
        raise HTTPException(status_code=502, detail=f"AI 分析失败，请检查系统设置中的 AI 模型配置: {e}")
    if not detail:
        raise HTTPException(status_code=502, detail="AI 未返回有效建议，请检查系统设置中的 AI 模型配置")
    return {"suggestion": (detail.get("summary") or "")[:MAX_SUGGESTION_LEN], "detail": detail}
