"""全局综合报告流水线（v1.9.0 起仅周报/月报，plan_id=0；全局日报已下线）。

定位（v1.9.0 决策）：各团队的每日报告由「汇总分析计划」的计划日报承担，
全局再出每日综合日报与计划日报高度同质、信息不增量，予以下线；
管理层保留 周报/月报：直接聚合窗口内全部已完成巡检任务，按自然日生成
逐日统计序列（不再依赖每日全局日报落库），一次 AI 趋势分析后发送。

- weekly/monthly：窗口=上一完整自然周期；逐日序列（每模板当日取最近一次）
  → 汇总 KPI + 上周期环比 → AI 总体分析 + 趋势分析，落库 DigestReport(plan_id=0)。
- 历史 weekly/monthly 的 child_ids（当时的每日日报）仅作存量展示，不再新增。

收件人 = 所有启用汇总分析计划的 email 收件人并集（去重）
         + 系统设置 global_digest_recipients（额外管理层地址，可选）。
旧「逐计划子日报（PeriodicReportTask）」体系已废除，表由迁移 0014 DROP。
"""
from __future__ import annotations

import asyncio
import html as html_mod
from html import escape
import logging
import re
from datetime import date, datetime, time, timedelta
from typing import List, Optional, Tuple

from sqlalchemy import func as sa_func

from app.models.models import (
    DigestReport, InspectionResult, InspectionTask, ReportPlan,
    Severity, TaskStatus,
)
from app.services.ai import digest as ai_digest
from app.services import report_style as rst
from app.services.product_info import get_product_name
from app.services.report_scope import device_task_conditions

logger = logging.getLogger(__name__)

from app.services.report_style import PERIOD_LABEL


def _setting(db, key: str, default: str = "") -> str:
    from app.models.models import SystemSetting
    from app.services.secret_box import decrypt_setting
    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    return decrypt_setting(key, row.value) if row and row.value else default


def _smtp_ready(db) -> bool:
    """SMTP 是否已配置（host + 发件人或用户名）——发送失败自愈重发的前置条件。

    与 NotifyService.send_mail / mailer 口径一致：无认证内网网关允许 user 为空，
    只要配置了 host 与 from_addr（或回退用 user 作为发件人）即可投递。
    """
    return bool(_setting(db, "smtp_host")) and bool(
        _setting(db, "smtp_from") or _setting(db, "smtp_user"))


def _safe_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", (name or "报告").strip()) or "报告"


def _parse_targets(raw: str) -> List[str]:
    return [t.strip() for t in (raw or "").split(",") if t.strip()]


def collect_recipient_sources(db) -> dict:
    """N15：全局综合报告收件人构成（用于设置页/报告预览透明展示）。

    返回实际并集、各启用计划贡献的邮箱、全局补充邮箱及去重后的完整来源。
    """
    plans_out = []
    union: List[str] = []
    for p in db.query(ReportPlan).filter(ReportPlan.enabled == True).all():
        methods = [m.strip() for m in (p.notify_method or "").split(",")]
        if "email" not in methods:
            continue
        emails = _parse_targets(p.notify_target)
        if emails:
            plans_out.append({"plan_id": p.id, "plan_name": p.name, "emails": emails})
        for t in emails:
            if t not in union:
                union.append(t)
    global_addrs = _parse_targets(_setting(db, "global_digest_recipients"))
    for t in global_addrs:
        if t not in union:
            union.append(t)
    sources = []
    for t in union:
        from_plans = [p["plan_name"] for p in plans_out if t in p["emails"]]
        src = [f"计划:{n}" for n in from_plans]
        if t in global_addrs:
            src.append("全局补充")
        sources.append({"email": t, "sources": src})
    return {
        "recipients": union,
        "count": len(union),
        "plans": plans_out,
        "global_supplement": global_addrs,
        "sources": sources,
    }


def _collect_recipients(db) -> List[str]:
    """全局综合报告收件人：启用计划 email 收件人并集 + 系统设置补充地址，去重。"""
    return collect_recipient_sources(db)["recipients"]


def _trend_window(period_type: str, now: datetime) -> Tuple[datetime, datetime]:
    """周报=上一个完整自然周（周一00:00~本周一00:00），月报=上一个完整自然月。"""
    if period_type == "weekly":
        today = now.date()
        this_monday = today - timedelta(days=today.weekday())
        start = datetime.combine(this_monday - timedelta(days=7), time.min)
        end = datetime.combine(this_monday, time.min)
    else:
        first_this = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end = first_this
        prev_last_day = first_this - timedelta(days=1)
        start = prev_last_day.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return start, end


def _avg(values) -> Optional[float]:
    vals = [v for v in values if v is not None]
    return round(sum(vals) / len(vals), 1) if vals else None


# ─── 周期直聚逐日序列（v1.9.0：周/月报直接聚合任务，不再依赖每日全局日报落库） ───


