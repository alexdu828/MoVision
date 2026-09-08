"""综合报告流水线（日报/周报/月报）。

新报告体系（废弃旧的逐计划周期报告逻辑）：
- daily 23:55：
    阶段一【只统计，不分析、不发送】遍历所有启用的 daily 巡检计划，
    各自聚合落库 PeriodicReportTask（子日报）并渲染 HTML 快照；
    阶段二【AI 综合分析 + 合并发送】收集当天全部子日报 → 一次 AI 综合分析 →
    落库 DigestReport → 发一封邮件（正文=综合日报，附件=各子日报 HTML）。
- weekly（周一 00:30）/ monthly（每月 1 日 00:30）：
    汇总周期内所有 daily 综合报告 → AI 总体分析 + 详细趋势分析 →
    落库 DigestReport → 发一封邮件（附件=各综合日报 HTML）。

收件人 = 所有参与日报的巡检计划 notify_target 合并去重（沿用现有配置，无需新增配置）。
"""
from __future__ import annotations

import html as html_mod
import logging
import re
import smtplib
from datetime import datetime, time, timedelta
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from typing import List, Optional, Tuple

from app.models.models import DigestReport, PeriodicReportTask, ScheduleJob
from app.services.report_service import report_service
from app.services.ai import digest as ai_digest

logger = logging.getLogger(__name__)

PERIOD_LABEL = {"daily": "日报", "weekly": "周报", "monthly": "月报"}


def _setting(db, key: str, default: str = "") -> str:
    from app.models.models import SystemSetting
    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    return (row.value if row and row.value else default)


def _safe_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", (name or "报告").strip()) or "报告"


def _strip_html(s: str) -> str:
    return re.sub(r"<[^>]+>", "", s or "").strip()


def _parse_targets(raw: str) -> List[str]:
    return [t.strip() for t in (raw or "").split(",") if t.strip()]


def _collect_recipients(db, jobs) -> List[str]:
    """合并所有参与计划的邮件收件人去重（沿用 ScheduleJob.notify_method/notify_target）。"""
    to_list: List[str] = []
    for sj in jobs:
        methods = [m.strip() for m in (sj.notify_method or "").split(",")]
        if "email" not in methods:
            continue
        for t in _parse_targets(sj.notify_target):
            if t not in to_list:
                to_list.append(t)
    return to_list


def _daily_jobs(db):
    return (
        db.query(ScheduleJob)
        .filter(ScheduleJob.enabled == True, ScheduleJob.report_period == "daily")
        .order_by(ScheduleJob.id)
        .all()
    )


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


# ─── 阶段一：生成子日报（纯统计 + HTML 快照） ─────────────────────────


def _build_sub_reports(db, now: datetime) -> List[Tuple[ScheduleJob, PeriodicReportTask, dict]]:
    """遍历 daily 计划逐个聚合落库子日报；窗口内无数据的计划不落库。"""
    out: List[Tuple[ScheduleJob, PeriodicReportTask, dict]] = []
    for sj in _daily_jobs(db):
        try:
            ptask, data = report_service.build_periodic_report(db, sj.id, "daily")
            if not (ptask.total_tasks or 0):
                db.delete(ptask)
                db.commit()
                continue
            ptask.html_content = report_service.generate_periodic_html(ptask, "daily")
            db.commit()
            out.append((sj, ptask, data))
        except Exception as e:
            db.rollback()
            logger.error(f"[digest] 子日报生成失败 plan={sj.id} ({sj.name}): {e}")
    return out


# ─── AI 输入构造 ─────────────────────────────────────────────────────


