"""计划报告管线（v1.5.0 P2）。

到点（或手动）为某个「汇总分析计划」生成一份计划报告：
1. 统计窗口：daily=当天 00:00~24:00；weekly/monthly=上一完整自然周期。
2. 每模板取窗口内**最近一次 completed** 巡检任务；没有 → 计入缺失（missing），
   不参与均值、报告红色标注（决策④）。
3. 分类聚合复用 category_aggregator（限定到所选任务集），AI 整体分析复用
   ai_digest.generate_daily_digest_overview（分类分析口径的提示词通用）。
4. 落库为 DigestReport(plan_id=计划ID)，判重 UNIQUE(period_type, biz_date, plan_id)，
   手动触发覆盖重建（与全局综合报告同规则）。
5. 发送：email 用报告 HTML；日报默认附带一份合并明细 Excel（计划级可关），
   附件生成/大小超限失败不阻断汇总邮件并在正文明确提示未附带；
   wechat/dingtalk 发摘要。AI 失败自动降级静态汇总，不阻断发送。

设计文档：docs/汇总分析计划改造方案.md §4.2
"""

import asyncio
import logging
from collections import Counter
from datetime import datetime, time, timedelta
from html import escape
from types import SimpleNamespace
from typing import List, Optional

from sqlalchemy.orm import Session
from app.services import report_style as rst
from app.services.digest_service import report_end_date, report_window_end_date
from app.services.product_info import get_product_name
from app.services.chain_state import (
    SEVERITY_SCORE_BY_STATUS, build_signals, compute_states, sev_str as _sev_str,
)

from app.models.models import (
    DigestReport, InspectionResult, InspectionTask, InspectionTemplate,
    ReportPlan, Severity, TaskStatus,
)

logger = logging.getLogger(__name__)

from app.services.report_style import PERIOD_LABEL
from app.services.thresholds import format_result_threshold
_SEV_ORDER = {Severity.CRITICAL: 0, Severity.ERROR: 1, Severity.WARNING: 2}
MAX_DETAIL_ATTACHMENT_BYTES = 10 * 1024 * 1024


# ─── 窗口与数据采集 ─────────────────────────────────────

def window_for(plan: ReportPlan, now: datetime, period_type: str | None = None):
    """返回 (date_start, date_end, biz_date)。

    v1.11.0 period_type：本次生成针对的周期轨（None = 最高频已选周期，
    见 plan_service.effective_period）；各窗口语义与单选时代一致。

    daily  : 当前自然日 00:00 ~ 24:00，biz_date=发送日（日报使用当天数据）
    weekly : 上一完整自然周（上周一 00:00 ~ 本周一 00:00），biz_date=发送日（M1 与全局轨统一）
    monthly: 上一完整自然月（上月 1 日 00:00 ~ 本月 1 日 00:00），biz_date=发送日（M1）

    v1.6.0 多发送日：计划报告 biz_date 统一取**发送日**（每计划每天至多一份，
    同一周期内多个发送日各出一份周期累计报告，互不判重冲突）。
    注：全局综合报告的 biz_date 仍为既有语义（周/月=周期起始日），不受影响。

    v1.10.1 M2 跨零点：执行时刻 = 发送时刻 - lead 可能落在前一日（如 00:30 发送 /
    lead 60 → 前一日 23:30 执行）。weekly/monthly 以**执行时刻所属周期**为窗口锚点：
    锚点与发送时刻不在同一周期时，窗口 = 该完整周期（周期起点 ~ 周期终点），避免
    “周期之初发送”拿到空窗口；daily 取执行时刻所属自然日（当天）。
    """
    from app.services.plan_service import effective_period
    pt = period_type or effective_period(plan)["type"]
    if pt == "weekly":
        # M1：与全局综合报告统一——固定取上一完整自然周，避免周一发送仅覆盖几小时
        today = now.date()
        this_monday = today - timedelta(days=today.weekday())
        start = datetime.combine(this_monday - timedelta(days=7), time.min)
        end = datetime.combine(this_monday, time.min)
        return start, end, now.date()
    if pt == "monthly":
        # M1：上一完整自然月；biz_date 仍取发送日以维持判重不变式
        first_this = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        start = (first_this - timedelta(days=1)).replace(
            day=1, hour=0, minute=0, second=0, microsecond=0)
        return start, first_this, now.date()
    # daily：当前自然日（实际只包含已执行任务；biz_date 仍取发送日，判重不变式不变）
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1), now.date()



def _latest_tasks(db: Session, tids: List[int], start: datetime, end: datetime):
    """每模板窗口内最近一次 completed 设备任务：{template_id: InspectionTask}。"""
    if not tids:
        return {}
    from app.services.report_scope import device_task_conditions
    tasks = (
        db.query(InspectionTask)
        .filter(
            InspectionTask.template_id.in_(tids),
            *device_task_conditions(),               # 仅设备任务，排除业务链与测试
            InspectionTask.finished_at >= start,
            InspectionTask.finished_at < end,
        )
        .order_by(InspectionTask.finished_at.desc())
        .all()
    )
    latest = {}
    for t in tasks:
        if t.template_id not in latest:
            latest[t.template_id] = t
    return latest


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


def _collect(db: Session, plan: ReportPlan, start: datetime, end: datetime,
             period_type: Optional[str] = None) -> dict:
    """统计快照：模板行 + 缺失清单 + 合计 + 上周期环比 + 周/月趋势。

    period_type 为空时按旧调用语义视为日报（同长度前置窗口）；生成管线传入真实
    周期，以便周报/月报使用自然周期环比与趋势序列。

    模板行同时保留完整覆盖明细：配置/执行主机及跳过名单、检查项覆盖、
    UNKNOWN（缺失/不支持监控项）逐项明细；仅写入已有 JSON 字段，不改表结构。
    """
    pt = period_type or "daily"
    tids = [t for t in (plan.template_ids or []) if isinstance(t, int)]
    templates = {
        t.id: t for t in db.query(InspectionTemplate)
        .filter(InspectionTemplate.id.in_(tids or [-1])).all()
    }
    names = {tid: tpl.name for tid, tpl in templates.items()}
    cur = _latest_tasks(db, tids, start, end)

    prev_start, prev_end = _prev_window(pt, start, end)
    prev = _latest_tasks(db, tids, prev_start, prev_end)

    daily_series, weekly_series, run_counts = (
        _period_series(db, tids, start, end) if pt in ("weekly", "monthly") else ([], [], {})
    )

    # 一次取回本期任务的结果明细：同时供模板覆盖统计、UNKNOWN 明细与主机去重使用。
    cur_task_ids = [t.id for t in cur.values() if t is not None]
    results_by_task: dict[int, list[dict]] = {}
    if cur_task_ids:
        result_rows = (
            db.query(
                InspectionResult.id.label("id"),
                InspectionResult.task_id.label("task_id"),
                InspectionResult.host_id.label("host_id"),
                InspectionResult.host_name.label("host_name"),
                InspectionResult.check_name.label("check_name"),
                InspectionResult.severity.label("severity"),
                InspectionResult.current_value.label("current_value"),
            )
            .filter(InspectionResult.task_id.in_(cur_task_ids))
            .order_by(InspectionResult.task_id.asc(), InspectionResult.id.asc())
            .all()
        )
        for rr in result_rows:
            results_by_task.setdefault(rr.task_id, []).append({
                "id": rr.id,
                "task_id": rr.task_id,
                "host_id": rr.host_id,
                "host_name": rr.host_name,
                "check_name": rr.check_name,
                "severity": rr.severity,
                "current_value": rr.current_value,
            })

    rows, missing = [], []
    for tid in tids:
        t = cur.get(tid)
        if t is None:
            missing.append(names.get(tid, "已删除模板"))
            continue
        issues = (t.warning_count or 0) + (t.error_count or 0) + (t.critical_count or 0)
        p = prev.get(tid)
        delta = None
        if p is not None and t.overall_score is not None and p.overall_score is not None:
            delta = round(float(t.overall_score) - float(p.overall_score), 1)
        details = _template_task_details(
            templates.get(tid), t, results_by_task.get(t.id, []))
        row = {
            "template_id": tid,
            "template_name": names.get(tid, "已删除模板"),
            "task_id": t.id,
            "run_at": t.finished_at.strftime("%m-%d %H:%M") if t.finished_at else "—",
            "score": t.overall_score,
            "delta": delta,
            "hosts": t.total_hosts or 0,
            "issues": issues,
            "warning": t.warning_count or 0,
            "error": t.error_count or 0,
            "critical": t.critical_count or 0,
            "runs": run_counts.get(tid, 1) if pt != "daily" else 1,
        }
        row.update(details)
        rows.append(row)

    scores = [r["score"] for r in rows if r["score"] is not None]
    task_ids = [r["task_id"] for r in rows]
    # 同一主机可能被多个模板覆盖：优先按结果中的 host_id 去重；无结果行时
    # 回退任务快照的 total_hosts（兼容仅写任务计数、未落结果的场景）。
    host_ids: set = set()
    by_task: dict[int, set] = {}
    for tid, items in results_by_task.items():
        ids = {int(r["host_id"]) for r in items if r.get("host_id") is not None}
        if ids:
            by_task[tid] = ids
    no_result_hosts = 0
    for r in rows:
        task_host_ids = by_task.get(r["task_id"])
        if task_host_ids:
            host_ids.update(task_host_ids)
        else:
            no_result_hosts += r["hosts"]

    prev_scores = [float(p.overall_score) for p in prev.values()
                   if p.overall_score is not None]
    prev_issues = sum(
        (p.warning_count or 0) + (p.error_count or 0) + (p.critical_count or 0)
        for p in prev.values()
    )
    prev_period = {
        "covered": len(prev),
        "template_count": len(tids),
        "avg_score": round(sum(prev_scores) / len(prev_scores), 1) if prev_scores else None,
        "total_issues": prev_issues,
    } if prev else None

    return {
        "rows": rows,
        "missing": missing,
        "task_ids": task_ids,
        "totals": {
            "template_count": len(tids),
            "covered": len(rows),
            "total_hosts": len(host_ids) + no_result_hosts,
            "total_issues": sum(r["issues"] for r in rows),
            "unknown": sum(int(r.get("unknown") or 0) for r in rows),
            "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
            "run_count": sum(run_counts.values()) if run_counts else len(rows),
        },
        "prev_period": prev_period,
        "daily_series": daily_series,
        "weekly_series": weekly_series,
        "run_count": sum(run_counts.values()) if run_counts else sum(r["runs"] for r in rows),
    }


