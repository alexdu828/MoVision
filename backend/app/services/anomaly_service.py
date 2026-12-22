"""六类异常统一模型、跨类去重与 9 维 Top N 排行。

六类异常：
- availability  可用性异常
- performance   性能异常
- capacity      容量异常
- hardware      硬件异常
- alert         告警异常
- data_quality  数据质量异常（陈旧/未知/无数据）
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from typing import Any, Iterable

from app.services.health_scorer import dimension_for

ANOMALY_CATEGORIES = {
    "availability": "可用性异常",
    "performance": "性能异常",
    "capacity": "容量异常",
    "hardware": "硬件异常",
    "alert": "告警异常",
    "data_quality": "数据质量异常",
}

# 9 个 Top N 统计维度
TOP_N_DIMENSIONS = {
    "host": "主机",
    "business_group": "业务组",
    "template": "巡检模板",
    "check_type": "检查类型",
    "severity": "严重级别",
    "category": "异常类别",
    "instance": "实例/监控项",
    "metric": "指标名称",
    "duration": "持续时长",
}

SEVERITY_RANK = {"healthy": 0, "warning": 1, "error": 2, "critical": 3, "unknown": 1}


def _severity_value(sev: Any) -> str:
    return getattr(sev, "value", str(sev or "healthy")).lower()


def classify_anomaly(result: Any) -> str:
    """将单条巡检结果归入六类之一。数据质量异常优先（未知/陈旧）。"""
    sev = _severity_value(getattr(result, "severity", "healthy"))
    detail = getattr(result, "detail", None)
    if sev == "unknown":
        return "data_quality"
    if isinstance(detail, dict) and detail.get("freshness"):
        return "data_quality"
    ctype = getattr(result, "check_type", "") or ""
    dim = dimension_for(ctype)
    if dim == "availability":
        return "availability"
    if dim == "capacity":
        return "capacity"
    if dim == "hardware":
        return "hardware"
    if dim == "alert":
        return "alert"
    return "performance"


def _identity(result: Any) -> tuple:
    host_id = getattr(result, "host_id", None) or getattr(result, "host_name", "")
    item = (
        getattr(result, "item_key", "")
        or getattr(result, "check_name", "")
        or getattr(result, "check_type", "")
    )
    instance = getattr(result, "instance", None) or ""
    return (host_id, item, instance)


def collect_anomalies(results: Iterable[Any], *, include_unknown: bool = True) -> list[dict]:
    """收集异常并按 (主机, 监控项, 实例) 跨类去重；同键保留最高严重级别并合并类别。"""
    merged: dict[tuple, dict] = {}
    for r in results:
        sev = _severity_value(getattr(r, "severity", "healthy"))
        if sev == "healthy":
            continue
        if sev == "unknown" and not include_unknown:
            continue
        category = classify_anomaly(r)
        key = _identity(r)
        item = merged.get(key)
        entry = {
            "host_id": getattr(r, "host_id", None),
            "host_name": getattr(r, "host_name", "") or "",
            "host_ip": getattr(r, "host_ip", "") or "",
            "check_type": getattr(r, "check_type", "") or "",
            "check_name": getattr(r, "check_name", "") or "",
            "item_key": getattr(r, "item_key", "") or "",
            "instance": getattr(r, "instance", None) or "",
            "severity": sev,
            "category": category,
            "categories": [category],
            "value": getattr(r, "current_value", None),
            "raw_value": getattr(r, "raw_value", None),
            "unit": getattr(r, "unit", None) or "",
            "checked_at": getattr(r, "checked_at", None),
            "detail": getattr(r, "detail", None) or {},
            "template_id": getattr(r, "template_id", None),
            "template_name": getattr(r, "template_name", None) or "",
            "business_group": getattr(r, "business_group", None) or "",
        }
        if item is None:
            merged[key] = entry
            continue
        # 合并类别，保留最高严重级别
        for c in entry["categories"]:
            if c not in item["categories"]:
                item["categories"].append(c)
        if SEVERITY_RANK.get(entry["severity"], 0) > SEVERITY_RANK.get(item["severity"], 0):
            item.update({
                "severity": entry["severity"], "category": entry["category"],
                "value": entry["value"], "raw_value": entry["raw_value"],
                "detail": entry["detail"], "checked_at": entry["checked_at"],
            })
    return list(merged.values())


def _duration_bucket(anomaly: dict) -> str:
    checked = anomaly.get("checked_at")
    if isinstance(checked, datetime):
        try:
            hours = max(0, (datetime.now() - checked).total_seconds() / 3600)
        except (TypeError, ValueError, OSError):
            return "未知"
        if hours < 1:
            return "<1h"
        if hours < 24:
            return "1-24h"
        if hours < 24 * 7:
            return "1-7d"
        return ">7d"
    return "未知"


def _dimension_key(anomaly: dict, dimension: str) -> str:
    if dimension == "host":
        return anomaly.get("host_name") or str(anomaly.get("host_id") or "未知主机")
    if dimension == "business_group":
        return anomaly.get("business_group") or "未分组"
    if dimension == "template":
        return anomaly.get("template_name") or "未知模板"
    if dimension == "check_type":
        return anomaly.get("check_type") or "未知"
    if dimension == "severity":
        return anomaly.get("severity") or "unknown"
    if dimension == "category":
        return anomaly.get("category") or "unknown"
    if dimension == "instance":
        return anomaly.get("instance") or anomaly.get("item_key") or "默认"
    if dimension == "metric":
        return anomaly.get("check_name") or anomaly.get("check_type") or "未知"
    if dimension == "duration":
        return _duration_bucket(anomaly)
    return "未知"


def rank_top_n(anomalies: list[dict], dimension: str, top_n: int = 10) -> list[dict]:
    if dimension not in TOP_N_DIMENSIONS:
        raise ValueError(f"未知 Top N 维度: {dimension}")
    counts: Counter[str] = Counter()
    severity: dict[str, Counter] = defaultdict(Counter)
    for a in anomalies:
        key = _dimension_key(a, dimension)
        counts[key] += 1
        severity[key][a.get("severity", "unknown")] += 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:top_n]
    return [
        {
            "name": name,
            "count": count,
            "severity": dict(severity[name]),
            "dimension": dimension,
            "dimension_label": TOP_N_DIMENSIONS[dimension],
        }
        for name, count in ranked
    ]


def build_anomaly_summary(results: Iterable[Any], top_n: int = 10) -> dict:
    """报告/AI/前端共用的异常汇总：六类计数 + 9 维 Top N + 去重后明细。"""
    anomalies = collect_anomalies(results)
    category_counts = {k: 0 for k in ANOMALY_CATEGORIES}
    for a in anomalies:
        category_counts[a["category"]] = category_counts.get(a["category"], 0) + 1
    rankings = {
        dim: rank_top_n(anomalies, dim, top_n=top_n)
        for dim in TOP_N_DIMENSIONS
    }
    return {
        "total": len(anomalies),
        "deduped": len(anomalies),
        "categories": [
            {"key": k, "label": v, "count": category_counts[k]}
            for k, v in ANOMALY_CATEGORIES.items()
        ],
        "rankings": rankings,
        "items": anomalies[:200],
    }