def _daily_ai_input(sub_reports, date_start: datetime, date_end: datetime,
                    categories: dict | None = None) -> dict:
    """AI 输入构造：包含分类维度分析数据（Phase 2）。

    categories: aggregate_by_category 的输出（按 infra/service/capacity 分类聚合）。
    若为 None（旧数据 / AI 未启用场景），回退到按计划平面汇总。
    """
    # 分类维度数据（优先使用）
    if categories and any(c.get("total_checks", 0) > 0 for c in categories.values()):
        cat_summary = {}
        for cat_key, cat in categories.items():
            if cat.get("total_checks", 0) == 0:
                continue
            cat_summary[cat_key] = {
                "label": cat["label"],
                "score": cat["score"],
                "total_checks": cat["total_checks"],
                "healthy": cat.get("healthy", 0),
                "warning": cat.get("warning", 0),
                "error": cat.get("error", 0),
                "critical": cat.get("critical", 0),
                "worst_hosts": [
                    {"host": h["host"], "score": h["score"], "issues": h["issues"]}
                    for h in (cat.get("host_stats") or [])[:5]
                ],
                "top_issues": (cat.get("top_issues") or [])[:5],
            }
        return {
            "date": date_end.strftime("%Y-%m-%d"),
            "window": f"{date_start.strftime('%Y-%m-%d %H:%M')} ~ {date_end.strftime('%Y-%m-%d %H:%M')}",
            "categories": cat_summary,
            "totals": {
                "report_count": len(sub_reports),
                "total_hosts": sum(p.total_hosts or 0 for _, p, _ in sub_reports),
                "total_issues": sum(p.total_issues or 0 for _, p, _ in sub_reports),
                "overall_avg_score": _avg([p.avg_score for _, p, _ in sub_reports]),
            },
        }
    # 回退：按计划平面汇总（无分类数据时）
    reports = []
    for sj, ptask, data in sub_reports:
        reports.append({
            "plan_name": sj.name,
            "template_id": sj.template_id,
            "avg_score": ptask.avg_score,
            "score_delta": ptask.score_delta,
            "total_hosts": ptask.total_hosts,
            "total_issues": ptask.total_issues,
            "recovered_count": ptask.recovered_count,
            "top_issues": (data.get("recurring_issues") or [])[:8],
            "worst_hosts": (data.get("host_ranking") or [])[:8],
        })
    return {
        "date": date_end.strftime("%Y-%m-%d"),
        "window": f"{date_start.strftime('%Y-%m-%d %H:%M')} ~ {date_end.strftime('%Y-%m-%d %H:%M')}",
        "totals": {
            "report_count": len(sub_reports),
            "total_hosts": sum(p.total_hosts or 0 for _, p, _ in sub_reports),
            "total_issues": sum(p.total_issues or 0 for _, p, _ in sub_reports),
            "overall_avg_score": _avg([p.avg_score for _, p, _ in sub_reports]),
        },
        "reports": reports,
    }


def _trend_ai_input(period_type: str, win_start: datetime, win_end: datetime,
                    daily_digests, prev_digests) -> Tuple[dict, list]:
    """返回 (AI 输入, trend_json 序列)。"""
    trend = []
    series_with_brief = []
    for d in daily_digests:
        t = {
            "date": d.date_end.strftime("%Y-%m-%d"),
            "avg_score": d.overall_avg_score,
            "total_issues": d.total_issues or 0,
            "total_hosts": d.total_hosts or 0,
            "total_reports": d.total_reports or 0,
        }
        trend.append(t)
        item = dict(t)
        brief = _strip_html(d.ai_overview)
        item["ai_brief"] = brief[:200] if brief else ""
        series_with_brief.append(item)
    prev_totals = None
    if prev_digests:
        prev_totals = {
            "avg_score": _avg([d.overall_avg_score for d in prev_digests]),
            "total_issues": sum(d.total_issues or 0 for d in prev_digests),
            "days": len(prev_digests),
        }
    label = PERIOD_LABEL.get(period_type, period_type)
    digest_input = {
        "period": period_type,
        "period_label": label,
        "window": f"{win_start.strftime('%Y-%m-%d')} ~ {(win_end - timedelta(days=1)).strftime('%Y-%m-%d')}",
        "totals": {
            "days": len(daily_digests),
            "avg_score": _avg([d.overall_avg_score for d in daily_digests]),
            "total_issues": sum(d.total_issues or 0 for d in daily_digests),
            "total_hosts": max([d.total_hosts or 0 for d in daily_digests], default=0),
        },
        "prev_period": prev_totals,
        "daily_series": series_with_brief,
    }
    return digest_input, trend


# ─── 综合报告 HTML 渲染 ──────────────────────────────────────────────