def _period_entries(db, start: datetime, end: datetime) -> List[dict]:
    """窗口内逐日统计序列：直接聚合 InspectionTask，每个「有已完成任务」的自然日一条。

    口径与 v1.8.x「每日全局日报 → 周/月报」逐日项完全一致，升级前后趋势可比：
    - avg_score：当日每模板**最近一次** completed 任务的得分平均；
    - total_issues：当日全部任务的问题结果计数（与旧日报同口径）；
    - total_hosts：当日全部任务结果集去重主机数；
    - total_reports：当日有数据（最近一次可取值）的模板数。

    v1.9.1 实现：不再按自然日逐日循环（月报最多 ~186 次 SQL），改为窗口内
    一次性取任务 + 按日 GROUP BY 两条聚合计数，共 3 次 SQL，语义不变。

    v1.10.1 M11：聚合口径仅设备任务（scope="device"）——业务链任务
    （scope="business"）评分量纲不同（节点 trigger/严重度映射 vs 设备
    40/40/20），混入逐日均值会令全局“综合健康分”失真；任务查询与结果
    join 查询两处同滤。
    """
    rows = (
        db.query(
            InspectionTask.id,
            InspectionTask.template_id,
            InspectionTask.overall_score,
            InspectionTask.finished_at,
        )
        .filter(
            *device_task_conditions(),                 # M11：仅设备任务，排除业务链与测试
            InspectionTask.finished_at >= start,
            InspectionTask.finished_at < end,
        )
        .order_by(InspectionTask.finished_at.desc())
        .all()
    )
    if not rows:
        return []

    # 内存按自然日分组：每模板保留窗口内最近一次（desc 序首见即最新）
    day_latest: dict = {}
    for _task_id, template_id, score, finished_at in rows:
        d = finished_at.date()
        day_latest.setdefault(d, {}).setdefault(template_id, score)

    def _day_key(v):
        """聚合键归一：PG 的 date() 返回 date，SQLite 返回 'YYYY-MM-DD' 字符串。"""
        if isinstance(v, datetime):
            v = v.date()
        if isinstance(v, date):
            return v.isoformat()
        return str(v)[:10]

    def _day_agg(label):
        """按自然日聚合：count(distinct host_id) 或问题行计数（label 决定列）。"""
        col = (sa_func.count(sa_func.distinct(InspectionResult.host_id))
               if label == "hosts"
               else sa_func.count(InspectionResult.id))
        q = (
            db.query(
                sa_func.date(InspectionTask.finished_at).label("d"), col
            )
            .join(InspectionResult, InspectionResult.task_id == InspectionTask.id)
            .filter(
                *device_task_conditions(),         # M11：仅设备任务，排除业务链与测试
                InspectionTask.finished_at >= start,
                InspectionTask.finished_at < end,
            )
        )
        if label == "issues":
            q = q.filter(InspectionResult.severity.in_(
                [Severity.WARNING, Severity.ERROR, Severity.CRITICAL]))
        return {_day_key(r[0]): (int(r[1]) if r[1] is not None else 0)
                for r in q.group_by(sa_func.date(InspectionTask.finished_at)).all()}

    hosts_by_day = _day_agg("hosts")
    issues_by_day = _day_agg("issues")

    entries: List[dict] = []
    for d in sorted(day_latest):
        latest = day_latest[d]
        iso = d.isoformat()
        entries.append({
            "date": d.strftime("%Y-%m-%d"),
            "avg_score": _avg(list(latest.values())),
            "total_issues": issues_by_day.get(iso, 0),
            "total_hosts": hosts_by_day.get(iso, 0),
            "total_reports": len(latest),
        })
    return entries


def _weekly_rollup(entries: List[dict]) -> List[dict]:
    """把逐日序列按自然周聚合，供全局月报看月度走势。"""
    buckets: dict = {}
    for e in entries or []:
        raw = str(e.get("date", ""))
        d = None
        for fmt in ("%Y-%m-%d", "%m-%d"):
            try:
                parsed = datetime.strptime(raw, fmt).date()
                d = parsed if fmt == "%Y-%m-%d" else parsed.replace(year=2026)
                break
            except ValueError:
                continue
        week_key = ((d - timedelta(days=d.weekday())).isoformat()
                    if d is not None else raw)
        buckets.setdefault(week_key, []).append(e)
    out: List[dict] = []
    for week_start in sorted(buckets):
        items = buckets[week_start]
        out.append({
            "week_start": week_start,
            "date": week_start,
            "days": len(items),
            "avg_score": _avg([e.get("avg_score") for e in items]),
            "total_issues": sum(int(e.get("total_issues") or 0) for e in items),
            "total_hosts": max([int(e.get("total_hosts") or 0) for e in items], default=0),
            "total_reports": max([int(e.get("total_reports") or 0) for e in items], default=0),
        })
    return out