def _top_issues(db: Session, task_ids: List[int], limit: int = 15) -> List[dict]:
    if not task_ids:
        return []
    rs = (
        db.query(InspectionResult)
        .filter(
            InspectionResult.task_id.in_(task_ids),
            InspectionResult.severity.in_([Severity.WARNING, Severity.ERROR, Severity.CRITICAL]),
        )
        .all()
    )
    # 多模板覆盖同一主机时去重，保留最严重级别；同级别取最近一次
    best: dict[tuple[str, str, str], InspectionResult] = {}
    for r in rs:
        key = (r.host_name, r.check_name, r.instance or "")
        rank_ts = (-_SEV_ORDER.get(r.severity, 9), r.checked_at or datetime.min, r.id or 0)
        cur = best.get(key)
        if cur is None:
            best[key] = r
            continue
        cur_rank_ts = (-_SEV_ORDER.get(cur.severity, 9), cur.checked_at or datetime.min, cur.id or 0)
        if rank_ts > cur_rank_ts:
            best[key] = r
    picked = list(best.values())
    picked.sort(key=lambda r: (r.checked_at or datetime.min, r.id or 0), reverse=True)
    picked.sort(key=lambda r: _SEV_ORDER.get(r.severity, 9))
    return [{
        "host": r.host_name,
        "check": r.check_name + (f"[{r.instance}]" if r.instance else ""),
        "value": f"{r.current_value}{r.unit or ''}",
        "threshold": format_result_threshold(
            r.warning_threshold, r.error_threshold, r.unit, _sev_str(r.severity)),
        "severity": r.severity.value if isinstance(r.severity, Severity) else str(r.severity),
    } for r in picked[:limit]]


# ─── AI 与降级 ──────────────────────────────────────────

def _plan_ai_input(plan: ReportPlan, snap: dict, categories: dict,
                   start: datetime, end: datetime,
                   period_type: str = "daily",
                   top_issues: Optional[List[dict]] = None,
                   capacity_forecasts: Optional[List[dict]] = None) -> dict:
    """构造周期化的计划报告 AI 输入。

    日报聚焦单日快照/当班异常；周报补充逐日序列与上周对照；月报补充按周走势、
    上月对照与容量预测，供不同视角的 prompt 使用。
    """
    cats = {}
    for key, cat in (categories or {}).items():
        if not cat or cat.get("total_checks", 0) == 0:
            continue
        cats[key] = {
            "label": cat["label"], "score": cat["score"],
            "total_checks": cat["total_checks"],
            "healthy": cat.get("healthy", 0), "warning": cat.get("warning", 0),
            "error": cat.get("error", 0), "critical": cat.get("critical", 0),
            "unknown": cat.get("unknown", 0),
            "worst_hosts": [
                {"host": h["host"], "score": h["score"], "issues": h["issues"]}
                for h in (cat.get("host_stats") or [])[:5]
            ],
            "top_issues": (cat.get("top_issues") or [])[:5],
        }
    totals = dict(snap["totals"])
    totals["report_count"] = snap["totals"]["covered"]
    template_rows = [{
        "template": r["template_name"],
        "score": r["score"],
        "delta": r["delta"],
        "runs": r.get("runs", 1),
        "hosts": r["hosts"],
        "expected_hosts": r.get("expected_hosts", r["hosts"]),
        "skipped_hosts": r.get("skipped_hosts", []),
        "skipped_host_count": r.get("skipped_host_count", len(r.get("skipped_hosts") or [])),
        "configured_checks": r.get("configured_checks", 0),
        "total_checks": r.get("total_checks", 0),
        "healthy": r.get("healthy", 0),
        "issues": r["issues"],
        "warning": r.get("warning", 0),
        "error": r.get("error", 0),
        "critical": r["critical"],
        "unknown": r.get("unknown", 0),
        "check_stats": [
            {k: s.get(k) for k in
             ("check", "configured", "total", "healthy", "warning", "error",
              "critical", "unknown", "constant_value") if k in s}
            for s in (r.get("check_stats") or [])
        ],
    } for r in snap["rows"]]
    unknown_items = []
    for r in snap["rows"]:
        for item in r.get("unknown_items") or []:
            unknown_items.append({
                "template": r["template_name"],
                "host": item.get("host", ""),
                "check": item.get("check", ""),
                "value": item.get("value", ""),
            })
    report_day = report_window_end_date(start, end, period_type)
    return {
        "scope": "plan",
        "plan_name": plan.name,
        "period": period_type,
        "period_label": PERIOD_LABEL.get(period_type, period_type),
        "date": report_day.strftime("%Y-%m-%d") if report_day else "",
        "window": (f"任务「{plan.name}」 {start.strftime('%m-%d %H:%M')} ~ "
                   f"{end.strftime('%m-%d %H:%M')}"),
        "totals": totals,
        "prev_period": snap.get("prev_period"),
        "template_rows": template_rows,
        "daily_series": snap.get("daily_series", []) if period_type == "weekly" else [],
        "weekly_series": snap.get("weekly_series", []) if period_type == "monthly" else [],
        "categories": cats,
        "top_issues": (top_issues or [])[:20],
        "unknown_items": unknown_items[:60],
        "capacity_forecasts": (capacity_forecasts or [])[:20] if period_type == "monthly" else [],
        "missing_templates": snap["missing"],
    }


def _fallback_plan_overview(ai_input: dict, reason: str = "") -> str:
    t = ai_input.get("totals") or {}
    reason_txt = f"（原因：{escape(reason)}）" if reason else ""
    parts = [
        f"<p><strong>AI 分析暂不可用{reason_txt}，以下为静态汇总。</strong></p>",
        f"<p>本期覆盖 {t.get('covered', 0)}/{t.get('template_count', 0)} 个模板，"
        f"主机 {t.get('total_hosts', 0)} 台，问题 {t.get('total_issues', 0)} 个，"
        f"平均得分 {t.get('avg_score') if t.get('avg_score') is not None else '-'}。</p>",
    ]
    if t.get("unknown"):
        parts.append(f"<p style='color:#b28600'>⚠ 未知/缺失监控项：{t.get('unknown')} 项"
                     f"（监控项不存在或不受支持，不计入问题数）</p>")
    skipped = [
        f"{r.get('template')} {r.get('skipped_host_count') or 0} 台"
        for r in ai_input.get("template_rows") if r.get("skipped_host_count")
    ]
    if skipped:
        parts.append(f"<p style='color:#b28600'>⚠ 未纳入本次巡检主机：{escape('；'.join(skipped))}</p>")
    if ai_input.get("missing_templates"):
        parts.append(f"<p style='color:#da1e28'>⚠ 缺失模板（当期无成功巡检）："
                     f"{escape('、'.join(ai_input['missing_templates']))}</p>")
    cats = ai_input.get("categories") or {}
    if cats:
        parts.append("<p><strong>分类概览：</strong></p><ul>")
        for _k, c in cats.items():
            iss = c.get("warning", 0) + c.get("error", 0) + c.get("critical", 0)
            unk = c.get("unknown", 0)
            unk_txt = f"，{unk} 项未知（数据陈旧/无法判定）" if unk else ""
            parts.append(f"<li>{c.get('label','')}：{c.get('score')}分，"
                         f"{c.get('total_checks',0)} 项检查，{iss} 项问题{unk_txt}</li>")
        parts.append("</ul>")
    return "".join(parts)


# ─── 渲染（精简骨架：概览卡 + 模板表 + 异常明细 + AI，无附件）───