def _fallback_daily_overview(ai_input: dict) -> str:
    totals = ai_input.get("totals") or {}
    score = totals.get("overall_avg_score")
    parts = [
        '<p><strong>AI 分析暂不可用（未启用或调用失败），以下为静态汇总。</strong></p>',
        f'<p>本期共纳入 {totals.get("report_count", 0)} 份巡检子报告，'
        f'覆盖主机 {totals.get("total_hosts", 0)} 台，累计问题 {totals.get("total_issues", 0)} 个，'
        f'综合平均得分 {score if score is not None else "-"}。</p>',
    ]
    # Phase 2: 分类维度摘要（AI 不可用时仍展示分类数据）
    categories = ai_input.get("categories") or {}
    if categories:
        parts.append('<p><strong>分类概览：</strong></p><ul>')
        for _key, cat in categories.items():
            label = cat.get("label", "")
            cat_score = cat.get("score")
            issues = cat.get("warning", 0) + cat.get("error", 0) + cat.get("critical", 0)
            parts.append(
                f'<li>{label}：{cat_score}分，{cat.get("total_checks", 0)} 项检查，'
                f'{issues} 项问题</li>'
            )
        parts.append('</ul>')
    return "".join(parts)


def _fallback_trend_overview(ai_input: dict) -> str:
    totals = ai_input.get("totals") or {}
    score = totals.get("avg_score")
    return (
        '<p><strong>AI 分析暂不可用（未启用或调用失败），以下为静态汇总。</strong></p>'
        f'<p>本期共 {totals.get("days", 0)} 天巡检数据，'
        f'平均得分 {score if score is not None else "-"}，'
        f'累计问题 {totals.get("total_issues", 0)} 个。逐日趋势见下方趋势表。</p>'
    )


def _score_color(score) -> str:
    if score is None:
        return "#64748b"
    if score >= 90:
        return "#10b981"
    if score >= 70:
        return "#f59e0b"
    return "#ef4444"


def _delta_html(delta) -> str:
    if delta is None:
        return '<span style="color:#64748b;">-</span>'
    if delta > 0:
        return f'<span style="color:#10b981;">+{delta}</span>'
    if delta < 0:
        return f'<span style="color:#ef4444;">{delta}</span>'
    return '<span style="color:#64748b;">0</span>'


def _window_str(digest: DigestReport) -> str:
    if digest.period_type == "daily":
        return digest.date_end.strftime("%Y-%m-%d")
    return (
        f"{digest.date_start.strftime('%Y-%m-%d')} ~ "
        f"{(digest.date_end - timedelta(days=1)).strftime('%Y-%m-%d')}"
    )


_TH = '<th style="padding:8px 10px;border-bottom:2px solid #e2e8f0;text-align:left;color:#475569;">'
_TR = '<tr style="border-bottom:1px solid #f1f5f9;">'
_TD = '<td style="padding:8px 10px;color:#334155;">'