def _compact_categories(categories: Optional[dict]) -> dict:
    """压缩分类聚合输入，避免 AI 输入塞入完整主机明细。"""
    out = {}
    for key, cat in (categories or {}).items():
        if not cat or cat.get("total_checks", 0) == 0:
            continue
        out[key] = {
            "label": cat.get("label", key), "score": cat.get("score"),
            "total_checks": cat.get("total_checks", 0),
            "healthy": cat.get("healthy", 0), "warning": cat.get("warning", 0),
            "error": cat.get("error", 0), "critical": cat.get("critical", 0),
            "unknown": cat.get("unknown", 0),
            "worst_hosts": [
                {"host": h.get("host"), "score": h.get("score"), "issues": h.get("issues")}
                for h in (cat.get("host_stats") or [])[:5]
            ],
            "top_issues": (cat.get("top_issues") or [])[:5],
        }
    return out


def _dimension_summary(db, task_ids: list[int]) -> dict:
    """聚合窗口内任务的五维得分（用于全局周/月报与 AI 输入）。"""
    if not task_ids:
        return {}
    labels = {"availability": "可用性", "performance": "性能",
              "capacity": "容量", "hardware": "硬件健康", "alert": "告警状态"}
    buckets: dict[str, list[float]] = {k: [] for k in labels}
    weights: dict[str, float] = {}
    total = 0
    for t in db.query(InspectionTask).filter(InspectionTask.id.in_(task_ids)).all():
        total += 1
        sd = t.score_detail if isinstance(t.score_detail, dict) else {}
        dims = sd.get("dimension_scores") if isinstance(sd.get("dimension_scores"), dict) else {}
        for key, d in dims.items():
            if key not in buckets or not isinstance(d, dict):
                continue
            if not d.get("covered", True) or d.get("score") is None:
                continue
            try:
                buckets[key].append(float(d["score"]))
                if d.get("weight") is not None:
                    weights[key] = float(d["weight"])
            except (TypeError, ValueError):
                continue
    out = {}
    for key, label in labels.items():
        vals = buckets[key]
        out[key] = {
            "label": label, "score": round(sum(vals) / len(vals), 1) if vals else None,
            "weight": weights.get(key), "covered_tasks": len(vals),
            "total_tasks": total,
        }
    return out


def _prev_window(period_type: str, win_start: datetime, win_end: datetime):
    """上一自然周期窗口：月报取上一自然月，周报取前 7 天，避免跨月长度误差。"""
    if period_type == "monthly":
        prev_start = (win_start - timedelta(days=1)).replace(
            day=1, hour=0, minute=0, second=0, microsecond=0)
        return prev_start, win_start
    if period_type == "weekly":
        return win_start - timedelta(days=7), win_start
    span = win_end - win_start
    return win_start - span, win_start


def _trend_ai_input(period_type: str, win_start: datetime, win_end: datetime,
                    entries: List[dict], prev_entries: List[dict],
                    total_hosts: Optional[int] = None,
                    categories: Optional[dict] = None,
                    capacity_forecasts: Optional[List[dict]] = None,
                    anomaly_summary: Optional[dict] = None,
                    trend_risks: Optional[List[dict]] = None,
                    score_dimensions: Optional[dict] = None) -> Tuple[dict, list]:
    """返回 (AI 输入, trend_json 序列)。

    v1.9.0：数据源为逐日直聚统计（_period_entries），不再依赖每日日报及其
    ai_brief；逐日序列仅含数值维度，供趋势 prompt 自行分析。
    周期视角：周报给逐日序列 + 上期对照；月报额外给按周走势和容量预测。
    """
    trend = [dict(e) for e in entries]
    prev_totals = None
    if prev_entries:
        prev_totals = {
            "avg_score": _avg([e["avg_score"] for e in prev_entries]),
            "total_issues": sum(e["total_issues"] for e in prev_entries),
            "days": len(prev_entries),
        }
    label = PERIOD_LABEL.get(period_type, period_type)
    digest_input = {
        "scope": "global",
        "period": period_type,
        "period_label": label,
        "window": f"{win_start.strftime('%Y-%m-%d')} ~ {(win_end - timedelta(days=1)).strftime('%Y-%m-%d')}",
        "totals": {
            "days": len(entries),
            "avg_score": _avg([e["avg_score"] for e in entries]),
            "total_issues": sum(e["total_issues"] for e in entries),
            "total_hosts": (total_hosts if total_hosts is not None
                            else max([e["total_hosts"] for e in entries], default=0)),
        },
        "prev_period": prev_totals,
        "daily_series": trend,
    }
    compact_cats = _compact_categories(categories)
    if compact_cats:
        digest_input["categories"] = compact_cats
    if anomaly_summary:
        digest_input["anomaly_summary"] = anomaly_summary
    if trend_risks:
        digest_input["trend_risks"] = trend_risks[:30]
    if score_dimensions:
        digest_input["score_dimensions"] = score_dimensions
    if period_type == "monthly":
        digest_input["weekly_series"] = _weekly_rollup(trend)
        if capacity_forecasts:
            digest_input["capacity_forecasts"] = capacity_forecasts[:20]
    return digest_input, trend


# ─── 综合报告 HTML 渲染 ──────────────────────────────────────────────