def _render_plan_html(plan: ReportPlan, digest: DigestReport, snap: dict,
                      top_issues: List[dict], capacity_forecasts: List[dict] | None = None,
                      system_title: str | None = None) -> str:
    """渲染计划报告 HTML（邮件正文），按周期呈现不同视角。

    - 日报：当班结论 + 分类 + 模板快照 + 异常明细；
    - 周报：增加逐日走势，模板表带执行次数，AI 段为周度复盘；
    - 月报：增加按周走势，AI 段为月度复盘，容量段强调容量规划。
    """
    period = digest.period_type or "daily"
    label = PERIOD_LABEL.get(period, "")
    t = snap["totals"]
    win = (f"{digest.date_start.strftime('%Y-%m-%d %H:%M')} ~ "
           f"{digest.date_end.strftime('%Y-%m-%d %H:%M')}")
    title = f"{plan.name} · 任务{label}"
    meta = f"统计窗口：{win} · 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}"

    def td(text: str, color: str = "", bold: bool = False, mono: bool = False,
           align: str = "left", colspan: int = 0, nowrap: bool = False) -> str:
        """计划报告表格单格：委托 rst.cell（统一内联样式真相源）。"""
        return rst.cell(text, bold=bold, align=align, color=color, mono=mono,
                        colspan=colspan, nowrap=nowrap)

    # 缺失模板警示（红色信息条）
    miss_tr = ""
    if snap["missing"]:
        miss_tr = (
            '<tr><td class="rpt-pad" style="padding:0 24px 12px;">'
            '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
            '<tr><td style="background:#fff1f1;border:1px solid #e0e0e0;'
            'padding:10px 12px;color:#da1e28;font-size:12px;font-weight:600;">'
            f"⚠ 以下模板本期未执行或执行失败：{escape('、'.join(snap['missing']))}</td></tr>"
            "</table></td></tr>"
        )

    critical_count = sum(int(r.get("critical") or 0) for r in snap["rows"])
    row_unknown = sum(int(r.get("unknown") or 0) for r in snap["rows"])
    cat_unknown = sum(
        int(c.get("unknown") or 0)
        for c in (digest.category_json or {}).values()
        if isinstance(c, dict)
    )
    unknown_count = row_unknown or cat_unknown
    kpis = [
        ("平均得分", (f"{t['avg_score']}" if t["avg_score"] is not None else "—"),
         rst.score_color(t["avg_score"])),
        ("模板覆盖", f"{t['covered']}/{t['template_count']}", rst.INK),
        ("主机数", str(t["total_hosts"]), rst.INK),
        ("问题数", str(t["total_issues"]),
         rst.WARN if t["total_issues"] else rst.OK),
        ("未知/缺失", str(unknown_count),
         rst.WARN if unknown_count else rst.OK),
        ("缺失模板", str(len(snap["missing"])),
         rst.DANGER if snap["missing"] else rst.OK),
    ]
    if period in ("weekly", "monthly"):
        kpis.insert(1, ("执行次数", str(snap.get("run_count", t.get("run_count", 0))), rst.INK))

    trend_sec = ""
    empty_trend_html = (
        '<div style="padding:12px 14px;border:1px solid #e0e0e0;background:#ffffff;'
        'font-size:14px;color:#525252;line-height:1.6;">'
        '本期统计窗口内暂无有效巡检数据，无法计算走势。</div>'
    )
    if period == "weekly":
        series = snap.get("daily_series") or []
        trend_body = empty_trend_html
        if series:
            trend_rows = ""
            for e in series:
                score = e.get("avg_score")
                trend_rows += "<tr>" + (
                    td(escape(str(e.get("date", "—"))), mono=True, color=rst.MUTED,
                       nowrap=True)
                    + td("—" if score is None else str(score),
                         color=rst.score_color(score), bold=True, align="right",
                         nowrap=True)
                    + td(str(e.get("total_issues", 0)), align="right", nowrap=True)
                    + td(str(e.get("covered_templates", 0)), align="right", nowrap=True)
                    + td(str(e.get("runs", 0)), align="right", nowrap=True)
                ) + "</tr>"
            svg = rst.trend_svg(series)
            trend_body = (svg + '<div style="margin-top:10px;"></div>' if svg else "")
            trend_body += rst.data_table(
                ["日期", "均分", "问题数", "覆盖模板", "执行次数"], trend_rows)
        trend_sec = rst.section("周内走势（逐日）", trend_body)
    elif period == "monthly":
        series = snap.get("weekly_series") or []
        trend_body = empty_trend_html
        if series:
            trend_rows = ""
            for e in series:
                score = e.get("avg_score")
                trend_rows += "<tr>" + (
                    td(escape(str(e.get("week_start", e.get("date", "—")))), mono=True,
                       color=rst.MUTED, nowrap=True)
                    + td("—" if score is None else str(score),
                         color=rst.score_color(score), bold=True, align="right",
                         nowrap=True)
                    + td(str(e.get("total_issues", 0)), align="right", nowrap=True)
                    + td(str(e.get("days", 0)), align="right", nowrap=True)
                    + td(str(e.get("runs", 0)), align="right", nowrap=True)
                ) + "</tr>"
            svg = rst.trend_svg(series)
            trend_body = (svg + '<div style="margin-top:10px;"></div>' if svg else "")
            trend_body += rst.data_table(
                ["周起始", "均分", "问题数", "有数据天数", "执行次数"], trend_rows)
        trend_sec = rst.section("月度走势（按周）", trend_body)

    # 模板得分表：周/月增加执行次数列；同时展示配置/执行主机、检查项与未知项
    show_runs = period in ("weekly", "monthly")
    rows_html = ""
    for r in snap["rows"]:
        d = r["delta"]
        d_s = "—" if d is None else rst.delta_html(d)
        hosts = int(r.get("hosts") or 0)
        expected_hosts = int(r.get("expected_hosts") or 0)
        skipped_count = int(
            r.get("skipped_host_count") or len(r.get("skipped_hosts") or []) or 0)
        if expected_hosts:
            host_text = f"{hosts} / {expected_hosts}"
            host_color = rst.WARN if skipped_count else ""
        else:
            host_text = str(hosts)
            host_color = ""
        host_html = f"{escape(host_text)}"
        if skipped_count:
            host_html += (
                f'<div style="font-size:12px;color:{rst.WARN};line-height:1.4;">'
                f"跳过 {skipped_count} 台</div>"
            )
        configured_checks = int(r.get("configured_checks") or 0)
        total_checks = int(r.get("total_checks") or 0)
        check_note = ""
        if configured_checks or total_checks:
            check_parts = []
            if configured_checks:
                check_parts.append(f"{configured_checks} 项")
            if total_checks:
                check_parts.append(f"{total_checks} 条")
            check_note = (
                f'<div style="font-size:12px;color:{rst.MUTED};line-height:1.4;">'
                f"{' · '.join(check_parts)}</div>"
            )
        host_html += check_note
        unknown = int(r.get("unknown") or 0)
        if "unknown" in r:
            unknown_html = str(unknown)
            unknown_color = rst.WARN if unknown else ""
        else:
            unknown_html = "—"
            unknown_color = ""
        row_html = (
            td(escape(r["template_name"]), bold=True)
            + td(escape(r["run_at"]), mono=True, color=rst.MUTED, nowrap=True)
            + td(f'{r["score"] if r["score"] is not None else "—"}',
                 color=rst.score_color(r["score"]), bold=True, align="right",
                 nowrap=True)
            + td(d_s, align="right", nowrap=True)
        )
        if show_runs:
            row_html += td(str(r.get("runs", 1)), align="right", nowrap=True)
        row_html += (
            td(host_html, align="right", color=host_color)
            + td(unknown_html, align="right", color=unknown_color, nowrap=True)
            + td(f'{r["warning"]} / {r["error"]} / {r["critical"]}', align="right",
                 nowrap=True)
        )
        rows_html += "<tr>" + row_html + "</tr>"
    for name in snap["missing"]:
        missing_cells = (
            td(f'{escape(name)} <span style="display:inline-block;margin-left:6px;'
               f'padding:1px 8px 2px;border-radius:0;background:#fff1f1;color:#da1e28;'
               f'font-size:12px;font-weight:600;line-height:16px;white-space:nowrap;">缺失</span>',
               bold=True)
            + td("—", color=rst.MUTED)
            + td("—", align="right", color=rst.MUTED)
            + td("—", align="right", color=rst.MUTED)
        )
        if show_runs:
            missing_cells += td("0", align="right", color=rst.MUTED, nowrap=True)
        missing_cells += (
            td("—", align="right", color=rst.MUTED, nowrap=True)
            + td("—", align="right", color=rst.MUTED, nowrap=True)
            + td("—", align="right", color=rst.MUTED, nowrap=True)
        )
        rows_html += "<tr>" + missing_cells + "</tr>"

    # 跳过主机原因提示（模板配置主机与实际执行结果 host_id 差集）
    skipped_parts = []
    for r in snap["rows"]:
        skipped_count = int(
            r.get("skipped_host_count") or len(r.get("skipped_hosts") or []) or 0)
        if skipped_count <= 0:
            continue
        skipped_names = [str(x) for x in (r.get("skipped_hosts") or [])]
        names_txt = f"（{'、'.join(skipped_names)}）" if skipped_names else ""
        skipped_parts.append(f"{r['template_name']} {skipped_count} 台{names_txt}")
    skipped_tr = ""
    if skipped_parts:
        skipped_tr = (
            '<tr><td class="rpt-pad" style="padding:0 24px 12px;">'
            '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
            '<tr><td style="background:#fff8e1;border:1px solid #e0e0e0;'
            'padding:10px 12px;color:#8a6d00;font-size:12px;line-height:1.6;">'
            f"⚠ 以下模板有主机未纳入本期巡检（Zabbix 未监控或引擎跳过）："
            f"{escape('；'.join(skipped_parts))}</td></tr>"
            "</table></td></tr>"
        )

    # 模板检查项覆盖：逐模板逐指标展示检查数/健康/未知/告警错误严重
    check_rows_html = ""
    dq_notes = []
    for r in snap["rows"]:
        for s in r.get("check_stats") or []:
            check_name = str(s.get("check") or "")
            if s.get("configured") is False:
                check_name += "（未配置）"
            check_label = escape(check_name)
            check_rows_html += "<tr>" + (
                td(escape(r["template_name"]), bold=True)
                + td(check_label)
                + td(str(int(s.get("total") or 0)), align="right", nowrap=True)
                + td(str(int(s.get("healthy") or 0)), align="right", nowrap=True)
                + td(str(int(s.get("unknown") or 0)), align="right",
                     color=rst.WARN if int(s.get("unknown") or 0) else "", nowrap=True)
                + td(f'{int(s.get("warning") or 0)} / {int(s.get("error") or 0)} / '
                     f'{int(s.get("critical") or 0)}', align="right", nowrap=True)
            ) + "</tr>"
            if s.get("constant_value") is not None:
                dq_notes.append(
                    f"{r['template_name']} / {check_name}：{int(s.get('total') or 0)} 台均为 "
                    f"{s.get('constant_value')}，疑似监控项取值恒定"
                )
    if check_rows_html:
        coverage_body = rst.data_table(
            ["模板", "检查项", "检查数", "健康", "未知", ("异常", "告/错/严")],
            check_rows_html)
        if dq_notes:
            coverage_body += (
                '<div style="margin-top:10px;padding:10px 12px;background:#fff8e1;'
                'border:1px solid #e0e0e0;font-size:12px;color:#8a6d00;line-height:1.6;">'
                f"⚠ 数据质量提示：{escape('；'.join(dq_notes))}，请核对 Zabbix 监控项采集值。</div>"
            )
    else:
        coverage_body = ""

    # UNKNOWN 明细（监控项不存在/不支持等），不从问题统计中隐去
    unknown_rows_html = ""
    unknown_detail_count = 0
    for r in snap["rows"]:
        for item in r.get("unknown_items") or []:
            unknown_detail_count += 1
            unknown_rows_html += "<tr>" + (
                td(escape(r["template_name"]))
                + td(escape(str(item.get("host") or "")), bold=True)
                + td(escape(str(item.get("check") or "")))
                + td(escape(str(item.get("value") or "")), mono=True, color=rst.MUTED)
            ) + "</tr>"
    if unknown_rows_html:
        unknown_body = (
            f'<div style="margin-bottom:8px;font-size:12px;color:{rst.MUTED};">'
            "监控项不存在/不受支持（Zabbix state=1）或数据无法判定时记为未知，"
            "不计入告警/错误/严重问题数。</div>"
            + rst.data_table(["模板", "主机", "检查项", "当前值 / 原因"], unknown_rows_html)
        )
    elif unknown_count:
        unknown_body = (
            f'<div style="padding:12px 14px;border:1px solid #e0e0e0;background:#ffffff;'
            f'font-size:14px;color:{rst.MUTED};line-height:1.6;">'
            f"本期有 {unknown_count} 项未知，但旧报告快照未落库未知项明细。</div>"
        )
    else:
        unknown_body = ""

    # 异常明细表
    issues_html = ""
    for i in top_issues:
        sev_clr = rst.sev_color(i.get("severity", ""))
        issues_html += "<tr>" + (
            td(f'<b style="color:{sev_clr}">{escape(str(i.get("severity", "")).upper())}</b>',
               nowrap=True)
            + td(escape(i["host"]))
            + td(escape(i["check"]))
            + td(escape(i["value"]), mono=True, color=rst.MUTED, nowrap=True)
            + td(escape(str(i.get("threshold") or "—")), mono=True, color=rst.MUTED,
                 nowrap=True)
        ) + "</tr>"
    if not issues_html:
        issues_html = ("<tr>" + td("本期无告警/错误/严重级别异常 ✅", color=rst.OK, colspan=5)
                       + "</tr>")

    ai_body = digest.ai_overview or (
        '<p style="margin:0;color:#8d8d8d;">本周期暂无可展示的 AI 分析（AI 未启用或生成失败）。</p>'
    )
    # 结论先行：判定条 → 数据质量提示 → AI 摘要 → KPI → 趋势 → 分类 → 容量 → 明细表
    pieces = rst.brand_header(title, meta)
    pieces += rst.verdict_banner(
        t["avg_score"], issues=t["total_issues"],
        missing=len(snap["missing"]), critical=critical_count, unknown=unknown_count,
    )
    ai_title = {"daily": "AI 整体分析", "weekly": "AI 周度复盘",
                "monthly": "AI 月度复盘"}.get(period, "AI 整体分析")
    pieces += miss_tr + skipped_tr
    pieces += rst.section(ai_title, ai_body)
    pieces += rst.kpi_row(kpis)
    pieces += trend_sec
    pieces += rst.category_section(digest.category_json or {})
    pieces += rst.capacity_section(capacity_forecasts or [])
    table_headers = ["模板", "最近执行", "得分", "环比"]
    if show_runs:
        table_headers.append("执行次数")
    table_headers += [("主机", "执行/配置"), "未知", ("异常", "告/错/严")]
    table_title = {"daily": "模板得分", "weekly": "模板周度表现",
                   "monthly": "模板月度表现"}.get(period, "模板得分")
    pieces += rst.section(table_title, rst.data_table(table_headers, rows_html))
    if coverage_body:
        pieces += rst.section("模板检查项覆盖", coverage_body)
    if unknown_body:
        unknown_title = "未知/缺失监控项明细"
        if unknown_detail_count:
            unknown_title += f"（{unknown_detail_count} 项）"
        pieces += rst.section(unknown_title, unknown_body)
    pieces += rst.section("异常明细（Top" + (f" {len(top_issues)}" if top_issues else " 无") + "）",
                          rst.data_table(["级别", "主机", "检查项", "当前值", "阈值"], issues_html))

    footer_note = ("本报告由 Zabbix 智能巡检平台自动生成 · "
                   f"{escape(plan.name)} 计划{label}。")
    head = rst.email_head(title)
    return head + rst.body_open() + pieces + rst.body_close(
        footer_note, system_title=system_title or get_product_name())


