"""分类巡检聚合器：按领域维度跨计划、跨主机聚合分析。

沿用 HealthScorer 的三维度分类（infra/service/capacity），
与评分体系保持一致，避免引入新的分类维度导致前后端口径分叉。

输出供 digest_service 构造 AI prompt 和落库 category_json。
"""
from collections import defaultdict
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models.models import (
    InspectionTask, InspectionResult, TaskStatus, Severity, ScheduleJob,
)

# 分类维度定义（与 health_scorer.CHECK_DIMENSION_MAP 对齐）
CATEGORY_SPEC: dict[str, dict] = {
    "infra": {
        "label": "基础设施",
        "check_types": {
            "cpu_usage", "cpu_load", "memory_usage", "memory_available",
            "network_in", "network_out", "system_uptime",
        },
    },
    "service": {
        "label": "服务可用性",
        "check_types": {
            "port_check", "service_status", "ping_loss", "ping_response",
            "ssl_expiry", "log_error_count", "custom_item",
        },
    },
    "capacity": {
        "label": "容量风险",
        "check_types": {"disk_usage", "disk_io"},
    },
}

SEV_SCORE = {
    "healthy": 100, "warning": 60, "error": 30, "critical": 0, "unknown": 50,
}


def _sev_str(r: InspectionResult) -> str:
    """安全取 severity 字符串值（兼容枚举对象和纯字符串）。"""
    return r.severity.value if isinstance(r.severity, Severity) else str(r.severity)


def classify_check(check_type: str) -> str:
    """将 check_type 映射到分类 key。"""
    for cat_key, spec in CATEGORY_SPEC.items():
        if check_type in spec["check_types"]:
            return cat_key
    return "service"  # 未知类型归入 service


def aggregate_by_category(
    db: Session,
    date_start: datetime,
    date_end: datetime,
    schedule_job_ids: list[int] | None = None,
    task_ids: list[int] | None = None,
) -> dict[str, dict]:
    """跨计划聚合：按分类维度分析所有巡检结果。

    task_ids：限定只聚合指定巡检任务集（计划报告用，每模板取窗口内最近一次）；
    与 schedule_job_ids 互斥优先。

    Returns:
        {
          "infra": {
            "label": "基础设施",
            "score": 82.5,
            "total_checks": 120,
            "healthy": 105, "warning": 10, "error": 3, "critical": 2,
            "host_stats": [
              {"host": "server-03", "score": 45, "issues": ["CPU 使用率 92%"]},
              ...
            ],
            "top_issues": [
              {"host": "server-03", "check": "CPU 使用率", "value": "92",
               "unit": "%", "severity": "error", "has_anomaly": false},
            ],
          },
          "service": { ... },
          "capacity": { ... },
        }
    """
    # 查询窗口内所有已完成的设备巡检任务（M11：与 _period_entries 同口径——
    # 业务链结果 check_type="app_item" 会按未知类型兜底归入 service 分类，
    # 混入其得分/主机统计将扭曲全局报告分类分析；唯一调用方为全局报告链路）
    q = db.query(InspectionTask).filter(
        InspectionTask.scope == "device",
        InspectionTask.finished_at >= date_start,
        InspectionTask.finished_at <= date_end,
        InspectionTask.status == TaskStatus.COMPLETED,
        InspectionTask.trigger_type != "test",
    )
    if task_ids:
        q = q.filter(InspectionTask.id.in_(task_ids))
    elif schedule_job_ids:
        template_ids = [
            sj.template_id for sj in
            db.query(ScheduleJob).filter(ScheduleJob.id.in_(schedule_job_ids)).all()
        ]
        if template_ids:
            q = q.filter(InspectionTask.template_id.in_(template_ids))
        else:
            return _empty_categories()

    tasks = q.all()
    if not tasks:
        return _empty_categories()

    task_ids = [t.id for t in tasks]
    results = db.query(InspectionResult).filter(
        InspectionResult.task_id.in_(task_ids)
    ).all()

    # 按分类归桶
    buckets: dict[str, list[InspectionResult]] = defaultdict(list)
    for r in results:
        cat = classify_check(r.check_type)
        buckets[cat].append(r)

    # 每个分类独立聚合
    categories: dict[str, dict] = {}
    for cat_key, spec in CATEGORY_SPEC.items():
        items = buckets.get(cat_key, [])
        if not items:
            categories[cat_key] = _empty_category(spec["label"])
        else:
            categories[cat_key] = _aggregate_one(spec["label"], items)

    return categories


def _aggregate_one(label: str, items: list[InspectionResult]) -> dict:
    """对单个分类的所有结果做纵深分析。"""
    total = len(items)
    by_sev: dict[str, int] = defaultdict(int)
    for r in items:
        by_sev[_sev_str(r)] += 1

    score = round(
        sum(SEV_SCORE.get(_sev_str(r), 50) for r in items) / total, 1
    ) if total else 0

    # 按主机聚合
    host_items: dict[str, list[InspectionResult]] = defaultdict(list)
    for r in items:
        host_items[r.host_name].append(r)

    host_stats = []
    for host, h_items in sorted(
        host_items.items(),
        key=lambda x: sum(SEV_SCORE.get(_sev_str(r), 50) for r in x[1]) / len(x[1]),
    ):
        h_score = round(
            sum(SEV_SCORE.get(_sev_str(r), 50) for r in h_items) / len(h_items), 1
        )
        issues = [
            f"{r.check_name} {r.current_value}{r.unit}"
            for r in h_items
            if _sev_str(r) in ("warning", "error", "critical")
        ]
        host_stats.append({
            "host": host,
            "score": h_score,
            "issues": issues[:5],
        })

    # Top 问题（跨主机最突出的异常项）
    unhealthy = [r for r in items if _sev_str(r) in ("warning", "error", "critical")]
    seen: dict[tuple[str, str], InspectionResult] = {}
    for r in sorted(unhealthy, key=lambda x: x.checked_at or datetime.min):
        key = (r.host_name, r.check_name)
        if key not in seen:
            seen[key] = r

    sev_rank = {"critical": 0, "error": 1, "warning": 2}
    top_issues = []
    for (_host, _check), r in sorted(
        seen.items(), key=lambda x: sev_rank.get(_sev_str(x[1]), 3)
    ):
        top_issues.append({
            "host": r.host_name,
            "check": r.check_name,
            "value": r.current_value or "",
            "unit": r.unit or "",
            "severity": _sev_str(r),
            "has_anomaly": r.has_anomaly or False,
            "trend_deviation": r.trend_deviation,
        })

    return {
        "label": label,
        "score": score,
        "total_checks": total,
        "healthy": by_sev.get("healthy", 0),
        "warning": by_sev.get("warning", 0),
        "error": by_sev.get("error", 0),
        "critical": by_sev.get("critical", 0),
        "host_stats": host_stats[:15],
        "top_issues": top_issues[:10],
    }


def _empty_categories() -> dict[str, dict]:
    return {k: _empty_category(v["label"]) for k, v in CATEGORY_SPEC.items()}


def _empty_category(label: str) -> dict:
    return {
        "label": label, "score": 0, "total_checks": 0,
        "healthy": 0, "warning": 0, "error": 0, "critical": 0,
        "host_stats": [], "top_issues": [],
    }
