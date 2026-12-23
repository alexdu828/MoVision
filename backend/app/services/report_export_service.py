"""周期/计划报告 JSON 快照与导出。

生成报告时把结构化结果写入 DigestReport.report_json；导出优先读取快照，
不在导出时重算。历史报告缺少快照时仅用已落库字段做兼容序列化。
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any

from app.models.models import DigestReport, ReportPlan


def _jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if hasattr(value, "value") and isinstance(getattr(value, "value"), (str, int, float, bool)):
        return value.value
    return value


def _report_meta(digest: DigestReport, plan: ReportPlan | None = None) -> dict:
    target_type = "global" if not digest.plan_id else (
        (plan.target_type if plan else "templates") or "templates")
    return _jsonable({
        "id": digest.id,
        "period_type": digest.period_type,
        "plan_id": digest.plan_id or 0,
        "plan_name": (plan.name if plan else None) or digest.plan_name or "",
        "target_type": target_type,
        "date_start": digest.date_start,
        "date_end": digest.date_end,
        "biz_date": digest.biz_date,
        "status": digest.status or "success",
        "total_reports": digest.total_reports or 0,
        "total_hosts": digest.total_hosts or 0,
        "total_issues": digest.total_issues or 0,
        "overall_avg_score": digest.overall_avg_score,
        "created_at": digest.created_at,
    })


def build_plan_report_json(plan: ReportPlan, digest: DigestReport, snap: dict,
                           top_issues: list[dict], capacity_forecasts: list[dict] | None,
                           anomaly_summary: dict | None, trend_risks: list[dict]) -> dict:
    return _jsonable({
        "version": 1,
        "scope": "plan",
        "report": _report_meta(digest, plan),
        "totals": snap.get("totals") or {},
        "prev_period": snap.get("prev_period"),
        "templates": snap.get("rows") or [],
        "missing_templates": snap.get("missing") or [],
        "daily_series": snap.get("daily_series") or [],
        "weekly_series": snap.get("weekly_series") or [],
        "top_issues": top_issues or [],
        "host_resource_top": snap.get("host_resource_top") or [],
        "capacity_forecasts": capacity_forecasts or [],
        "anomaly_summary": anomaly_summary or {},
        "trend_risks": trend_risks or [],
        "categories": digest.category_json or {},
        "ai_overview": digest.ai_overview or "",
    })


def build_chain_report_json(plan: ReportPlan, digest: DigestReport, data: dict) -> dict:
    return _jsonable({
        "version": 1,
        "scope": "chain",
        "report": _report_meta(digest, plan),
        "chain": {
            "name": data.get("chain").name if data.get("chain") else "",
            "status": data.get("status") or {},
            "totals": data.get("totals") or {},
        },
        "nodes": data.get("node_rows") or [],
        "top_issues": data.get("top_issues") or [],
        "host_resource_top": data.get("host_resource_top") or [],
        "host_details": data.get("host_details") or [],
        "score_results": data.get("score_results") or [],
        "impact": [
            {"chain_name": c.get("chain_name"), "host_names": c.get("host_names") or []}
            for c in data.get("impact") or []
        ],
        "categories": digest.category_json or {},
        "ai_overview": digest.ai_overview or "",
    })


def build_global_report_json(digest: DigestReport, entries: list[dict], trend: list[dict],
                             categories: dict, capacity_forecasts: list[dict],
                             anomaly_summary: dict | None, trend_risks: list[dict],
                             score_dimensions: dict, host_resource_top: list[dict]) -> dict:
    return _jsonable({
        "version": 1,
        "scope": "global",
        "report": _report_meta(digest),
        "daily": entries or [],
        "trend": trend or [],
        "categories": categories or {},
        "capacity_forecasts": capacity_forecasts or [],
        "anomaly_summary": anomaly_summary or {},
        "trend_risks": trend_risks or [],
        "score_dimensions": score_dimensions or {},
        "host_resource_top": host_resource_top or [],
        "ai_overview": digest.ai_overview or "",
    })


def legacy_report_json(digest: DigestReport, plan: ReportPlan | None = None) -> dict:
    """历史报告（无 report_json）兼容序列化：只使用已落库数据，不重算。"""
    return _jsonable({
        "version": 1,
        "scope": "global" if not digest.plan_id else (
            "chain" if plan and (plan.target_type or "templates") == "chain" else "plan"),
        "report": _report_meta(digest, plan),
        "trend": digest.trend_json or [],
        "categories": digest.category_json or {},
        "ai_overview": digest.ai_overview or "",
        "legacy": True,
    })


def report_json_for(digest: DigestReport, plan: ReportPlan | None = None) -> dict:
    if isinstance(digest.report_json, dict) and digest.report_json:
        data = dict(digest.report_json)
        report = dict(data.get("report") or {})
        report.update({
            "id": digest.id,
            "status": digest.status or report.get("status") or "success",
            "created_at": _jsonable(digest.created_at or report.get("created_at")),
        })
        data["report"] = report
        return data
    return legacy_report_json(digest, plan)


def dump_json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, default=str)


_SAFE_NAME = re.compile(r'[\\/:*?"<>|\r\n]+')


def report_export_basename(digest: DigestReport, plan: ReportPlan | None = None) -> str:
    from app.services.digest_service import PERIOD_LABEL, report_end_date
    label = PERIOD_LABEL.get(digest.period_type, digest.period_type or "报告")
    end_day = report_end_date(digest)
    suffix = end_day.strftime("%Y%m%d") if end_day else str(digest.id)
    name = (plan.name if plan else None) or digest.plan_name or ""
    if name:
        return f"{_SAFE_NAME.sub('_', name)}_{label}_{suffix}_{digest.id}"
    return f"综合巡检{label}_{suffix}_{digest.id}"
