"""计划报告数据采集辅助：周期序列、模板覆盖明细与严重度排序。"""

from collections import Counter
from datetime import datetime, timedelta
from typing import List, Optional

from sqlalchemy.orm import Session

from app.models.models import InspectionTask, InspectionTemplate, Severity

SEV_ORDER = {Severity.CRITICAL: 0, Severity.ERROR: 1, Severity.WARNING: 2}


def _period_series(db: Session, tids: List[int], start: datetime, end: datetime):
    """按日/按自然周汇总计划范围任务，供周报/月报趋势视角使用。

    - daily：每个有完成任务的日期取各模板最近一次，计算日快照；
    - weekly：把日快照按自然周（周一起）聚合，供月报看长期走势；
    - run_counts：窗口内各模板全部完成次数，用于表达执行频次与覆盖。
    """
    if not tids:
        return [], [], {}
    from app.services.report_scope import device_task_conditions
    tasks = (
        db.query(InspectionTask)
        .filter(
            InspectionTask.template_id.in_(tids),
            *device_task_conditions(),
            InspectionTask.finished_at >= start,
            InspectionTask.finished_at < end,
        )
        .order_by(InspectionTask.finished_at.asc(), InspectionTask.id.asc())
        .all()
    )
    run_counts = Counter(t.template_id for t in tasks)
    day_latest: dict = {}
    day_runs = Counter()
    for t in tasks:
        if t.finished_at is None:
            continue
        day = t.finished_at.date()
        day_runs[day] += 1
        # 已按 finished_at 升序，后写入覆盖即为当日最近一次
        day_latest.setdefault(day, {})[t.template_id] = t

    daily: List[dict] = []
    for day in sorted(day_latest):
        latest = list(day_latest[day].values())
        scores = [float(t.overall_score) for t in latest if t.overall_score is not None]
        issues = sum(
            (t.warning_count or 0) + (t.error_count or 0) + (t.critical_count or 0)
            for t in latest
        )
        daily.append({
            "date": day.strftime("%Y-%m-%d"),
            "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
            "total_issues": issues,
            "critical": sum(int(t.critical_count or 0) for t in latest),
            "covered_templates": len(latest),
            "runs": day_runs[day],
        })

    buckets: dict = {}
    for e in daily:
        d = datetime.strptime(e["date"], "%Y-%m-%d").date()
        week_start = (d - timedelta(days=d.weekday())).isoformat()
        buckets.setdefault(week_start, []).append(e)
    weekly: List[dict] = []
    for week_start in sorted(buckets):
        items = buckets[week_start]
        scores = [e["avg_score"] for e in items if e["avg_score"] is not None]
        weekly.append({
            "week_start": week_start,
            "date": week_start,
            "days": len(items),
            "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
            "total_issues": sum(e["total_issues"] for e in items),
            "critical": sum(e["critical"] for e in items),
            "covered_templates": max(e["covered_templates"] for e in items),
            "runs": sum(e["runs"] for e in items),
        })
    return daily, weekly, dict(run_counts)


def _prev_window(period_type: str, start: datetime, end: datetime):
    """上一自然周期窗口：周报取前 7 天、月报取上一自然月，其余保持同长度前置。"""
    if period_type == "weekly":
        return start - timedelta(days=7), start
    if period_type == "monthly":
        first_prev = (start - timedelta(days=1)).replace(
            day=1, hour=0, minute=0, second=0, microsecond=0)
        return first_prev, start
    span = end - start
    return start - span, start


def _sev_value(severity) -> str:
    return severity.value if isinstance(severity, Severity) else str(severity)


def _base_check_name(name: str) -> str:
    """结果 check_name 匹配到监控项后会带「 · 实际项名」后缀；覆盖统计按配置项归并。"""
    return str(name or "").split(" · ", 1)[0].strip()


