"""可用率自监控（P2）：探针记录 + 采集/报告任务成功率统计。"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta

from app.models.models import (
    AvailabilityProbe, CollectionRun, DigestReport, InspectionTask, TaskStatus,
)

logger = logging.getLogger(__name__)


def record_probe(db, target: str, success: bool, latency_ms: int = 0, detail: str = "") -> None:
    db.add(AvailabilityProbe(
        target=str(target or "app")[:100],
        success=bool(success),
        latency_ms=max(0, int(latency_ms or 0)),
        detail=str(detail or "")[:1000] or None,
    ))
    db.commit()


def _rate(success: int, total: int) -> float | None:
    return round(success / total, 4) if total else None


def summarize_availability(db, days: int = 7) -> dict:
    """汇总窗口内探针可用率与巡检/采集/报告任务成功率。"""
    days = max(1, min(int(days or 7), 90))
    since = datetime.now() - timedelta(days=days)

    probes = db.query(AvailabilityProbe).filter(AvailabilityProbe.created_at >= since).all()
    by_target: dict[str, list[AvailabilityProbe]] = {}
    for p in probes:
        by_target.setdefault(p.target, []).append(p)
    probe_stats = {}
    for target, rows in by_target.items():
        ok = sum(1 for r in rows if r.success)
        latest = max(rows, key=lambda r: r.id or 0)
        probe_stats[target] = {
            "total": len(rows),
            "success": ok,
            "failed": len(rows) - ok,
            "availability": _rate(ok, len(rows)),
            "avg_latency_ms": round(sum(r.latency_ms or 0 for r in rows) / len(rows), 2) if rows else 0,
            "last_success": bool(latest.success),
            "last_error": latest.detail if not latest.success else "",
            "last_at": latest.created_at.isoformat(timespec="seconds") if latest.created_at else "",
        }

    tasks = db.query(InspectionTask).filter(InspectionTask.started_at >= since).all()
    task_ok = sum(1 for t in tasks if t.status == TaskStatus.COMPLETED)
    task_failed = sum(1 for t in tasks if t.status == TaskStatus.FAILED)

    runs = db.query(CollectionRun).filter(CollectionRun.started_at >= since).all()
    run_ok = sum(1 for r in runs if r.status == "success")
    run_failed = sum(1 for r in runs if r.status == "failed")

    reports = db.query(DigestReport).filter(DigestReport.created_at >= since).all()
    report_ok = sum(1 for r in reports if r.status == "success")
    report_failed = sum(1 for r in reports if r.status in ("failed", "send_failed"))

    app_probe = probe_stats.get("app") or {}
    app_availability = app_probe.get("availability")
    if app_availability is None:
        # 无应用探针时以巡检/采集/报告综合成功率近似系统可用率
        ok = task_ok + run_ok + report_ok
        total = len(tasks) + len(runs) + len(reports)
        app_availability = _rate(ok, total)

    return {
        "days": days,
        "probes": probe_stats,
        "tasks": {
            "total": len(tasks), "success": task_ok, "failed": task_failed,
            "success_rate": _rate(task_ok, len(tasks)),
        },
        "collections": {
            "total": len(runs), "success": run_ok, "failed": run_failed,
            "success_rate": _rate(run_ok, len(runs)),
        },
        "reports": {
            "total": len(reports), "success": report_ok, "failed": report_failed,
            "success_rate": _rate(report_ok, len(reports)),
        },
        "app_availability": app_availability,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


async def run_availability_probe(db) -> dict:
    """执行一次应用 DB 探针与 Zabbix API 探针并落库。"""
    results = {}
    started = time.perf_counter()
    try:
        from sqlalchemy import text
        db.execute(text("SELECT 1"))
        ok, detail = True, "ok"
    except Exception as exc:
        ok, detail = False, str(exc)[:500]
    latency = int((time.perf_counter() - started) * 1000)
    record_probe(db, "app", ok, latency, detail)
    results["app"] = {"success": ok, "latency_ms": latency, "detail": detail}

    started = time.perf_counter()
    z_ok, z_detail = False, ""
    try:
        from app.routers.auth import get_zabbix_client
        client = await get_zabbix_client()
        async with client:
            await client.call("apiinfo.version", {})
        z_ok, z_detail = True, "ok"
    except Exception as exc:
        z_detail = str(exc)[:500]
    z_latency = int((time.perf_counter() - started) * 1000)
    record_probe(db, "zabbix", z_ok, z_latency, z_detail)
    results["zabbix"] = {"success": z_ok, "latency_ms": z_latency, "detail": z_detail}
    return results