# ─── 发送 ───────────────────────────────────────────────

async def _send_plan_report(db: Session, plan: ReportPlan, digest: DigestReport,
                            snap: dict) -> tuple[List[str], List[str]]:
    """按 plan.notify_method 多渠道发送；email=HTML 正文，IM=文本摘要。

    返回 (触达描述, 失败原因)——评审 M3：失败原因交调用方做状态标记与告警，
    不再只 log 后静默。未配置渠道属有意"仅生成不发送"，不计失败。
    """
    from app.services.notify_service import NotifyService
    channels = [c.strip() for c in (plan.notify_method or "").split(",") if c.strip()]
    if not channels:
        logger.info(f"[plan] 计划 {plan.id} 未配置通知渠道，仅生成不发送")
        return [], []
    label = PERIOD_LABEL.get(digest.period_type, "")
    t = snap["totals"]
    sent: List[str] = []
    failed: List[str] = []
    if "email" in channels:
        to_list = [x.strip() for x in (plan.notify_target or "").split(",") if x.strip()]
        if not to_list:
            failed.append("email: 未配置收件人")
        elif await _send_plan_email(db, plan, digest, label):
            sent += [f"email:{x}" for x in to_list]
        else:
            failed.append("email: SMTP 未配置或投递失败（详见后端日志）")
    im_text = (f"> **任务**: {plan.name}\n\n"
               f"> **平均得分**: {t['avg_score'] if t['avg_score'] is not None else '—'}/100\n\n"
               f"> **模板覆盖**: {t['covered']}/{t['template_count']}\n\n"
               f"> **主机**: {t['total_hosts']} | **问题**: {t['total_issues']}\n\n"
               + (f"> ⚠️ **缺失模板**: {', '.join(snap['missing'])}\n\n" if snap["missing"] else "")
               + f"> **窗口**: {digest.date_start:%m-%d %H:%M} ~ {digest.date_end:%m-%d %H:%M}")
    notify = NotifyService()
    for ch in channels:
        if ch not in ("wechat", "dingtalk"):
            continue
        try:
            if ch == "wechat":
                ok = await notify.send_wechat(f"📋 任务{label}: {plan.name}", im_text)
            else:
                ok = await notify.send_dingtalk(f"📋 任务{label}: {plan.name}", im_text)
            if ok:
                sent.append(f"{ch}:ok")
            else:
                failed.append(f"{ch}: 发送失败或未配置 Webhook")
        except Exception as e:
            logger.error(f"[plan] 渠道 {ch} 发送异常: {e}")
            failed.append(f"{ch}: {e}")
    return sent, failed


async def _alert_plan_send_failure(plan: ReportPlan, digest: DigestReport,
                                   failed: List[str]) -> None:
    """评审 M3：投递失败告警——按计划自身渠道发一行提醒（IM 渠道不依赖 SMTP，
    email 故障时仍可触达）；全部渠道不可用时 logger.error 兜底，绝不静默。"""
    from app.services.notify_service import NotifyService
    label = PERIOD_LABEL.get(digest.period_type, digest.period_type)
    title = f"📮 投递失败: {plan.name}·任务{label}"
    report_day = report_end_date(digest)
    content = (f"> **任务**: {plan.name}\n\n"
               f"> **报告**: {report_day:%Y-%m-%d} 期次\n\n" if report_day else
               f"> **任务**: {plan.name}\n\n")
    content += (f"> **时间**: {datetime.now():%Y-%m-%d %H:%M}\n\n"
                f"> **失败**: {'；'.join(failed)[:200]}")
    channels = [c.strip() for c in (plan.notify_method or "").split(",") if c.strip()]
    results = await NotifyService().send_delivery_failure(
        title, content, channels, plan.notify_target or "")
    if not any(results.values()):
        logger.error(f"[plan] 计划报告投递失败且提醒未送达（渠道不可用）: "
                     f"{plan.name} id={digest.id} {failed}")


def _chain_resend_data(plan: ReportPlan, digest: DigestReport) -> dict:
    """用已落库节点快照重建业务链补发摘要所需的展示数据。"""
    rows = digest.trend_json if isinstance(digest.trend_json, list) else []
    rows = [r for r in rows if isinstance(r, dict)]
    rank = {"healthy": 0, "warning": 1, "error": 2, "critical": 3}
    known = [r for r in rows if r.get("status") in rank]
    worst = (
        max(
            known,
            key=lambda r: (
                rank[r["status"]],
                -(r.get("score") if isinstance(r.get("score"), (int, float)) else 101),
            ),
        )
        if known else None
    )
    st = worst["status"] if worst else "unknown"
    blame_path = list(worst.get("blame_path") or []) if worst else []
    return {
        "chain": SimpleNamespace(name=digest.plan_name or plan.name),
        "status": {"status": st, "score": digest.overall_avg_score,
                   "blame_path": blame_path},
        "totals": {
            "node_count": len(rows),
            "total_hosts": digest.total_hosts or 0,
            "total_issues": digest.total_issues or 0,
        },
        "node_rows": rows,
        "impact": [],
        "task": None,
    }


