"""近期问题聚合服务 — 从 router 下沉的业务逻辑。

承载 get_recent_issues 的 DB 查询 / 去重 / Zabbix 告警拉取 / 合并排序 / AI 建议缓存，
返回 dict schema 与前端消费字段完全一致，使 routers/reports.py 仅做参数校验与响应封装。
"""

import logging
from datetime import datetime, timedelta
from typing import List

from app.models.models import (
    InspectionResult, InspectionTask, InspectionSuggestion, TaskStatus, PatrolFaultCase,
)
from app.services.patrol_fault_service import issue_source_key, serialize_case


from app.routers.auth import TokenPayload

logger = logging.getLogger(__name__)


async def build_recent_issues(db, user: TokenPayload, limit: int) -> List[dict]:
    """获取近期巡检发现的问题详情（巡检阈值告警 + Zabbix 告警）。

    返回字段（与前端消费一致，12 字段向后兼容，仅新增 ai_suggestion）：
    id / severity / severity_label / description / host_name / check_name /
    current_value / task_name / task_id / alert_count / suggestion /
    suggestion_source / source / ai_suggestion
    """
    SEV_RANK = {"critical": 0, "error": 1, "warning": 2}

    # 1. 巡检阈值告警：7 天内按 (主机, 指标) 去重并统计真实出现频次
    time_from = datetime.now() - timedelta(days=7)
    # 复用报告的 compute_report_alerts 口径（对齐"巡检报告-告警列表"区），
    # 跨近 7 天所有 completed 任务聚合，保证面板与报告口径一致。
    from app.services.report_service import compute_report_alerts
    from app.services.report_scope import device_task_conditions
    SEV = {"info": 0, "warning": 2, "error": 3, "critical": 4}
    tasks = db.query(InspectionTask).filter(
        InspectionTask.finished_at >= time_from,
        *device_task_conditions(),   # 仅设备任务，排除业务链与巡检预览
    ).all()

    severity_label = {"warning": "警告", "error": "错误", "critical": "严重"}
    agg: dict = {}
    # 单条 IN 查询取回窗口内全部异常结果，本地按 task 分组（替代逐任务 N+1）
    results_by_task: dict[int, list] = {}
    result_by_id: dict[int, object] = {}
    if tasks:
        rows = db.query(InspectionResult).filter(
            InspectionResult.task_id.in_([t.id for t in tasks]),
            InspectionResult.severity.in_(["warning", "error", "critical"]),
        ).all()
        for r in rows:
            results_by_task.setdefault(r.task_id, []).append(r)
            if getattr(r, "id", None) is not None:
                result_by_id[r.id] = r
    for t in tasks:
        res = results_by_task.get(t.id, [])
        entries, _ = compute_report_alerts(res, t.finished_at or datetime.now())
        for e in entries:
            meta = result_by_id.get(e.result_id)
            key = issue_source_key(
                getattr(meta, "host_id", None), e.host_name,
                getattr(meta, "item_key", None), e.check_name,
                getattr(meta, "instance", None),
            )
            cur = agg.get(key)
            if cur is None:
                agg[key] = {
                    "host": e.host_name, "check": e.check_name,
                    "severity": e.severity, "count": 1,
                    "result_id": e.result_id, "val": f"{e.current_value}{e.unit}",
                    "task_name": t.template_name or "", "task_id": t.id,
                    "triggered_at": e.triggered_at, "is_resolved": e.is_resolved,
                    "duration_hours": e.duration_hours,
                    "host_id": getattr(meta, "host_id", None),
                    "item_key": getattr(meta, "item_key", "") or "",
                    "instance": getattr(meta, "instance", "") or "",
                }
            else:
                cur["count"] += 1
                if SEV.get(e.severity, 0) > SEV.get(cur["severity"], 0):
                    cur["severity"] = e.severity
                    cur["result_id"] = e.result_id
                    cur["val"] = f"{e.current_value}{e.unit}"

    def _suggestion_for(check_name: str) -> str:
        cn = check_name or ""
        if "cpu" in cn.lower(): return "检查进程负载，考虑扩容或优化代码"
        if "内存" in cn or "memory" in cn.lower(): return "排查内存泄漏，清理缓存或增加内存"
        if "磁盘" in cn or "disk" in cn.lower(): return "清理日志和临时文件，考虑扩容存储"
        if "ping" in cn.lower(): return "检查网络连通性和防火墙规则"
        return "请在 Zabbix 中查看详情并分析原因"

    issues = []
    for cur in agg.values():
        skey = issue_source_key(
            cur.get("host_id"), cur["host"], cur.get("item_key"),
            cur["check"], cur.get("instance"),
        )
        issues.append({
            "id": cur["result_id"], "severity": cur["severity"],
            "source_key": skey,
            "host_id": cur.get("host_id"), "item_key": cur.get("item_key", ""),
            "instance": cur.get("instance", ""),
            "severity_label": severity_label.get(cur["severity"], cur["severity"]),
            "description": f"{cur['host']} — {cur['check']}：{cur['val']}",
            "host_name": cur["host"], "check_name": cur["check"],
            "current_value": cur["val"],
            "task_name": cur["task_name"], "task_id": cur["task_id"],
            "alert_count": cur["count"], "_max_id": cur["result_id"],
            "suggestion": _suggestion_for(cur["check"]), "source": "patrol",
            "triggered_at": cur["triggered_at"].strftime("%Y-%m-%d %H:%M") if cur["triggered_at"] else "",
            "is_resolved": cur["is_resolved"], "duration_hours": cur["duration_hours"],
        })

    # 3. 合并巡逻问题（已移除 zabbix 实时源，避免与前端"Zabbix 当前问题"面板重复），
    #    按 D3 决策：单次 warning 不展示，error/critical 无条件展示。
    all_issues = [
        i for i in issues
        if not (i["severity"] == "warning" and i["alert_count"] == 1)
    ]
    all_issues.sort(key=lambda i: (-i["alert_count"], SEV_RANK.get(i["severity"], 9), -i.get("_max_id", 0)))
    # 故障单状态覆盖：已结单的巡检问题不再留在活跃列表；活跃单带出处置状态。
    try:
        keys = [i["source_key"] for i in all_issues]
        latest_cases = {}
        if keys:
            for c in db.query(PatrolFaultCase).filter(
                PatrolFaultCase.source_key.in_(keys)
            ).order_by(PatrolFaultCase.id.asc()).all():
                latest_cases[c.source_key] = c
        filtered = []
        for i in all_issues:
            c = latest_cases.get(i["source_key"])
            if c is not None and c.closed_at is not None:
                continue  # 已有结单周期 → 已处理故障页展示
            if c is not None:
                i.update({
                    "fault_case_id": c.id, "fault_status": c.status,
                    "fault_owner": c.owner or "", "fault_action": c.action or "",
                    "fault_root_cause": c.root_cause or "",
                    "fault_verify_note": c.verify_note or "",
                    "fault_disposed_at": c.disposed_at.strftime("%Y-%m-%d %H:%M") if c.disposed_at else "",
                })
            else:
                i.update({"fault_case_id": None, "fault_status": "pending",
                          "fault_owner": "", "fault_action": "", "fault_root_cause": "",
                          "fault_verify_note": "", "fault_disposed_at": ""})
            filtered.append(i)
        all_issues = filtered
    except Exception as e:
        logger.warning("附加巡检故障单状态失败: %s", e)

    all_issues = all_issues[:limit]
    for i in all_issues:
        i.pop("_max_id", None)
    # AI 建议缓存：新增 ai_suggestion 字段（有则填文本，无则空串），
    # 原模板 suggestion 字段保持不变（向后兼容），suggestion_source 标记来源。
    if all_issues:
        patrol_ids = [i["id"] for i in all_issues if i.get("source") != "zabbix"]
        if patrol_ids:
            ai_map = {s.result_id: s.suggestion for s in db.query(InspectionSuggestion).filter(
                InspectionSuggestion.result_id.in_(patrol_ids),
                InspectionSuggestion.source == "ai",
            ).all()}
            for i in all_issues:
                if i.get("source") != "zabbix" and i["id"] in ai_map:
                    i["ai_suggestion"] = ai_map[i["id"]]
                    i["suggestion_source"] = "ai"
                else:
                    i["suggestion_source"] = "template" if i.get("source") != "zabbix" else ""
    for i in all_issues:
        if "ai_suggestion" not in i:
            i["ai_suggestion"] = ""
        if "suggestion_source" not in i:
            i["suggestion_source"] = "template" if i.get("source") != "zabbix" else ""
    return all_issues