def _render_digest_html(digest: DigestReport, ai_input: dict, children_rows: List[dict]) -> str:
    """渲染完整综合报告 HTML（邮件正文 / 网页查看 / 导出共用）。"""
    label = PERIOD_LABEL.get(digest.period_type, digest.period_type)
    window_str = _window_str(digest)

    cards = [
        ("纳入报告", f"{digest.total_reports or 0} 份", "#3b82f6"),
        ("主机数", f"{digest.total_hosts or 0} 台", "#06b6d4"),
        ("问题总数", f"{digest.total_issues or 0} 个",
         "#ef4444" if (digest.total_issues or 0) > 0 else "#10b981"),
        ("综合均分", f"{digest.overall_avg_score if digest.overall_avg_score is not None else '-'}",
         _score_color(digest.overall_avg_score)),
    ]
    cards_html = ""
    for name, value, color in cards:
        cards_html += (
            '<td style="width:25%;padding:8px;">'
            '<div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:14px;text-align:center;">'
            f'<div style="font-size:12px;color:#64748b;">{name}</div>'
            f'<div style="font-size:22px;font-weight:700;color:{color};margin-top:4px;">{value}</div>'
            '</div></td>'
        )

    if digest.period_type == "daily":
        head = (_TH + "巡检计划</th>" + _TH + "均分</th>" + _TH + "环比</th>"
                + _TH + "主机数</th>" + _TH + "问题数</th>" + _TH + "已恢复</th>")
        rows_html = ""
        for c in children_rows:
            score = c.get("avg_score")
            rows_html += (
                _TR
                + _TD + html_mod.escape(c.get("name") or "-") + "</td>"
                + f'<td style="padding:8px 10px;color:{_score_color(score)};font-weight:600;">'
                  f'{score if score is not None else "-"}</td>'
                + _TD + _delta_html(c.get("score_delta")) + "</td>"
                + _TD + str(c.get("total_hosts", 0)) + "</td>"
                + _TD + str(c.get("total_issues", 0)) + "</td>"
                + _TD + str(c.get("recovered_count", 0)) + "</td></tr>"
            )
        table_title = "各巡检计划统计"
    else:
        head = (_TH + "日期</th>" + _TH + "均分</th>" + _TH + "问题数</th>"
                + _TH + "主机数</th>" + _TH + "纳入日报数</th>")
        rows_html = ""
        trend = digest.trend_json or []
        max_issues = max([t.get("total_issues", 0) for t in trend], default=0) or 1
        for t in trend:
            bar_w = int(round((t.get("total_issues", 0) / max_issues) * 100))
            bar = (
                '<div style="background:#fee2e2;border-radius:3px;height:8px;width:100%;max-width:120px;'
                f'display:inline-block;vertical-align:middle;margin-left:6px;">'
                f'<div style="background:#ef4444;border-radius:3px;height:8px;width:{bar_w}%;"></div></div>'
            )
            score = t.get("avg_score")
            rows_html += (
                _TR
                + _TD + str(t.get("date", "-")) + "</td>"
                + f'<td style="padding:8px 10px;color:{_score_color(score)};font-weight:600;">'
                  f'{score if score is not None else "-"}</td>'
                + _TD + str(t.get("total_issues", 0)) + bar + "</td>"
                + _TD + str(t.get("total_hosts", 0)) + "</td>"
                + _TD + str(t.get("total_reports", 0)) + "</td></tr>"
            )
        table_title = "逐日趋势"

    ai_html = digest.ai_overview or ""
    prev_note = ""
    if digest.period_type != "daily":
        prev = ai_input.get("prev_period")
        if prev:
            cur = digest.overall_avg_score
            if cur is not None and prev.get("avg_score") is not None:
                delta = round(cur - prev["avg_score"], 1)
                prev_note = (
                    f'<p style="font-size:12px;color:#64748b;">上期（{prev.get("days", 0)} 天）均分 '
                    f'{prev["avg_score"]}，问题 {prev.get("total_issues", 0)} 个；均分环比 {_delta_html(delta)}。</p>'
                )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>综合巡检{label}</title>
</head>
<body style="margin:0;padding:0;background:#f1f5f9;">
<div style="max-width:900px;margin:0 auto;padding:24px 16px;font-family:'Helvetica Neue',Arial,'PingFang SC','Microsoft YaHei',sans-serif;">
  <div style="background:linear-gradient(135deg,#0f172a,#1e3a8a);border-radius:12px 12px 0 0;padding:28px 32px;color:#fff;">
    <div style="font-size:22px;font-weight:700;">综合巡检{label}</div>
    <div style="font-size:13px;color:#cbd5e1;margin-top:6px;">统计周期：{window_str} &nbsp;|&nbsp; 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}</div>
  </div>
  <div style="background:#ffffff;border:1px solid #e2e8f0;border-top:none;border-radius:0 0 12px 12px;padding:24px 32px;">
    <table style="width:100%;border-collapse:collapse;"><tr>{cards_html}</tr></table>
    {prev_note}
    <div style="margin-top:24px;">
      <div style="font-size:16px;font-weight:700;color:#0f172a;border-left:4px solid #3b82f6;padding-left:10px;">AI 综合分析</div>
      <div style="margin-top:12px;font-size:13px;color:#334155;line-height:1.8;">{ai_html}</div>
    </div>
    <div style="margin-top:24px;">
      <div style="font-size:16px;font-weight:700;color:#0f172a;border-left:4px solid #3b82f6;padding-left:10px;">{table_title}</div>
      <table style="width:100%;border-collapse:collapse;margin-top:12px;font-size:13px;">
        <thead><tr style="background:#f8fafc;">{head}</tr></thead>
        <tbody>{rows_html}</tbody>
      </table>
    </div>
    <div style="margin-top:28px;padding-top:12px;border-top:1px solid #e2e8f0;font-size:11px;color:#94a3b8;text-align:center;">
      本报告由 Zabbix 智能巡检系统自动生成，各子报告详见附件。
    </div>
  </div>