async def resend_failed_plan_report(db: Session, plan: ReportPlan,
                                    digest: DigestReport) -> tuple[List[str], List[str]]:
    """补发单份 send_failed 计划报告，成功回写触达快照与状态，返回 (sent, failed)。

    只补发通知、不重新生成内容——report_html 已落库，补发保持原期数据；
    使用当前渠道配置（收件人改对后，补发即发到新收件人）；仍失败保持
    send_failed 且不重复告警（原始失败已按 M3① 告警过，防止刷屏）。
    chain 计划按业务链节点快照重建 IM 摘要，邮件正文仍为原落库 HTML。
    """
    is_chain = getattr(plan, "target_type", "templates") == "chain"
    if is_chain:
        sent, failed = await _send_chain_plan_report(
            db, plan, digest, _chain_resend_data(plan, digest))
    else:
        snap = {
            "totals": {
                "avg_score": digest.overall_avg_score,
                "covered": digest.total_reports or 0,
                "template_count": len(plan.template_ids or []),
                "total_hosts": digest.total_hosts or 0,
                "total_issues": digest.total_issues or 0,
            },
            "missing": [],           # 原期缺失清单未持久化，补发摘要不含
            "task_ids": [],
            "rows": digest.trend_json or [],
        }
        sent, failed = await _send_plan_report(db, plan, digest, snap)
    if sent:
        digest.notify_snapshot = sent
        digest.status = "success"
        logger.warning("[plan] 计划 %s 期 %s 补发成功（原 send_failed）: %s",
                       plan.name, digest.biz_date, sent)
        db.commit()
    else:
        logger.warning("[plan] 计划 %s 期 %s 补发仍失败，保持 send_failed: %s",
                       plan.name, digest.biz_date, failed)
    return sent, failed


async def _resend_failed_reports(db: Session, plan: ReportPlan) -> None:
    """评审 M3② 方案1：计划下次触发时补发全部历史 send_failed 期（按业务日期升序）。"""
    failed_rows = (
        db.query(DigestReport)
        .filter(DigestReport.plan_id == plan.id,
                DigestReport.status == "send_failed")
        .order_by(DigestReport.biz_date.asc())
        .all()
    )
    for digest in failed_rows:
        await resend_failed_plan_report(db, plan, digest)


def _append_email_notice(body: str, text: str) -> str:
    """在报告邮件正文末尾插入可见提示（附件未附带的显式告知）。"""
    block = (
        '<div style="margin:16px 24px;padding:10px 12px;border:1px solid #e0e0e0;'
        'background:#fff8e1;color:#8a6d00;font-size:12px;line-height:1.6;">'
        f"⚠ {escape(text)}</div>"
    )
    idx = body.lower().rfind("</body>")
    if idx >= 0:
        return body[:idx] + block + body[idx:]
    return body + block


def _deliver_plan_email(subject: str, body: str, sys_title: str, host: str,
                        port: int, from_addr: str, user: str, password: str,
                        to_list: List[str], tls_off: bool,
                        attachments: Optional[list[tuple[str, bytes, str]]] = None) -> None:
    """计划报告邮件的 CSS 内联 + SMTP 投递（纯网络/CPU 工作，线程池执行）。
    委托 services.mailer 统一实现；异常向上抛给 async 调用方统一记日志返回
    False，不影响报告落库。"""
    from app.services import mailer
    mailer.deliver_html(subject, body, to_list, host, port, from_addr, user,
                        password, tls_off, from_name=sys_title,
                        attachments=attachments)


async def _send_plan_email(db: Session, plan: ReportPlan, digest: DigestReport, label: str) -> bool:
    """发送计划报告邮件。配置读取在主协程内完成（毫秒级）；CSS 内联与 SMTP
    投递在 asyncio.to_thread 中执行——SMTP 黑洞/慢链路时不再阻塞单 worker
    事件循环（其余页面请求保持响应）。"""
    from app.models.models import SystemSetting

    def sget(key, default=""):
        """读取 SystemSetting 键值（缺省空串）；敏感键自动解密。"""
        from app.services.secret_box import decrypt_setting
        row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
        return decrypt_setting(key, row.value) if row and row.value else default

    host, user, password = sget("smtp_host"), sget("smtp_user"), sget("smtp_password")
    from_addr = sget("smtp_from") or user
    if not host or not from_addr:
        logger.warning("[plan] SMTP 未配置（缺少服务器或发件人），计划报告邮件跳过")
        return False
    port = int(sget("smtp_port", "587") or 587)
    login_user = user or from_addr
    to_list = [x.strip() for x in (plan.notify_target or "").split(",") if x.strip()]
    sys_title = sget("system_title", "Zabbix Patrol")
    tls_off = sget("smtp_tls_mode", "required").strip().lower() == "off"
    report_day = report_end_date(digest)
    subject = (f"[{sys_title}] {plan.name} · 任务{label}"
               f"（{report_day:%Y-%m-%d}）") if report_day else f"[{sys_title}] {plan.name} · 任务{label}"
    body = digest.report_html or ""
    attachments: list[tuple[str, bytes, str]] = []
    attach_enabled = getattr(plan, "attach_detail_excel", True)
    if digest.period_type == "daily" and (
        True if attach_enabled is None else bool(attach_enabled)
    ):
        from app.services.report_detail_export_service import (
            DetailExportUnavailable, XLSX_MEDIA_TYPE,
            build_digest_detail_workbook, digest_detail_filename,
        )
        notice = ""
        try:
            payload = build_digest_detail_workbook(db, digest)
            if len(payload) > MAX_DETAIL_ATTACHMENT_BYTES:
                mb = len(payload) / (1024 * 1024)
                limit_mb = MAX_DETAIL_ATTACHMENT_BYTES // (1024 * 1024)
                logger.warning(
                    "[plan] 明细 Excel 过大未附带: plan=%s digest=%s size=%.2fMB limit=%sMB",
                    plan.id, digest.id, mb, limit_mb)
                notice = (
                    f"明细 Excel 未附带：文件大小 {mb:.1f} MB 超过邮件附件上限 "
                    f"{limit_mb} MB，请在报告详情页按需导出。"
                )
            else:
                attachments.append((
                    digest_detail_filename(digest), payload, XLSX_MEDIA_TYPE,
                ))
        except DetailExportUnavailable as e:
            logger.warning(
                "[plan] 报告无明细数据，未附带 Excel: plan=%s digest=%s %s",
                plan.id, digest.id, e)
            notice = (
                "明细 Excel 未附带：该报告没有可导出的巡检结果数据，"
                "请在报告详情页查看。"
            )
        except Exception:
            logger.exception(
                "[plan] 明细 Excel 生成失败，改为仅发送汇总邮件: plan=%s digest=%s",
                plan.id, digest.id)
            notice = "明细 Excel 未附带：生成失败，请在报告详情页按需导出。"
        if notice:
            body = _append_email_notice(body, notice)
    try:
        await asyncio.to_thread(
            _deliver_plan_email, subject, body, sys_title,
            host, port, from_addr, login_user, password, to_list, tls_off,
            attachments,
        )
        logger.info(f"[plan] 计划报告邮件已发送: {plan.name} -> {len(to_list)} 人")
        return True
    except Exception as e:
        logger.error(f"[plan] 计划报告邮件发送失败: {e}")
        return False


# ─── 主入口 ─────────────────────────────────────────────

async def generate_plan_report(db: Session, plan: ReportPlan,
                               now: Optional[datetime] = None,
                               manual: bool = False,
                               period_type: Optional[str] = None) -> Optional[DigestReport]:
    """生成并发送一份任务报告（指定周期轨）。返回 DigestReport；判重命中且非手动时返回 None。

    v1.11.0 period_type：目标周期（daily/weekly/monthly）；None = 最高频已选周期。
    多周期任务每轨独立判重（UNIQUE(period_type, biz_date, plan_id) 天然支持多轨并存）。
    """
    now = now or datetime.now()
    if not period_type:
        from app.services.plan_service import normalize_periods
        _pts = normalize_periods(plan)
        period_type = _pts[0]["type"] if _pts else "daily"
    if not manual:
        # 评审 M3② 方案1：下次触发时补发历史 send_failed 期（复用全局轨自愈语义）
        await _resend_failed_reports(db, plan)
    start, end, biz = window_for(plan, now, period_type)

    existing = db.query(DigestReport).filter(
        DigestReport.period_type == period_type,
        DigestReport.biz_date == biz,
        DigestReport.plan_id == plan.id,
    ).first()
    if existing and not manual:
        logger.info(f"[plan] 计划 {plan.name} {biz} 报告已存在，跳过")
        return None
    is_chain = getattr(plan, "target_type", "templates") == "chain"
    if existing and manual and not is_chain:
        db.delete(existing)
        db.flush()

    if is_chain:
        # 业务链需先现场巡检成功才覆盖旧报告；巡检失败时保留原报告不丢数据
        return await _generate_chain_plan_report(db, plan, now, start, end, biz, manual,
                                                 period_type, existing)

    snap = _collect(db, plan, start, end, period_type)
    task_ids = snap["task_ids"]
    if not task_ids:
        # 全缺失：仍生成并发送（决策：不静默），AI 跳过（无数据）
        categories = {}
        top_issues = []
    else:
        from app.services.category_aggregator import aggregate_by_category
        try:
            categories = aggregate_by_category(db, start, end, task_ids=task_ids)
        except Exception as e:
            logger.warning(f"[plan] 分类聚合失败（已降级）: {e}")
            categories = {}
        top_issues = _top_issues(db, task_ids)

    # 容量预测：月报 AI 需要容量视角，提前从窗口内结果提取（inspector 已落 detail.capacity_forecast）
    from app.services.capacity_forecast import forecast_from_results
    _cap_results = db.query(InspectionResult).filter(
        InspectionResult.task_id.in_(snap["task_ids"] or [-1])).all() if snap["task_ids"] else []
    capacity_forecasts = forecast_from_results(_cap_results)

    from app.services.ai import digest as ai_digest
    ai_input = _plan_ai_input(plan, snap, categories, start, end,
                              period_type=period_type, top_issues=top_issues,
                              capacity_forecasts=capacity_forecasts)
    setattr(db, "_ai_degrade_reason", "")
    ai_overview = await ai_digest.generate_daily_digest_overview(
        db, ai_input, period_type=period_type) if (categories or task_ids) else None
    if not ai_overview:
        ai_overview = _fallback_plan_overview(ai_input, getattr(db, "_ai_degrade_reason", ""))

    digest = DigestReport(
        period_type=period_type,
        plan_id=plan.id,
        plan_name=plan.name,
        date_start=start, date_end=end, biz_date=biz,
        child_ids=[],
        total_reports=snap["totals"]["covered"],
        total_hosts=snap["totals"]["total_hosts"],
        total_issues=snap["totals"]["total_issues"],
        overall_avg_score=snap["totals"]["avg_score"],
        trend_json=snap["rows"],              # 计划报告：模板行快照
        ai_overview=ai_overview,
        status="success",
        category_json=categories or None,
    )
    digest.report_html = _render_plan_html(plan, digest, snap, top_issues,
                                           capacity_forecasts,
                                           system_title=get_product_name(db))
    # 先落库后发送；提交撞唯一键（同计划同周期并发触发）→ 幂等返回既有行，不再重复发送
    from sqlalchemy.exc import IntegrityError
    db.add(digest)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        dup = db.query(DigestReport).filter(
            DigestReport.period_type == period_type,
            DigestReport.biz_date == biz,
            DigestReport.plan_id == plan.id,
        ).first()
        if dup is not None:
            logger.warning("[plan] 计划 %s %s 并发重复（已有 id=%s），按幂等成功返回",
                           plan.name, biz, dup.id)
            return dup
        raise
    db.refresh(digest)

    sent, failed = await _send_plan_report(db, plan, digest, snap)
    digest.notify_snapshot = sent
    if failed and not sent:
        # 评审 M3：全部渠道失败 = 该期实际丢失，如实标记，页面不再显示假 success
        digest.status = "send_failed"
    db.commit()
    if failed:
        await _alert_plan_send_failure(plan, digest, failed)
    logger.info(f"[plan] 计划报告完成: {plan.name} {biz} score={digest.overall_avg_score} "
                f"covered={digest.total_reports}/{len(plan.template_ids or [])} sent={len(sent)}"
                + (f" failed={len(failed)}渠道" if failed else ""))
    return digest