def _fallback_trend_overview(ai_input: dict, reason: str = "") -> str:
    totals = ai_input.get("totals") or {}
    score = totals.get("avg_score")
    reason_txt = f"（原因：{escape(reason)}）" if reason else ""
    return (
        f'<p><strong>AI 分析暂不可用{reason_txt}，以下为静态汇总。</strong></p>'
        f'<p>本期共 {totals.get("days", 0)} 天巡检数据，'
        f'平均得分 {score if score is not None else "-"}，'
        f'累计问题 {totals.get("total_issues", 0)} 个。逐日趋势见下方趋势表。</p>'
    )


def _delta_html(delta) -> str:
    return rst.delta_html(delta)


def report_window_end_date(
    start: datetime | date | None,
    end: datetime | date | None,
    period_type: str | None,
) -> date | None:
    """Report window's last included calendar day from half-open [start, end)."""
    if period_type == "daily":
        anchor = start or end
        if isinstance(anchor, datetime):
            return anchor.date()
        return anchor if isinstance(anchor, date) else None
    if end is not None:
        if isinstance(end, datetime):
            return (end - timedelta(days=1)).date()
        if isinstance(end, date):
            return end - timedelta(days=1)
    if isinstance(start, datetime):
        return start.date()
    return start if isinstance(start, date) else None


def report_end_date(digest: DigestReport) -> date | None:
    return report_window_end_date(
        getattr(digest, "date_start", None),
        getattr(digest, "date_end", None),
        getattr(digest, "period_type", None),
    )


def _window_str(digest: DigestReport) -> str:
    end_day = report_end_date(digest)
    if end_day is None:
        return "—"
    if digest.period_type == "daily" or not digest.date_start:
        return end_day.strftime("%Y-%m-%d")
    return f"{digest.date_start.strftime('%Y-%m-%d')} ~ {end_day.strftime('%Y-%m-%d')}"