</div>
</body>
</html>"""


# ─── 邮件发送 ────────────────────────────────────────────────────────


def _render_email_html(report_html: str) -> str:
    """内联 CSS，兼容网易/QQ 等邮箱。"""
    try:
        import premailer
        return premailer.transform(report_html, keep_style_tags=False, strip_important=False)
    except Exception as e:
        logger.warning(f"[digest] premailer 内联 CSS 失败，使用原始 HTML: {e}")
        return report_html


def _send_digest_email(db, digest: DigestReport, attachments: List[Tuple[str, str]],
                       to_list: List[str]) -> List[str]:
    """发送综合报告邮件：正文=综合报告 HTML，附件=子报告 HTML 文件。返回实际收件人。"""
    if not to_list:
        logger.info("[digest] 无邮件收件人，跳过邮件发送")
        return []
    host = _setting(db, "smtp_host")
    user = _setting(db, "smtp_user")
    password = _setting(db, "smtp_password")
    if not host or not user:
        logger.warning("[digest] SMTP 未配置，跳过邮件发送")
        return []
    port = int(_setting(db, "smtp_port", "587") or 587)
    from_addr = _setting(db, "smtp_from") or user
    label = PERIOD_LABEL.get(digest.period_type, digest.period_type)
    if digest.period_type == "daily":
        window_str = digest.date_end.strftime("%Y-%m-%d")
    elif digest.period_type == "weekly":
        window_str = (
            f"{digest.date_start.strftime('%m-%d')}~"
            f"{(digest.date_end - timedelta(days=1)).strftime('%m-%d')}"
        )
    else:
        window_str = digest.date_start.strftime("%Y-%m")
    sys_title = _setting(db, "system_title", "Zabbix Patrol")
    subject = f"[{sys_title}] 综合巡检{label}（{window_str}）"

    msg = MIMEMultipart("mixed")
    msg["Subject"] = subject
    msg["From"] = formataddr((sys_title, from_addr))
    msg["To"] = ", ".join(to_list)
    msg.attach(MIMEText(_render_email_html(digest.report_html or ""), "html", "utf-8"))
    for filename, html_content in attachments:
        part = MIMEApplication((html_content or "").encode("utf-8"), _subtype="html")
        part.add_header("Content-Disposition", "attachment", filename=("utf-8", "", filename))
        msg.attach(part)
    try:
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, timeout=30)
        else:
            server = smtplib.SMTP(host, port, timeout=30)
            server.starttls()
        server.login(user, password)
        server.sendmail(from_addr, to_list, msg.as_string())
        server.quit()
        logger.info(f"[digest] 综合{label}邮件发送成功: {len(to_list)} 个收件人, {len(attachments)} 个附件")
        return to_list
    except Exception as e:
        logger.error(f"[digest] 邮件发送失败: {e}")
        return []


# ─── 主流水线 ────────────────────────────────────────────────────────


async def run_digest_pipeline(db, period_type: str, manual: bool = False) -> Optional[DigestReport]:
    """执行综合报告流水线。返回生成的 DigestReport；无可汇总数据时返回 None。"""
    if period_type == "daily":
        return await _run_daily(db, manual)
    if period_type in ("weekly", "monthly"):
        return await _run_trend(db, period_type, manual)
    raise ValueError(f"不支持的周期类型: {period_type}")


async def _run_daily(db, manual: bool) -> Optional[DigestReport]:
    now = datetime.now()
    date_start = now - timedelta(days=1)
    date_end = now
    # 业务日期在流水线启动时确定：即使 AI 分析耗时跨过零点，
    # 日报仍归属触发日，避免次日调度误判为「已有日报」而跳过。
    biz_date = date_end.date()

    # 重复保护：按业务日期判重（手动触发则覆盖重建）
    existing = (
        db.query(DigestReport)
        .filter(
            DigestReport.period_type == "daily",
            DigestReport.biz_date == biz_date,
        )
        .first()
    )
    if existing:
        if not manual:
            logger.info("[digest] 今日综合日报已存在，跳过重复生成")
            return existing
        old_child_ids = list(existing.child_ids or [])
        db.delete(existing)
        if old_child_ids:
            db.query(PeriodicReportTask).filter(PeriodicReportTask.id.in_(old_child_ids)).delete(
                synchronize_session=False)
        db.commit()

    # 阶段一：子日报（纯统计 + HTML 快照）
    sub_reports = _build_sub_reports(db, now)
    if not sub_reports:
        logger.warning("[digest] 当天无任何子日报数据，跳过综合日报")
        return None

    # Phase 2：分类聚合（按 infra/service/capacity 维度跨计划分析）
    # 独立于 AI，无论 AI 是否启用都生成并落库 category_json
    categories = None
    try:
        from app.services.category_aggregator import aggregate_by_category
        schedule_job_ids = [sj.id for sj, _, _ in sub_reports]
        categories = aggregate_by_category(db, date_start, date_end, schedule_job_ids)
    except Exception as e:
        logger.warning(f"[digest] 分类聚合失败（已降级）: {e}")

    # 阶段二：AI 综合分析 + 合并发送
    ai_input = _daily_ai_input(sub_reports, date_start, date_end, categories=categories)
    ai_overview = await ai_digest.generate_daily_digest_overview(db, ai_input)
    if not ai_overview:
        ai_overview = _fallback_daily_overview(ai_input)

    children_rows = []
    for sj, ptask, _data in sub_reports:
        children_rows.append({
            "id": ptask.id,
            "name": sj.name,
            "avg_score": ptask.avg_score,
            "score_delta": ptask.score_delta,
            "total_hosts": ptask.total_hosts or 0,
            "total_issues": ptask.total_issues or 0,
            "recovered_count": ptask.recovered_count or 0,
        })

    digest = DigestReport(
        period_type="daily",
        date_start=date_start,
        date_end=date_end,
        biz_date=biz_date,
        child_ids=[p.id for _, p, _ in sub_reports],
        total_reports=len(sub_reports),
        total_hosts=sum(p.total_hosts or 0 for _, p, _ in sub_reports),
        total_issues=sum(p.total_issues or 0 for _, p, _ in sub_reports),
        overall_avg_score=_avg([p.avg_score for _, p, _ in sub_reports]),
        trend_json=[],
        ai_overview=ai_overview,
        status="success",
        category_json=categories,  # Phase 2: 分类聚合数据
    )
    digest.report_html = _render_digest_html(digest, ai_input, children_rows)

    jobs = [sj for sj, _, _ in sub_reports]
    to_list = _collect_recipients(db, jobs)
    date_tag = date_end.strftime("%Y%m%d")
    attachments = [
        (f"{_safe_name(sj.name)}_巡检子日报_{date_tag}.html", ptask.html_content or "")
        for sj, ptask, _ in sub_reports
    ]
    sent_to = _send_digest_email(db, digest, attachments, to_list)
    digest.notify_snapshot = sent_to

    db.add(digest)
    db.commit()
    db.refresh(digest)
    logger.info(
        f"[digest] 综合日报生成成功 id={digest.id} 子报告={digest.total_reports} 收件人={len(sent_to)}"
    )
    return digest


async def _run_trend(db, period_type: str, manual: bool) -> Optional[DigestReport]:
    now = datetime.now()
    win_start, win_end = _trend_window(period_type, now)
    label = PERIOD_LABEL.get(period_type, period_type)
    # 业务日期取周期起始日（上周一 / 上月 1 日），每个周期天然唯一
    biz_date = win_start.date()

    existing = (
        db.query(DigestReport)
        .filter(
            DigestReport.period_type == period_type,
            DigestReport.biz_date == biz_date,
        )
        .first()
    )
    if existing:
        if not manual:
            logger.info("[digest] 综合%s已存在，跳过重复生成", label)
            return existing
        db.delete(existing)
        db.commit()

    # 收集周期内的 daily 综合报告
    daily_digests = (
        db.query(DigestReport)
        .filter(
            DigestReport.period_type == "daily",
            DigestReport.date_end >= win_start,
            DigestReport.date_end < win_end,
        )
        .order_by(DigestReport.date_end)
        .all()
    )
    if not daily_digests:
        logger.warning("[digest] 周期内无综合日报，跳过综合%s", label)
        return None

    # 上一周期的 daily 综合报告（环比用）
    span = win_end - win_start
    prev_digests = (
        db.query(DigestReport)
        .filter(
            DigestReport.period_type == "daily",
            DigestReport.date_end >= win_start - span,
            DigestReport.date_end < win_start,
        )
        .order_by(DigestReport.date_end)
        .all()
    )

    ai_input, trend = _trend_ai_input(period_type, win_start, win_end, daily_digests, prev_digests)
    ai_overview = await ai_digest.generate_trend_digest_overview(db, period_type, ai_input)
    if not ai_overview:
        ai_overview = _fallback_trend_overview(ai_input)

    digest = DigestReport(
        period_type=period_type,
        date_start=win_start,
        date_end=win_end,
        biz_date=biz_date,
        child_ids=[d.id for d in daily_digests],
        total_reports=len(daily_digests),
        total_hosts=max([d.total_hosts or 0 for d in daily_digests], default=0),
        total_issues=sum(d.total_issues or 0 for d in daily_digests),
        overall_avg_score=_avg([d.overall_avg_score for d in daily_digests]),
        trend_json=trend,
        ai_overview=ai_overview,
        status="success",
    )
    digest.report_html = _render_digest_html(digest, ai_input, [])

    to_list = _collect_recipients(db, _daily_jobs(db))
    attachments = [
        (f"综合巡检日报_{d.date_end.strftime('%Y%m%d')}.html", d.report_html or "")
        for d in daily_digests
    ]
    sent_to = _send_digest_email(db, digest, attachments, to_list)
    digest.notify_snapshot = sent_to

    db.add(digest)
    db.commit()
    db.refresh(digest)
    logger.info(
        f"[digest] 综合{label}生成成功 id={digest.id} 纳入日报={digest.total_reports} 收件人={len(sent_to)}"
    )
    return digest


# ─── 查询辅助（供路由层使用） ────────────────────────────────────────


def get_children_info(db, digest: DigestReport) -> List[dict]:
    """综合报告详情中的子项列表（daily=子日报统计，weekly/monthly=各综合日报）。"""
    ids = list(digest.child_ids or [])
    if not ids:
        return []
    out = []
    if digest.period_type == "daily":
        tasks = db.query(PeriodicReportTask).filter(PeriodicReportTask.id.in_(ids)).all()
        tmap = {t.id: t for t in tasks}
        for cid in ids:
            t = tmap.get(cid)
            if not t:
                continue
            plan_name = ""
            if t.schedule_job_id:
                sj = db.query(ScheduleJob).filter(ScheduleJob.id == t.schedule_job_id).first()
                plan_name = sj.name if sj else ""
            out.append({
                "id": t.id,
                "name": plan_name or f"子日报 #{t.id}",
                "date": t.date_end.strftime("%Y-%m-%d") if t.date_end else "",
                "avg_score": t.avg_score,
                "score_delta": t.score_delta,
                "total_hosts": t.total_hosts or 0,
                "total_issues": t.total_issues or 0,
                "recovered_count": t.recovered_count or 0,
                "has_html": bool(t.html_content),
            })
    else:
        children = db.query(DigestReport).filter(DigestReport.id.in_(ids)).all()
        cmap = {c.id: c for c in children}
        for cid in ids:
            c = cmap.get(cid)
            if not c:
                continue
            out.append({
                "id": c.id,
                "name": f"综合日报 {c.date_end.strftime('%Y-%m-%d')}" if c.date_end else f"综合日报 #{c.id}",
                "date": c.date_end.strftime("%Y-%m-%d") if c.date_end else "",
                "avg_score": c.overall_avg_score,
                "total_hosts": c.total_hosts or 0,
                "total_issues": c.total_issues or 0,
                "has_html": bool(c.report_html),
            })
    return out


def get_child_html(db, digest: DigestReport, child_id: int) -> Optional[Tuple[str, str]]:
    """返回子项 HTML 及下载文件名；不存在时返回 None。"""
    if child_id not in list(digest.child_ids or []):
        return None
    if digest.period_type == "daily":
        t = db.query(PeriodicReportTask).filter(PeriodicReportTask.id == child_id).first()
        if not t or not t.html_content:
            return None
        plan_name = ""
        if t.schedule_job_id:
            sj = db.query(ScheduleJob).filter(ScheduleJob.id == t.schedule_job_id).first()
            plan_name = sj.name if sj else ""
        date_tag = t.date_end.strftime("%Y%m%d") if t.date_end else ""
        return f"{_safe_name(plan_name)}_巡检子日报_{date_tag}.html", t.html_content
    c = db.query(DigestReport).filter(DigestReport.id == child_id).first()
    if not c or not c.report_html:
        return None
    date_tag = c.date_end.strftime("%Y%m%d") if c.date_end else ""
    return f"综合巡检日报_{date_tag}.html", c.report_html