# ─── 业务链计划报告（P2）─────────────────────────────────

_STATUS_LABEL = {"healthy": "正常", "warning": "告警", "error": "错误",
                 "critical": "严重", "unknown": "未知"}
# 状态文字色（warning 用正文色：黄字白底不可读；警示语义由判定条左竖条承载）
_STATUS_COLOR = {"healthy": rst.OK, "warning": rst.TEXT, "error": rst.DANGER,
                 "critical": rst.DANGER, "unknown": rst.FAINT}

def _chain_report_data(db: Session, chain, task, now: datetime) -> dict:
    """链信号 → 传播引擎现算：链状态 + 每节点状态 + 影响面（共享主机的其他链）。"""
    from app.models.models import BizChain, BizNode, BizEdge

    nodes = db.query(BizNode).filter(BizNode.chain_id == chain.id).order_by(BizNode.id).all()
    edges = db.query(BizEdge).filter(BizEdge.chain_id == chain.id).all()
    results = db.query(InspectionResult).filter(InspectionResult.task_id == task.id).all()
    by_node: dict[int, list] = {}
    for r in results:
        if r.node_id is not None:
            by_node.setdefault(r.node_id, []).append(r)

    from app.services.biz_group import (
        group_worst, is_group_node,
    )

    signals = build_signals(nodes, live_signals=None, node_results_by_node=by_node)
    edge_dicts = [{"source_id": e.source_id, "target_id": e.target_id, "strength": e.strength,
                   "item_links": e.item_links or []} for e in edges]
    status, states = compute_states(nodes, edge_dicts, signals, chain.root_node_ids or [])

    # 影响面：按群组展开实际主机后，绑定相同主机/相同群组的其他业务链
    expanded_host_ids: set[int] = set()
    expanded_host_names: dict[int, str] = {}
    group_host_map: dict[int, dict[int, str]] = {}
    group_ids: set[int] = set()
    for n in nodes:
        rs = by_node.get(n.id, [])
        if is_group_node(n):
            if n.host_group_id is not None:
                group_ids.add(int(n.host_group_id))
            gmap = group_host_map.setdefault(int(n.host_group_id), {}) if n.host_group_id is not None else {}
            for r in rs:
                if r.host_id is None:
                    continue
                expanded_host_ids.add(r.host_id)
                expanded_host_names.setdefault(r.host_id, r.host_name or f"主机 #{r.host_id}")
                gmap[r.host_id] = r.host_name or f"主机 #{r.host_id}"
        elif n.host_id is not None:
            expanded_host_ids.add(n.host_id)
            expanded_host_names.setdefault(n.host_id, n.host_name or f"主机 #{n.host_id}")

    impact = []
    other_nodes = []
    if expanded_host_ids:
        other_nodes.extend(
            db.query(BizNode)
            .filter(BizNode.host_id.in_(expanded_host_ids), BizNode.chain_id != chain.id,
                    (BizNode.target_type == "host") | (BizNode.target_type.is_(None)))
            .all()
        )
    if group_ids:
        other_nodes.extend(
            db.query(BizNode)
            .filter(BizNode.host_group_id.in_(group_ids), BizNode.chain_id != chain.id,
                    BizNode.target_type == "host_group")
            .all()
        )
    if other_nodes:
        chain_names = {c.id: c.name for c in db.query(BizChain).filter(
            BizChain.id.in_({n.chain_id for n in other_nodes})).all()}
        agg: dict[int, dict] = {}
        for n in other_nodes:
            bucket = agg.setdefault(n.chain_id, {"host_ids": set(), "host_names": set()})
            if is_group_node(n):
                gmap = group_host_map.get(int(n.host_group_id), {}) if n.host_group_id is not None else {}
                if gmap:
                    bucket["host_ids"].update(gmap.keys())
                    bucket["host_names"].update(gmap.values())
                elif n.host_group_name:
                    bucket["host_names"].add(n.host_group_name)
            elif n.host_id is not None:
                bucket["host_ids"].add(n.host_id)
                bucket["host_names"].add(n.host_name or expanded_host_names.get(n.host_id, ""))
        impact = [{
            "chain_id": cid,
            "chain_name": chain_names.get(cid, "已删除业务链"),
            "host_ids": sorted(bucket["host_ids"]),
            "host_names": sorted(x for x in bucket["host_names"] if x),
        } for cid, bucket in agg.items()]

    node_rows = []
    host_details = []
    group_results = []
    for n in nodes:
        st = states[n.id]
        rs = by_node.get(n.id, [])
        issues = sum(1 for r in rs if r.severity in
                     (Severity.WARNING, Severity.ERROR, Severity.CRITICAL))
        is_group = is_group_node(n)
        group_name = n.host_group_name or (f"主机群组 #{n.host_group_id}" if n.host_group_id else "主机群组")
        host_display = group_name if is_group else (n.host_name or "")
        host_count = st.group_host_count if is_group else (1 if n.host_id is not None else 0)
        abnormal_hosts = list(st.group_abnormal_hosts or []) if is_group else []
        unknown_hosts = list(st.group_unknown_hosts or []) if is_group else []
        node_rows.append({
            "node_id": n.id, "name": n.name,
            "target_type": n.target_type or "host",
            "host_id": n.host_id, "host_name": n.host_name or "",
            "host_group_id": n.host_group_id,
            "host_group_name": n.host_group_name or "",
            "host_display": host_display,
            "host_count": host_count,
            "abnormal_hosts": abnormal_hosts,
            "unknown_hosts": unknown_hosts,
            "status": st.final, "base": st.base, "score": st.score,
            "checks": len(rs), "issues": issues, "blame_path": list(st.blame_path),
        })
        if is_group:
            by_host: dict[int, list] = {}
            for r in rs:
                if r.host_id is None:
                    continue
                by_host.setdefault(r.host_id, []).append(r)
                group_results.append({
                    "node_id": n.id, "node_name": n.name,
                    "host_id": r.host_id, "host_name": r.host_name or f"主机 #{r.host_id}",
                    "check_type": r.check_type,
                    "check": r.check_name + (f"[{r.instance}]" if r.instance else ""),
                    "value": f"{r.current_value}{r.unit or ''}",
                    "threshold": format_result_threshold(
                        r.warning_threshold, r.error_threshold, r.unit, _sev_str(r.severity)),
                    "severity": _sev_str(r.severity),
                })
            for hid, host_rows in by_host.items():
                hname = host_rows[0].host_name or f"主机 #{hid}"
                hsev = group_worst([_sev_str(r.severity) for r in host_rows])
                host_details.append({
                    "node_id": n.id, "node_name": n.name,
                    "host_id": hid, "host_name": hname,
                    "status": hsev,
                    "checks": len(host_rows),
                    "issues": sum(1 for r in host_rows if r.severity in
                                  (Severity.WARNING, Severity.ERROR, Severity.CRITICAL)),
                })
    host_details.sort(key=lambda x: (x["node_id"], x["host_name"]))
    group_results.sort(key=lambda x: (x["node_id"], x["host_name"], x["check_type"], x["check"]))
    top_issues = []
    bad = [r for r in results if r.severity in
           (Severity.WARNING, Severity.ERROR, Severity.CRITICAL)]
    bad.sort(key=lambda r: _SEV_ORDER.get(r.severity, 9))
    for r in bad[:15]:
        top_issues.append({
            "host": r.host_name,
            "check": r.check_name + (f"[{r.instance}]" if r.instance else ""),
            "value": f"{r.current_value}{r.unit or ''}",
            "threshold": format_result_threshold(
                r.warning_threshold, r.error_threshold, r.unit, _sev_str(r.severity)),
            "severity": _sev_str(r.severity),
        })
    return {
        "chain": chain, "task": task, "status": status, "states": states,
        "node_rows": node_rows, "impact": impact, "top_issues": top_issues,
        "host_details": host_details, "group_results": group_results,
        "totals": {
            "node_count": len(nodes),
            "total_hosts": len({r.host_id for r in results}),
            "total_checks": len(results),
            "total_issues": len(bad),
            "warning": sum(1 for r in results if r.severity == Severity.WARNING),
            "error": sum(1 for r in results if r.severity == Severity.ERROR),
            "critical": sum(1 for r in results if r.severity == Severity.CRITICAL),
        },
    }