def _render_digest_html(digest: DigestReport, ai_input: dict, children_rows: List[dict],
                        capacity_forecasts: List[dict] | None = None,
                        system_title: str | None = None,
                        anomaly_summary: dict | None = None,
                        trend_risks: List[dict] | None = None,
                        score_dimensions: dict | None = None) -> str:
    """渲染统一风格综合报告 HTML（邮件正文 / 网页查看 / 导出共用）。

    结构与配色与「计划报告 / 单次记录」一致：品牌头 + KPI + 数据表 + AI 结论。
    """
    label = PERIOD_LABEL.get(digest.period_type, digest.period_type)
    window_str = _window_str(digest)
    title = f"综合巡检{label}"
    # v1.9.1 口径注明：全局周/月报直聚包含手动/临时巡检（产品决策：包含+注明）
    meta = (f"统计周期：{window_str} · 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}"
            " · 统计含全部已完成巡检（含手动执行）")

    def td(text: str, color: str = "", bold: bool = False, mono: bool = False,
           align: str = "left", width: str = "", nowrap: bool = False) -> str:
        """报告表格单格：委托 rst.cell（统一内联样式真相源）。"""
        return rst.cell(text, width=width, bold=bold, align=align, color=color,
                        mono=mono, nowrap=nowrap)

    # v1.9.0：daily 分支仅存量兜底；新生成只有 weekly/monthly（首卡=统计天数）
    if digest.period_type == "daily":
        cards = [
            ("纳入报告", f"{digest.total_reports or 0} 份", rst.BRAND),
        ]
    else:
        cards = [
            ("统计天数", f"{digest.total_reports or 0} 天", rst.BRAND),
        ]
    cards += [
        ("主机数", f"{digest.total_hosts or 0} 台", rst.INFO),
        ("问题总数", f"{digest.total_issues or 0} 个",
         rst.DANGER if (digest.total_issues or 0) > 0 else rst.OK),
        ("综合均分", (f"{digest.overall_avg_score}"
                     if digest.overall_avg_score is not None else "-"),
         rst.score_color(digest.overall_avg_score)),
    ]

    trend_rows_present = True
    if digest.period_type == "daily":
        headers = ["巡检模板", "最近执行", "均分", "环比", "主机数", "问题数"]
        rows_html = ""
        for c in children_rows:
            score = c.get("avg_score")
            rows_html += "<tr>" + (
                td(html_mod.escape(c.get("name") or "-"), bold=True)
                + td(html_mod.escape(c.get("run_at") or "-"), mono=True, color=rst.MUTED,
                     nowrap=True)
                + td(f'{score if score is not None else "-"}',
                     color=rst.score_color(score), bold=True, align="right", nowrap=True)
                + td(_delta_html(c.get("score_delta")), align="right", nowrap=True)
                + td(str(c.get("total_hosts", 0)), align="right", nowrap=True)
                + td(str(c.get("total_issues", 0)), align="right",
                     color=rst.DANGER if c.get("total_issues") else rst.OK, nowrap=True)
            ) + "</tr>"
        table_title = "各模板统计"
        table_note = "每模板取最近一次巡检结果"
    else:
        is_monthly = digest.period_type == "monthly"
        trend = (_weekly_rollup(digest.trend_json or []) if is_monthly
                 else (digest.trend_json or []))
        trend_rows_present = bool(trend)
        headers = (["周起始", "均分", "问题数", "主机数", "统计天数"]
                   if is_monthly else
                   ["日期", "均分", "问题数", "主机数", "覆盖模板"])
        rows_html = ""
        max_issues = max([t.get("total_issues", 0) for t in trend], default=0) or 1
        for t in trend:
            bar_w = int(round((t.get("total_issues", 0) / max_issues) * 100))
            bar = (
                '<div style="background:#e0e0e0;height:8px;width:100%;max-width:110px;'
                'display:inline-block;vertical-align:middle;margin-left:6px;">'
                f'<div style="background:{rst.DANGER};height:8px;width:{bar_w}%;"></div></div>'
            )
            score = t.get("avg_score")
            first = (t.get("week_start") or t.get("date", "-")) if is_monthly else t.get("date", "-")
            last = t.get("days", 0) if is_monthly else t.get("total_reports", 0)
            rows_html += "<tr>" + (
                td(html_mod.escape(str(first)), mono=True, color=rst.MUTED, nowrap=True)
                + td(f'{score if score is not None else "-"}',
                     color=rst.score_color(score), bold=True, align="right", nowrap=True)
                + td(f'{t.get("total_issues", 0)}' + bar, nowrap=True)
                + td(str(t.get("total_hosts", 0)), align="right", nowrap=True)
                + td(str(last), align="right", nowrap=True)
            ) + "</tr>"
        table_title = "月度走势（按周）" if is_monthly else "逐日趋势"
        table_note = ("按自然周汇总；问题数为周内累计，条状为问题规模占比"
                      if is_monthly else "问题数为当日累计；条状为问题规模占比")

    ai_html = digest.ai_overview or ""
    ai_body = ""
    if digest.period_type != "daily":
        prev = ai_input.get("prev_period")
        if prev:
            cur = digest.overall_avg_score
            if cur is not None and prev.get("avg_score") is not None:
                delta = round(cur - prev["avg_score"], 1)
                ai_body += (
                    f'<p style="font-size:12px;color:{rst.MUTED};margin:0 0 8px;">'
                    f'上期（{prev.get("days", 0)} 天）均分 {prev["avg_score"]}，'
                    f'问题 {prev.get("total_issues", 0)} 个；均分环比 {_delta_html(delta)}。</p>'
                )
    ai_body += ai_html or (
        '<p style="margin:0;color:#8d8d8d;">本周期暂无可展示的 AI 分析（AI 未启用或生成失败）。</p>'
    )

    svg_series = (_weekly_rollup(digest.trend_json or [])
                  if digest.period_type == "monthly" else (digest.trend_json or []))
    svg = rst.trend_svg(svg_series) if digest.period_type != "daily" else ""
    if digest.period_type != "daily" and not trend_rows_present:
        trend_body = (
            '<div style="padding:12px 14px;border:1px solid #e0e0e0;background:#ffffff;'
            'font-size:14px;color:#525252;line-height:1.6;">'
            '本期统计窗口内暂无有效巡检数据，无法计算走势。</div>'
        )
    else:
        trend_body = (svg + '<div style="margin-top:10px;"></div>' if svg else "") + rst.data_table(headers, rows_html)
    trend_sec = rst.section(table_title, trend_body, note=table_note or "")

    # 结论先行：判定条 → AI 摘要 → KPI → 趋势 → 分类分析 → 容量
    critical = sum(
        int(c.get("critical") or 0)
        for c in (digest.category_json or {}).values()
        if isinstance(c, dict)
    )
    unknown = sum(
        int(c.get("unknown") or 0)
        for c in (digest.category_json or {}).values()
        if isinstance(c, dict)
    )
    pieces = rst.brand_header(title, meta)
    pieces += rst.verdict_banner(
        digest.overall_avg_score, issues=digest.total_issues or 0, critical=critical,
        unknown=unknown)
    ai_title = "AI 月度管理复盘" if digest.period_type == "monthly" else "AI 综合分析"
    pieces += rst.section(ai_title, ai_body)
    pieces += rst.kpi_row(cards)
    pieces += trend_sec
    pieces += rst.category_section(digest.category_json or {}, include_top_issues=True)
    if score_dimensions:
        sd_rows = ""
        for key in ("availability", "performance", "capacity", "hardware", "alert"):
            d = score_dimensions.get(key) or {}
            score = d.get("score")
            wt = f"{d.get('weight')}%" if d.get("weight") is not None else "—"
            sd_rows += "<tr>" + (
                td(html_mod.escape(str(d.get("label") or key)), bold=True)
                + td(wt, align="right", nowrap=True)
                + td(f"{score}" if score is not None else "未覆盖", align="right",
                     color=rst.score_color(score) if score is not None else rst.MUTED,
                     nowrap=True)
                + td(f"{d.get('covered_tasks', 0)}/{d.get('total_tasks', 0)}",
                     align="right", nowrap=True)
            ) + "</tr>"
        pieces += rst.section("五维健康评分（窗口均值）",
                              rst.data_table(["维度", "权重", "均分", "覆盖任务"], sd_rows))
    if anomaly_summary:
        from app.services.plan_report_render import _anomaly_body
        anomaly_body = _anomaly_body(anomaly_summary)
        if anomaly_body:
            pieces += rst.section("六类异常与 Top N", anomaly_body)
    if trend_risks:
        from app.services.plan_report_render import _trend_risk_body
        trend_body = _trend_risk_body(trend_risks)
        if trend_body:
            pieces += rst.section("七类趋势风险与预测", trend_body)
    pieces += rst.capacity_section(capacity_forecasts or [])

    footer_note = ("本报告由 Zabbix 智能巡检平台自动生成 · 全局综合报告。"
                   "各团队计划报告由对应计划另行单独发送。")
    head = rst.email_head(title)
    return head + rst.body_open() + pieces + rst.body_close(
        footer_note, system_title=system_title or get_product_name())