def _template_task_details(tpl: Optional[InspectionTemplate], task: InspectionTask,
                           results: list[dict]) -> dict:
    """单模板任务的完整覆盖信息：配置/执行主机差集、检查项分布、UNKNOWN 明细。

    全部来自落库快照（模板配置 + 任务结果），不额外访问 Zabbix，保证报告可重放。
    旧任务仅写任务计数、没有结果行时退化为任务计数，不改变既有统计口径。
    """
    checks = getattr(tpl, "checks", None) or []
    enabled_checks = [
        c for c in checks
        if isinstance(c, dict) and c.get("enabled", True) is not False
    ]
    configured_names = [
        str(c.get("name") or c.get("type") or "未命名检查项")
        for c in enabled_checks
    ]
    stats: dict[str, dict] = {
        name: {
            "check": name, "configured": True, "total": 0,
            "healthy": 0, "warning": 0, "error": 0, "critical": 0, "unknown": 0,
        }
        for name in configured_names
    }
    unknown_items: list[dict] = []
    values_by_check: dict[str, set] = {}
    for r in results:
        check = _base_check_name(r.get("check_name", ""))
        if not check:
            continue
        stat = stats.get(check)
        if stat is None:
            stat = stats.setdefault(check, {
                "check": check, "configured": False, "total": 0,
                "healthy": 0, "warning": 0, "error": 0, "critical": 0, "unknown": 0,
            })
        sev = _sev_value(r.get("severity"))
        stat["total"] += 1
        if sev in ("healthy", "warning", "error", "critical", "unknown"):
            stat[sev] += 1
        if sev == "unknown":
            unknown_items.append({
                "host": r.get("host_name") or "",
                "check": check,
                "value": str(r.get("current_value") or ""),
            })
        value = str(r.get("current_value") or "").strip()
        if value:
            values_by_check.setdefault(check, set()).add(value)
    check_stats = list(stats.values())
    for stat in check_stats:
        vals = values_by_check.get(stat["check"], set())
        # 全员健康且所有样本完全同值：常见于采集模板写死/指标断连，标为疑似数据质量。
        if stat["total"] >= 5 and stat["healthy"] == stat["total"] and len(vals) == 1:
            stat["constant_value"] = next(iter(vals))

    host_ids = list(getattr(tpl, "host_ids", None) or [])
    host_names = list(getattr(tpl, "host_names", None) or [])
    expected_hosts = len(host_ids) or int(getattr(tpl, "host_count", 0) or 0) or len(host_names)
    executed_host_ids = {
        int(r["host_id"]) for r in results if r.get("host_id") is not None
    }
    executed_hosts = len(executed_host_ids) if results else int(task.total_hosts or 0)
    skipped_hosts: list[str] = []
    skipped_count = 0
    if host_ids and results:
        name_by_id: dict[int, str] = {}
        if len(host_names) == len(host_ids):
            name_by_id = {
                int(hid): str(name) for hid, name in zip(host_ids, host_names)
            }
        skipped_ids = [int(hid) for hid in host_ids if int(hid) not in executed_host_ids]
        skipped_count = len(skipped_ids)
        skipped_hosts = [name_by_id.get(hid, f"主机#{hid}") for hid in skipped_ids]
    elif expected_hosts and not host_ids:
        skipped_count = max(0, expected_hosts - executed_hosts)

    if results:
        unknown_count = sum(s["unknown"] for s in check_stats)
        healthy_count = sum(s["healthy"] for s in check_stats)
        total_checks = len(results)
    else:
        healthy_count = int(task.healthy_count or 0)
        total_checks = int(task.total_checks or 0)
        known = (
            healthy_count
            + int(task.warning_count or 0)
            + int(task.error_count or 0)
            + int(task.critical_count or 0)
        )
        unknown_count = max(0, total_checks - known)

    unknown_items.sort(key=lambda x: (x["check"], x["host"]))
    return {
        "expected_hosts": expected_hosts,
        "executed_hosts": executed_hosts,
        "skipped_hosts": skipped_hosts,
        "skipped_host_count": skipped_count,
        "configured_checks": len(enabled_checks),
        "total_checks": total_checks,
        "healthy": healthy_count,
        "unknown": unknown_count,
        "check_stats": check_stats,
        "unknown_items": unknown_items,
    }