def _chain_status_banner(status: dict) -> str:
    """链状态判定条（结论先行）：Carbon 通知样式（3px 语义左竖条 + Gray 10 底）。"""
    st = status.get("status", "unknown")
    color = {"healthy": rst.OK, "warning": rst.WARN,
             "error": rst.DANGER, "critical": rst.DANGER}.get(st, rst.FAINT)
    score = status.get("score")
    note = f"服务分 {score}" if score is not None else "无可用服务分"
    return (
        '<tr><td class="rpt-pad" style="padding:14px 24px 12px;">'
        '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
        '<tr>'
        f'<td width="3" bgcolor="{color}" style="background:{color};font-size:0;'
        f'line-height:0;">&nbsp;</td>'
        '<td style="background:#f4f4f4;padding:14px 18px;">'
        f'<span style="font-size:14px;font-weight:600;color:#161616;">'
        f'链状态：{_STATUS_LABEL.get(st, st)}</span>'
        f'<span style="font-size:14px;color:#525252;margin-left:8px;">{escape(note)}</span>'
        '</td>'
        '</tr></table></td></tr>'
    )


def _render_chain_plan_html(plan: ReportPlan, digest: DigestReport, data: dict,
                            system_title: str | None = None) -> str:
    """业务链计划报告 HTML：判定条 + AI + KPI + 节点明细 + 根因路径 + 影响面 + 异常明细。"""
    chain = data["chain"]
    t = data["totals"]
    status = data["status"]
    label = PERIOD_LABEL.get(digest.period_type, "")
    win = (f"{digest.date_start.strftime('%Y-%m-%d %H:%M')} ~ "
           f"{digest.date_end.strftime('%Y-%m-%d %H:%M')}")
    title = f"{plan.name} · 业务链{label}"
    task = data.get("task")
    snap_at = (getattr(task, "finished_at", None) or getattr(task, "started_at", None)
               or getattr(task, "created_at", None))
    snap_txt = snap_at.strftime('%Y-%m-%d %H:%M') if snap_at else "—"
    meta = (f"业务链：{chain.name} · 统计窗口：{win} · "
            f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')} · "
            f"数据源：业务巡检（执行时间 {snap_txt}）")

    def td(text, color="", bold=False, mono=False, align="left", colspan=0, nowrap=False):
        return rst.cell(text, bold=bold, align=align, color=color, mono=mono,
                        colspan=colspan, nowrap=nowrap)

    kpis = [
        ("服务分", f"{status['score']}" if status.get("score") is not None else "—",
         rst.score_color(status.get("score"))),
        ("节点数", str(t["node_count"]), rst.INK),
        ("主机数", str(t["total_hosts"]), rst.INK),
        ("检查项", str(t["total_checks"]), rst.INK),
        ("问题数", str(t["total_issues"]), rst.WARN if t["total_issues"] else rst.OK),
    ]

    # 节点明细表
    node_names = {r["node_id"]: r["name"] for r in data["node_rows"]}
    rows_html = ""
    for r in data["node_rows"]:
        clr = _STATUS_COLOR.get(r["status"], rst.FAINT)
        host_label = r.get("host_display") or r.get("host_name") or "—"
        if r.get("target_type") == "host_group":
            extra = []
            if r.get("host_count") is not None:
                extra.append(f'{r["host_count"]} 台主机')
            abnormal = r.get("abnormal_hosts") or []
            unknown_hosts = r.get("unknown_hosts") or []
            if abnormal:
                extra.append("异常：" + "、".join(abnormal))
            if unknown_hosts:
                extra.append("未知：" + "、".join(unknown_hosts))
            if extra:
                host_label = f"{host_label}（{'；'.join(extra)}）"
        rows_html += "<tr>" + (
            td(escape(r["name"]), bold=True)
            + td(escape(host_label), color=rst.MUTED)
            + td(f'<b style="color:{clr}">{_STATUS_LABEL.get(r["status"], r["status"])}</b>',
               nowrap=True)
            + td(f'{r["score"] if r["score"] is not None else "—"}',
                 color=rst.score_color(r["score"]), align="right", nowrap=True)
            + td(str(r["checks"]), align="right", nowrap=True)
            + td(str(r["issues"]), align="right",
                 color=rst.DANGER if r["issues"] else rst.OK, nowrap=True)
        ) + "</tr>"
    if not rows_html:
        rows_html = "<tr>" + td("业务链暂无节点", color=rst.MUTED, colspan=6) + "</tr>"

    # 根因路径：仅故障态渲染（健康/未知链的 blame_path 为自身，无传导可言）
    path = status.get("blame_path") or []
    if path and status.get("status") in ("warning", "error", "critical"):
        names = " → ".join(escape(node_names.get(i, "未知节点")) for i in path)
        root_id = status.get("blame_node_id")
        root_name = escape(node_names.get(root_id, "未知节点"))
        blame_body = (
            f'<div style="font-size:13px;">根因节点：<b style="color:{rst.DANGER}">{root_name}</b></div>'
            f'<div style="margin-top:6px;font-size:12px;color:{rst.MUTED};">传导路径：{names}</div>'
        )
    else:
        blame_body = f'<div style="color:{rst.OK}">本期无故障传导，各节点状态正常 ✅</div>'

    # 影响面：共享主机的其他业务链
    impact_html = ""
    for c in data["impact"]:
        host_names = c.get("host_names") or []
        impact_html += "<tr>" + (
            td(escape(c["chain_name"]), bold=True)
            + td(escape("、".join(host_names) if host_names else "—"), color=rst.MUTED)
        ) + "</tr>"
    if not impact_html:
        impact_html = "<tr>" + td("无其他业务链共享本链主机", color=rst.OK, colspan=2) + "</tr>"

    # 异常明细
    issues_html = ""
    for i in data["top_issues"]:
        sev_clr = rst.sev_color(i.get("severity", ""))
        issues_html += "<tr>" + (
            td(f'<b style="color:{sev_clr}">{escape(str(i.get("severity", "")).upper())}</b>',
               nowrap=True)
            + td(escape(i["host"]))
            + td(escape(i["check"]))
            + td(escape(i["value"]), mono=True, color=rst.MUTED, nowrap=True)
            + td(escape(str(i.get("threshold") or "—")), mono=True, color=rst.MUTED,
                 nowrap=True)
        ) + "</tr>"
    if not issues_html:
        issues_html = "<tr>" + td("本期无告警/错误/严重级别异常 ✅", color=rst.OK, colspan=5) + "</tr>"

    ai_body = digest.ai_overview or (
        '<p style="margin:0;color:#8d8d8d;">本周期暂无可展示的 AI 分析（AI 未启用或生成失败）。</p>'
    )
    pieces = rst.brand_header(title, meta)
    pieces += _chain_status_banner(status)
    snapshot_note = (
        '<div style="font-size:12px;line-height:1.7;color:#525252;">'
        f'本报告为 <b>{escape(snap_txt)}</b> 业务巡检快照；'
        '业务画布展示 Zabbix 实时触发器状态，'
        '可能随之后变化，不回写本报告。</div>'
    )
    pieces += rst.section("数据口径", snapshot_note)
    pieces += rst.section("AI 整体分析", ai_body)
    pieces += rst.kpi_row(kpis)
    pieces += rst.section("节点明细", rst.data_table(
        ["节点", "主机", "状态", "节点分", "检查项", "问题数"], rows_html))
    pieces += rst.section("根因路径", blame_body)

    # 群组主机汇总（每台主机一行）
    host_details_html = ""
    for h in data.get("host_details") or []:
        hclr = _STATUS_COLOR.get(h["status"], rst.FAINT)
        host_details_html += "<tr>" + (
            td(escape(h["node_name"]), bold=True)
            + td(escape(h["host_name"]), color=rst.MUTED)
            + td(f'<b style="color:{hclr}">{_STATUS_LABEL.get(h["status"], h["status"])}</b>', nowrap=True)
            + td(str(h["checks"]), align="right", nowrap=True)
            + td(str(h["issues"]), align="right",
                 color=rst.DANGER if h["issues"] else rst.OK, nowrap=True)
        ) + "</tr>"
    if host_details_html:
        pieces += rst.section("群组主机明细", rst.data_table(
            ["节点", "主机", "状态", "检查项", "问题数"], host_details_html))

    # 群组主机逐项巡检结果（每台主机展开）
    group_results_html = ""
    for r in data.get("group_results") or []:
        sev_clr = rst.sev_color(r.get("severity", ""))
        group_results_html += "<tr>" + (
            td(escape(r["node_name"]), bold=True)
            + td(escape(r["host_name"]))
            + td(escape(r["check"]))
            + td(escape(r["value"]), mono=True, color=rst.MUTED, nowrap=True)
            + td(escape(str(r.get("threshold") or "—")), mono=True, color=rst.MUTED, nowrap=True)
            + td(f'<b style="color:{sev_clr}">{escape(str(r.get("severity", "")).upper())}</b>', nowrap=True)
        ) + "</tr>"
    if group_results_html:
        pieces += rst.section("群组主机巡检结果", rst.data_table(
            ["节点", "主机", "检查项", "当前值", "阈值", "级别"], group_results_html))

    pieces += rst.section("影响面（共享主机的其他业务链）", rst.data_table(
        ["业务链", "共享主机"], impact_html))
    pieces += rst.section("异常明细（Top" + (f" {len(data['top_issues'])}" if data["top_issues"] else " 无") + "）",
                          rst.data_table(["级别", "主机", "检查项", "当前值", "阈值"], issues_html))

    footer_note = ("本报告由 Zabbix 智能巡检平台自动生成 · "
                   f"{escape(plan.name)} 业务链{label}（{escape(chain.name)}）。")
    head = rst.email_head(title)
    return head + rst.body_open() + pieces + rst.body_close(
        footer_note, system_title=system_title or get_product_name())