# ─── 邮件发送 ────────────────────────────────────────────────────────


def _send_digest_email(db, digest: DigestReport,
                       to_list: List[str]) -> List[str]:
    """发送全局综合报告邮件：正文=报告 HTML，无附件。返回实际收件人。"""
    if not to_list:
        logger.info("[digest] 无邮件收件人，跳过邮件发送")
        return []
    host = _setting(db, "smtp_host")
    user = _setting(db, "smtp_user")
    password = _setting(db, "smtp_password")
    from_addr = _setting(db, "smtp_from") or user
    if not host or not from_addr:
        logger.warning("[digest] SMTP 未配置（缺少服务器或发件人），跳过邮件发送")
        return []
    port = int(_setting(db, "smtp_port", "587") or 587)
    login_user = user or from_addr
    label = PERIOD_LABEL.get(digest.period_type, digest.period_type)
    end_day = report_end_date(digest)
    if digest.period_type == "daily":
        window_str = end_day.strftime("%Y-%m-%d") if end_day else ""
    elif digest.period_type == "weekly" and end_day:
        window_str = f"{digest.date_start.strftime('%m-%d')}~{end_day.strftime('%m-%d')}"
    else:
        window_str = digest.date_start.strftime("%Y-%m")
    sys_title = _setting(db, "system_title", "Zabbix Patrol")
    subject = f"[{sys_title}] 综合巡检{label}（{window_str}）"

    from app.services import mailer
    try:
        mailer.deliver_html(subject, digest.report_html or "", to_list,
                            host, port, from_addr, login_user, password,
                            _setting(db, "smtp_tls_mode", "required").lower() == "off",
                            from_name=sys_title)
        logger.info(f"[digest] 综合{label}邮件发送成功: {len(to_list)} 个收件人")
        return to_list
    except Exception as e:
        logger.error(f"[digest] 邮件发送失败: {e}")
        return []


async def _alert_global_send_failure(digest: DigestReport, to_list: List[str]) -> None:
    """评审 M3：全局报告邮件未送达告警——走系统 IM Webhook（不依赖 SMTP，
    故障场景下仍可触达）；IM 均未配置/失败时 logger.error 兜底，绝不静默。"""
    from app.services.notify_service import NotifyService
    label = PERIOD_LABEL.get(digest.period_type, digest.period_type)
    title = f"📮 投递失败: 全局综合{label}"
    content = (f"> **报告**: 统计周期 {digest.date_start:%m-%d} ~ {digest.date_end:%m-%d}\n\n"
               f"> **收件人**: {len(to_list)} 人未收到\n\n"
               f"> **时间**: {datetime.now():%Y-%m-%d %H:%M}\n\n"
               f"> **原因**: SMTP 未配置或投递异常（详见后端日志）")
    results = await NotifyService().send_delivery_failure(title, content, ["wechat", "dingtalk"])
    if not any(results.values()):
        logger.error(f"[digest] 综合{label}邮件未送达且 IM 提醒不可用: id={digest.id}")


# ─── 主流水线 ────────────────────────────────────────────────────────


async def run_digest_pipeline(db, period_type: str, manual: bool = False) -> Optional[DigestReport]:
    """执行全局综合报告流水线（v1.9.0 起仅周报/月报；全局日报已下线，日报职责由计划轨承担）。

    返回生成的 DigestReport；周期内无已完成巡检任务时返回 None。
    """
    if period_type in ("weekly", "monthly"):
        return await _run_trend(db, period_type, manual)
    raise ValueError(f"不支持的周期类型（全局日报已下线，请使用计划报告）: {period_type}")


