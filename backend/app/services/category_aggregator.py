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
from app.services.thresholds import format_result_threshold

# 分类维度定义（与 health_scorer.CHECK_DIMENSION_MAP 对齐的五维健康评分）
CATEGORY_SPEC: dict[str, dict] = {
    "availability": {
        "label": "可用性",
        "check_types": {
            "ping_loss", "ping_response", "port_check", "service_status",
            "system_uptime", "ssl_expiry",
        },
    },
    "performance": {
        "label": "性能",
        "check_types": {
            "cpu_usage", "cpu_load", "memory_usage", "disk_io",
            "network_in", "network_out", "log_error_count", "custom_item",
        },
    },
    "capacity": {
        "label": "容量",
        "check_types": {"disk_usage", "memory_available"},
    },
    "hardware": {
        "label": "硬件健康",
        "check_types": {
            "hardware_health", "raid_status", "psu_status", "fan_status",
            "temperature", "smart_status", "bmc_health",
        },
    },
    "alert": {
        "label": "告警状态",
        "check_types": {"alert_status"},
    },
}

# 旧三维报告 category_json 兼容 key（读取/渲染旧报告时保留）
LEGACY_CATEGORY_KEYS = {"infra": "performance", "service": "availability"}

SEV_SCORE = {
    "healthy": 100, "warning": 60, "error": 30, "critical": 0, "unknown": 50,
}


def _sev_str(r: InspectionResult) -> str:
    """安全取 severity 字符串值（兼容枚举对象和纯字符串）。"""
    return r.severity.value if isinstance(r.severity, Severity) else str(r.severity)


def classify_check(check_type: str) -> str:
    """将 check_type 映射到分类 key（未知类型归入 performance）。"""
    for cat_key, spec in CATEGORY_SPEC.items():
        if check_type in spec["check_types"]:
            return cat_key
    return "performance"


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
            "healthy": 105, "warning": 10, "error": 3, "critical": 2, "unknown": 0,
            "host_stats": [
              {"host": "server-03", "score": 45, "issues": ["CPU 使用率 92%"]},
              ...
            ],
            "top_issues": [
              {"host": "server-03", "check": "CPU 使用率", "value": "92",
               "unit": "%", "threshold": "≥ 90%", "severity": "error",
               "has_anomaly": false},
            ],
          },
          "service": { ... },
          "capacity": { ... },
        }
    """
    # 查询窗口内所有已完成的设备巡检任务（M11：与 _period_entries 同口径——
    # 业务链结果 check_type="zabbix_item"/"zabbix_trigger" 不属于设备模板检查项，
    # 混入其得分/主机统计将扭曲全局报告分类分析；唯一调用方为全局报告链路）
    from app.services.report_scope import device_task_conditions
    q = db.query(InspectionTask).filter(
        *device_task_conditions(),
        InspectionTask.finished_at >= date_start,
        InspectionTask.finished_at < date_end,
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


def _issue_key(r: InspectionResult) -> tuple[str, str]:
    """同一主机同一检查项的实例维度（磁盘/网卡等靠 instance 区分）。"""
    return (r.check_name, r.instance or "")


def _issue_text(r: InspectionResult) -> str:
    inst = f"[{r.instance}]" if r.instance else ""
    return f"{r.check_name}{inst} {r.current_value}{r.unit or ''}"


def _issue_ts(r: InspectionResult) -> tuple[datetime, int]:
    return (r.checked_at or datetime.min, r.id or 0)


def _aggregate_one(label: str, items: list[InspectionResult]) -> dict:
    """对单个分类的所有结果做纵深分析。"""
    total = len(items)
    by_sev: dict[str, int] = defaultdict(int)
    for r in items:
        by_sev[_sev_str(r)] += 1

    score = round(
        sum(SEV_SCORE.get(_sev_str(r), 50) for r in items) / total, 1
    ) if total else 0

    sev_rank = {"critical": 0, "error": 1, "warning": 2}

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
        # 同一主机同一检查项只保留最新一次异常，避免跨模板/重跑重复刷屏
        latest: dict[tuple[str, str], InspectionResult] = {}
        for r in sorted(
            (x for x in h_items if _sev_str(x) in ("warning", "error", "critical")),
            key=_issue_ts,
        ):
            latest[_issue_key(r)] = r
        ordered = list(latest.values())
        ordered.sort(key=_issue_ts, reverse=True)
        ordered.sort(key=lambda x: sev_rank.get(_sev_str(x), 3))
        issues = [_issue_text(r) for r in ordered[:5]]
        host_stats.append({
            "host": host,
            "score": h_score,
            "issues": issues,
        })

    # Top 问题（跨主机最突出的异常项；同一实例保留最新状态）
    unhealthy = [r for r in items if _sev_str(r) in ("warning", "error", "critical")]
    seen: dict[tuple[str, str, str], InspectionResult] = {}
    for r in sorted(unhealthy, key=_issue_ts):
        key = (r.host_name, r.check_name, r.instance or "")
        seen[key] = r

    ordered_issues = list(seen.values())
    ordered_issues.sort(key=_issue_ts, reverse=True)
    ordered_issues.sort(key=lambda x: sev_rank.get(_sev_str(x), 3))
    top_issues = []
    for r in ordered_issues:
        top_issues.append({
            "host": r.host_name,
            "check": r.check_name + (f"[{r.instance}]" if r.instance else ""),
            "value": r.current_value or "",
            "unit": r.unit or "",
            "threshold": format_result_threshold(
                r.warning_threshold, r.error_threshold, r.unit, _sev_str(r)),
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
        "unknown": by_sev.get("unknown", 0),
        "host_stats": host_stats[:15],
        "top_issues": top_issues[:10],
    }


def _empty_categories() -> dict[str, dict]:
    return {k: _empty_category(v["label"]) for k, v in CATEGORY_SPEC.items()}


def _empty_category(label: str) -> dict:
    return {
        "label": label, "score": 0, "total_checks": 0,
        "healthy": 0, "warning": 0, "error": 0, "critical": 0, "unknown": 0,
        "host_stats": [], "top_issues": [],
    }