def _chain_fallback_overview(data: dict, reason: str = "") -> str:
    """AI 不可用时的静态降级：链状态 + 节点概览 + 根因 + 影响面。"""
    t = data["totals"]
    status = data["status"]
    st = status.get("status", "unknown")
    score = status.get("score")
    reason_txt = f"（原因：{escape(reason)}）" if reason else ""
    parts = [
        f"<p><strong>AI 分析暂不可用{reason_txt}，以下为静态汇总。</strong></p>",
        f"<p>业务链「{escape(data['chain'].name)}」当前状态：{_STATUS_LABEL.get(st, st)}，"
        f"服务分 {score if score is not None else '—'}；"
        f"节点 {t['node_count']} 个，主机 {t['total_hosts']} 台，"
        f"检查 {t['total_checks']} 项，问题 {t['total_issues']} 个。</p>",
    ]
    path = status.get("blame_path") or []
    if path and st in ("warning", "error", "critical"):
        names = {r["node_id"]: r["name"] for r in data["node_rows"]}
        parts.append("<p>根因路径：" + escape(" → ".join(names.get(i, "未知节点") for i in path)) + "</p>")
    if data["impact"]:
        parts.append("<p>影响面：" + escape("、".join(c["chain_name"] for c in data["impact"]))
                     + "（共享主机，需同步关注）</p>")
    return "".join(parts)


async def _generate_chain_plan_report(db: Session, plan: ReportPlan, now: datetime,
                                      start: datetime, end: datetime, biz,
                                      manual: bool, period_type: str,
                                      existing: Optional[DigestReport] = None) -> Optional[DigestReport]:
    """chain 计划分支：到点/手动均现场执行业务巡检再出报告（同一发送 job，无独立执行 job）。

    报告是生成时刻的业务巡检快照，不复用窗口内旧任务：保证与业务画布在当前时点
    使用同一份业务巡检结果；之后画布实时变化不回流本报告（报告内标注快照口径）。
    链已删除时跳过（不静默崩溃）。
    """
    from app.models.models import BizChain
    from app.services.biz_inspection_service import run_business_inspection

    chain = db.query(BizChain).filter(BizChain.id == plan.chain_id).first() if plan.chain_id else None
    if chain is None:
        logger.error(f"[plan] 计划 {plan.name} 关联业务链 {plan.chain_id} 不存在，报告跳过")
        from app.services.scheduler_service import notify_plan_failure
        await notify_plan_failure(
            plan.id, f"{plan.name} 业务链报告",
            "关联的业务链不存在或已删除")
        return None

    task = await run_business_inspection(
        db, chain, trigger_type="manual" if manual else "scheduled",
        plan_id=plan.id)
    if task.status == TaskStatus.FAILED:
        # 巡检失败已由 run_business_inspection -> _alert_biz_failure 发出失败提醒；
        # 此处直接短路，绝不生成 status=success 的报告掩盖失败，也不重复提醒。
        logger.error(f"[plan] 计划 {plan.name} 业务链巡检任务 #{task.id} 失败，报告跳过: "
                     f"{task.error_message or task.status}")
        return None
    if existing is not None:
        db.delete(existing)
        db.flush()

    data = _chain_report_data(db, chain, task, now)
    status = data["status"]
    t = data["totals"]

    from app.services.ai import digest as ai_digest
    report_day = report_window_end_date(start, end, period_type)
    ai_input = {
        "scope": "chain",
        "period": period_type,
        "period_label": PERIOD_LABEL.get(period_type, period_type),
        "date": report_day.strftime("%Y-%m-%d") if report_day else "",
        "window": (f"业务链「{chain.name}」 {start.strftime('%m-%d %H:%M')} ~ "
                   f"{end.strftime('%m-%d %H:%M')}"),
        "chain": {
            "name": chain.name, "status": status.get("status"), "score": status.get("score"),
            "blame_path": status.get("blame_path"),
            "nodes": [{k: r.get(k) for k in (
                "name", "status", "score", "checks", "issues", "target_type",
                "host_group_name", "host_count", "abnormal_hosts")} for r in data["node_rows"]],
            "impact": [{"chain_name": c["chain_name"], "host_names": c["host_names"]}
                       for c in data["impact"]],
        },
        "totals": t,
        "top_issues": data["top_issues"],
    }
    setattr(db, "_ai_degrade_reason", "")
    ai_overview = await ai_digest.generate_daily_digest_overview(db, ai_input) if t["total_checks"] else None
    if not ai_overview:
        reason = getattr(db, "_ai_degrade_reason", "") or ("" if t["total_checks"] else "本期无检查数据")
        ai_overview = _chain_fallback_overview(data, reason)

    digest = DigestReport(
        period_type=period_type,
        plan_id=plan.id,
        plan_name=plan.name,
        date_start=start, date_end=end, biz_date=biz,
        child_ids=[],
        total_reports=1,
        total_hosts=t["total_hosts"],
        total_issues=t["total_issues"],
        overall_avg_score=status.get("score"),
        trend_json=data["node_rows"],          # 业务报告：节点状态快照
        detail_task_id=task.id if task is not None else None,
        ai_overview=ai_overview,
        status="success",
        category_json=None,
    )
    digest.report_html = _render_chain_plan_html(
        plan, digest, data, system_title=get_product_name(db))
    from sqlalchemy.exc import IntegrityError
    db.add(digest)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        dup = db.query(DigestReport).filter(
            DigestReport.period_type == period_type,
            DigestReport.biz_date == biz,
            DigestReport.plan_id == plan.id,
        ).first()
        if dup is not None:
            logger.warning("[plan] 计划 %s %s 并发重复（已有 id=%s），按幂等成功返回",
                           plan.name, biz, dup.id)
            return dup
        raise
    db.refresh(digest)

    sent, failed = await _send_chain_plan_report(db, plan, digest, data)
    digest.notify_snapshot = sent
    if failed and not sent:
        # 评审 M3：全部渠道失败 = 该期实际丢失，如实标记（与计划轨同口径）
        digest.status = "send_failed"
    db.commit()
    if failed:
        await _alert_plan_send_failure(plan, digest, failed)
    logger.info(f"[plan] 业务链计划报告完成: {plan.name} {biz} status={status.get('status')} "
                f"score={status.get('score')} sent={len(sent)}"
                + (f" failed={len(failed)}渠道" if failed else ""))
    return digest


async def _send_chain_plan_report(db: Session, plan: ReportPlan, digest: DigestReport,
                                  data: dict) -> tuple[List[str], List[str]]:
    """业务链计划报告多渠道发送：email=HTML 正文，IM=链状态文本摘要。

    返回 (触达描述, 失败原因)——评审 M3，与 _send_plan_report 同口径。
    """
    from app.services.notify_service import NotifyService
    channels = [c.strip() for c in (plan.notify_method or "").split(",") if c.strip()]
    if not channels:
        logger.info(f"[plan] 计划 {plan.id} 未配置通知渠道，仅生成不发送")
        return [], []
    label = PERIOD_LABEL.get(digest.period_type, "")
    status = data["status"]
    t = data["totals"]
    st = status.get("status", "unknown")
    sent: List[str] = []
    failed: List[str] = []
    if "email" in channels:
        to_list = [x.strip() for x in (plan.notify_target or "").split(",") if x.strip()]
        if not to_list:
            failed.append("email: 未配置收件人")
        elif await _send_plan_email(db, plan, digest, label):
            sent += [f"email:{x}" for x in to_list]
        else:
            failed.append("email: SMTP 未配置或投递失败（详见后端日志）")
    names = {r["node_id"]: r["name"] for r in data["node_rows"]}
    path_txt = (" → ".join(names.get(i, "未知节点") for i in (status.get("blame_path") or []))
                if st in ("warning", "error", "critical") else "")
    task = data.get("task")
    snap_at = (getattr(task, "finished_at", None) or getattr(task, "started_at", None)
               or getattr(task, "created_at", None))
    snap_txt = snap_at.strftime('%Y-%m-%d %H:%M') if snap_at else "—"
    im_text = (f"> **业务链**: {data['chain'].name}\n\n"
               f"> **链状态**: {_STATUS_LABEL.get(st, st)}\n\n"
               f"> **服务分**: {status.get('score') if status.get('score') is not None else '—'}/100\n\n"
               f"> **节点**: {t['node_count']} | **主机**: {t['total_hosts']} | **问题**: {t['total_issues']}\n\n"
               + (f"> **根因路径**: {path_txt}\n\n" if path_txt else "")
               + (f"> ⚠️ **影响面**: {', '.join(c['chain_name'] for c in data['impact'])}\n\n"
                  if data["impact"] else "")
               + f"> **窗口**: {digest.date_start:%m-%d %H:%M} ~ {digest.date_end:%m-%d %H:%M}\n\n"
               + f"> **数据口径**: 业务巡检快照（{snap_txt}）；"
                 "画布为实时触发器状态，可能随之后变化")
    notify = NotifyService()
    for ch in channels:
        if ch not in ("wechat", "dingtalk"):
            continue
        try:
            if ch == "wechat":
                ok = await notify.send_wechat(f"🔗 业务链{label}: {plan.name}", im_text)
            else:
                ok = await notify.send_dingtalk(f"🔗 业务链{label}: {plan.name}", im_text)
            if ok:
                sent.append(f"{ch}:ok")
            else:
                failed.append(f"{ch}: 发送失败或未配置 Webhook")
        except Exception as e:
            logger.error(f"[plan] 渠道 {ch} 发送异常: {e}")
            failed.append(f"{ch}: {e}")
    return sent, failed