async def _run_trend(db, period_type: str, manual: bool) -> Optional[DigestReport]:
    """生成全局周报/月报：窗口内逐日直聚 → AI 趋势分析 → 落库并邮件发送。

    判重：UNIQUE(period_type, biz_date=周期起始日, plan_id=0)；手动触发覆盖重建。
    v1.9.1 时序加固：
    - 先取数、后删除：手动覆盖在窗口无数据时保留既有报告（不再先删后查丢数据）；
    - 先落库后发送：邮件只在行提交成功后发送；提交撞唯一键（并发重复）时按幂等成功
      处理并跳过发送，杜绝"邮件已发但无记录 / 重复邮件"。
    AI 不可用时回退静态汇总；周期内无已完成巡检任务时返回 None（不落库、不发送）。
    """
    from sqlalchemy.exc import IntegrityError
    now = datetime.now()
    win_start, win_end = _trend_window(period_type, now)
    label = PERIOD_LABEL.get(period_type, period_type)
    # 业务日期取周期起始日（上周一 / 上月 1 日），每个周期天然唯一
    biz_date = win_start.date()

    # 逐日直聚统计：窗口内每个「有已完成任务」的自然日一条（不再依赖每日全局日报落库）
    entries = _period_entries(db, win_start, win_end)
    if not entries:
        # 无数据：无论自动/手动都直接返回 None —— 手动时保留既有报告，避免空窗口删除旧报告
        logger.warning("[digest] 周期内无已完成巡检任务，跳过综合%s%s",
                       label, "（保留既有报告）" if manual else "")
        return None

    existing = (
        db.query(DigestReport)
        .filter(
            DigestReport.period_type == period_type,
            DigestReport.biz_date == biz_date,
            DigestReport.plan_id == 0,
        )
        .first()
    )
    if existing:
        if not manual:
            # v1.9.1 发送自愈：上一份报告邮件未送达（notify_snapshot 空）且当前具备
            # 发信条件（SMTP 已配置 + 有收件人）时，自动重建重发；否则跳过。
            if not existing.notify_snapshot and _smtp_ready(db) and _collect_recipients(db):
                logger.warning("[digest] 综合%s上一份邮件未送达（id=%s），自动重建重发",
                               label, existing.id)
            else:
                logger.info("[digest] 综合%s已存在，跳过重复生成", label)
                return existing
        else:
            logger.info("[digest] 手动覆盖重建综合%s（旧行 id=%s）", label, existing.id)
        # 自愈/手动覆盖共用一次删除（旧实现自愈后落入手动分支二次 delete → SAWarning）
        db.delete(existing)
        db.commit()

    # 上一自然周期的逐日统计（环比用；月报按上一自然月，避免长度误差）
    prev_start, prev_end = _prev_window(period_type, win_start, win_end)
    prev_entries = _period_entries(db, prev_start, prev_end)

    # 主机数按窗口内结果集全局去重，而非各日去重数的最大值
    host_count = (
        db.query(sa_func.count(sa_func.distinct(InspectionResult.host_id)))
        .join(InspectionTask, InspectionTask.id == InspectionResult.task_id)
        .filter(
            *device_task_conditions(),
            InspectionTask.finished_at >= win_start,
            InspectionTask.finished_at < win_end,
        )
        .scalar()
        or 0
    )
    if not host_count:
        host_count = max([e["total_hosts"] for e in entries], default=0)

    # 分类聚合（与计划报告同口径，供 AI 输入、邮件/导出分类分析段；失败降级为空不阻断）
    categories = {}
    try:
        from app.services.category_aggregator import aggregate_by_category
        categories = aggregate_by_category(db, win_start, win_end)
    except Exception as e:
        logger.warning(f"[digest] 分类聚合失败（已降级）: {e}")

    # 容量预测：月报 AI 需要容量视角；提前提取供 AI 与管理复盘使用
    from app.services.capacity_forecast import forecast_from_results
    _cap_task_ids = [t.id for t in db.query(InspectionTask.id).filter(
        *device_task_conditions(),
        InspectionTask.finished_at >= win_start,
        InspectionTask.finished_at < win_end).all()]
    _cap_results = db.query(InspectionResult).filter(
        InspectionResult.task_id.in_(_cap_task_ids or [-1])).all() if _cap_task_ids else []
    capacity_forecasts = forecast_from_results(_cap_results)

    from app.services.anomaly_service import build_anomaly_summary
    try:
        anomaly_summary = build_anomaly_summary(_cap_results) if _cap_results else None
    except Exception as e:
        logger.warning(f"[digest] 异常汇总失败（已降级）: {e}")
        anomaly_summary = None
    trend_risks = []
    try:
        from app.models.models import TrendRisk
        if _cap_task_ids:
            trend_risks = [
                {"host_name": r.host_name, "check_name": r.check_name,
                 "trend_type": r.trend_type, "trend_label": r.trend_label,
                 "risk_level": r.risk_level, "current_value": r.current_value,
                 "threshold": r.threshold, "forecast_value": r.forecast_value,
                 "timeleft_days": r.timeleft_days, "source": r.source,
                 "algorithm": r.algorithm, "native_function": r.native_function,
                 "fallback_reason": r.fallback_reason, "confidence": r.confidence,
                 "data_points": r.data_points}
                for r in db.query(TrendRisk).filter(
                    TrendRisk.task_id.in_(_cap_task_ids),
                ).order_by(TrendRisk.detected_at.desc()).limit(50).all()
            ]
    except Exception as e:
        logger.warning(f"[digest] 趋势风险读取失败（已降级）: {e}")
    score_dimensions = _dimension_summary(db, _cap_task_ids)
    from app.services.host_resource_top import build_host_resource_top
    host_resource_top = build_host_resource_top(_cap_results, limit=5)

    ai_input, trend = _trend_ai_input(
        period_type, win_start, win_end, entries, prev_entries,
        total_hosts=host_count, categories=categories,
        capacity_forecasts=capacity_forecasts,
        anomaly_summary=anomaly_summary, trend_risks=trend_risks,
        score_dimensions=score_dimensions)
    setattr(db, "_ai_degrade_reason", "")
    ai_overview = await ai_digest.generate_trend_digest_overview(db, period_type, ai_input)
    if not ai_overview:
        ai_overview = _fallback_trend_overview(ai_input, getattr(db, "_ai_degrade_reason", ""))

    digest = DigestReport(
        period_type=period_type,
        plan_id=0,
        date_start=win_start,
        date_end=win_end,
        biz_date=biz_date,
        child_ids=[],                       # v1.9.0：逐日不再落库子报告，直聚生成
        total_reports=len(entries),
        total_hosts=host_count,
        total_issues=sum(e["total_issues"] for e in entries),
        overall_avg_score=_avg([e["avg_score"] for e in entries]),
        trend_json=trend,
        ai_overview=ai_overview,
        status="success",
        category_json=categories or None,
    )
    digest.report_html = _render_digest_html(
        digest, ai_input, [], capacity_forecasts,
        system_title=get_product_name(db),
        anomaly_summary=anomaly_summary, trend_risks=trend_risks,
        score_dimensions=score_dimensions)
    from app.services.report_export_service import build_global_report_json
    digest.report_json = build_global_report_json(
        digest, entries, trend, categories, capacity_forecasts,
        anomaly_summary, trend_risks, score_dimensions, host_resource_top)

    # 先落库：唯一键冲突视为并发重复（另一实例已生成），幂等返回既有行且不再发送
    db.add(digest)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        dup = (
            db.query(DigestReport)
            .filter(
                DigestReport.period_type == period_type,
                DigestReport.biz_date == biz_date,
                DigestReport.plan_id == 0,
            )
            .first()
        )
        if dup is not None:
            logger.warning("[digest] 综合%s并发重复（已有 id=%s），按幂等成功返回", label, dup.id)
            return dup
        raise
    db.refresh(digest)

    # 后发送：邮件失败不影响报告已落库的事实（notify_snapshot 留空可作后续补发依据）
    to_list = _collect_recipients(db)
    # 同步 SMTP 投递移入线程池：SMTP 黑洞/慢链路时不再阻塞单 worker 事件循环
    sent_to = await asyncio.to_thread(_send_digest_email, db, digest, to_list)
    digest.notify_snapshot = sent_to
    undelivered = bool(to_list) and not sent_to
    if undelivered:
        # 评审 M3：有收件人但一封未达 → 如实标记，不再显示假 success
        # （自愈机制仍以 notify_snapshot 为空为判据，与该标记一致）
        digest.status = "send_failed"
    db.commit()
    if undelivered:
        await _alert_global_send_failure(digest, to_list)
    logger.info(
        f"[digest] 综合{label}生成成功 id={digest.id} 有数据天数={digest.total_reports} "
        f"收件人={len(sent_to)}" + ("（未送达，已标记 send_failed）" if undelivered else "")
    )
    return digest


# ─── 查询辅助（供路由层使用） ────────────────────────────────────────


def get_children_info(db, digest: DigestReport) -> List[dict]:
    """综合报告详情子项：仅存量 weekly/monthly 的 child_ids = v1.9.0 前落库的
    每日全局日报（新报告直聚生成、child_ids 为空），用于历史钻取；返回空列表
    表示无可展开子项。"""
    ids = list(digest.child_ids or [])
    if not ids or digest.period_type == "daily":
        return []
    children = db.query(DigestReport).filter(DigestReport.id.in_(ids)).all()
    cmap = {c.id: c for c in children}
    out = []
    for cid in ids:
        c = cmap.get(cid)
        if not c:
            continue
        out.append({
            "id": c.id,
            "name": f"综合日报 {c.date_end.strftime('%Y-%m-%d')}" if c.date_end else "综合日报（日期未知）",
            "date": c.date_end.strftime("%Y-%m-%d") if c.date_end else "",
            "avg_score": c.overall_avg_score,
            "total_hosts": c.total_hosts or 0,
            "total_issues": c.total_issues or 0,
            "has_html": bool(c.report_html),
        })
    return out


def get_child_html(db, digest: DigestReport, child_id: int) -> Optional[Tuple[str, str]]:
    """存量周/月报的「每日全局日报」历史附件（v1.9.0 起逐日不再落库，无新子项）。"""
    if digest.period_type == "daily" or child_id not in list(digest.child_ids or []):
        return None
    c = db.query(DigestReport).filter(DigestReport.id == child_id).first()
    if not c or not c.report_html:
        return None
    date_tag = c.date_end.strftime("%Y%m%d") if c.date_end else ""
    return f"综合巡检日报_{date_tag}.html", c.report_html
