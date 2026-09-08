"""计划报告管线（v1.5.0 P2）。

到点（或手动）为某个「汇总分析计划」生成一份计划报告：
1. 统计窗口：daily=当天 00:00~发送时刻；weekly/monthly=自然周期起点~发送时刻。
2. 每模板取窗口内**最近一次 completed** 巡检任务；没有 → 计入缺失（missing），
   不参与均值、报告红色标注（决策④）。
3. 分类聚合复用 category_aggregator（限定到所选任务集），AI 整体分析复用
   ai_digest.generate_daily_digest_overview（分类分析口径的提示词通用）。
4. 落库为 DigestReport(plan_id=计划ID)，判重 UNIQUE(period_type, biz_date, plan_id)，
   手动触发覆盖重建（与全局日报同规则）。
5. 发送：email 用报告 HTML（无附件，合并后的一份报告）；wechat/dingtalk 发摘要。
   AI 失败自动降级静态汇总，不阻断发送。

设计文档：docs/汇总分析计划改造方案.md §4.2
"""

import logging
from datetime import datetime, timedelta
from html import escape
from typing import List, Optional

from sqlalchemy.orm import Session

from app.models.models import (
    DigestReport, InspectionResult, InspectionTask, InspectionTemplate,
    ReportPlan, Severity, TaskStatus,
)

logger = logging.getLogger(__name__)

PERIOD_LABEL = {"daily": "日报", "weekly": "周报", "monthly": "月报"}
_SEV_ORDER = {Severity.CRITICAL: 0, Severity.ERROR: 1, Severity.WARNING: 2}


# ─── 窗口与数据采集 ─────────────────────────────────────

def window_for(plan: ReportPlan, now: datetime):
    """返回 (date_start, date_end, biz_date)。

    daily  : 当天 00:00 ~ now，biz_date=发送日
    weekly : 本自然周（周一起）~ now，biz_date=发送日
    monthly: 本月 1 号 ~ now，biz_date=发送日

    v1.6.0 多发送日：计划报告 biz_date 统一取**发送日**（每计划每天至多一份，
    同一周期内多个发送日各出一份周期累计报告，互不判重冲突）。
    注：全局综合报告的 biz_date 仍为既有语义（周/月=周期起始日），不受影响。
    """
    if plan.period_type == "weekly":
        start = (now - timedelta(days=(now.weekday()))).replace(
            hour=0, minute=0, second=0, microsecond=0)
    elif plan.period_type == "monthly":
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    else:
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return start, now, now.date()


def _latest_tasks(db: Session, tids: List[int], start: datetime, end: datetime):
    """每模板窗口内最近一次 completed 任务：{template_id: InspectionTask}。"""
    if not tids:
        return {}
    tasks = (
        db.query(InspectionTask)
        .filter(
            InspectionTask.template_id.in_(tids),
            InspectionTask.status == TaskStatus.COMPLETED,
            InspectionTask.finished_at >= start,
            InspectionTask.finished_at <= end,
        )
        .order_by(InspectionTask.finished_at.desc())
        .all()
    )
    latest = {}
    for t in tasks:
        if t.template_id not in latest:
            latest[t.template_id] = t
    return latest


def _collect(db: Session, plan: ReportPlan, start: datetime, end: datetime) -> dict:
    """统计快照：模板行 + 缺失清单 + 合计 + 上周期环比。"""
    tids = [t for t in (plan.template_ids or []) if isinstance(t, int)]
    names = {
        t.id: t.name for t in db.query(InspectionTemplate)
        .filter(InspectionTemplate.id.in_(tids or [-1])).all()
    }
    cur = _latest_tasks(db, tids, start, end)

    # 上周期（同长度窗口前置一次）用于环比
    span = end - start
    prev = _latest_tasks(db, tids, start - span, start)

    rows, missing = [], []
    for tid in tids:
        t = cur.get(tid)
        if t is None:
            missing.append(names.get(tid, f"#{tid}"))
            continue
        issues = (t.warning_count or 0) + (t.error_count or 0) + (t.critical_count or 0)
        p = prev.get(tid)
        delta = None
        if p is not None and t.overall_score is not None and p.overall_score is not None:
            delta = round(float(t.overall_score) - float(p.overall_score), 1)
        rows.append({
            "template_id": tid,
            "template_name": names.get(tid, f"#{tid}"),
            "task_id": t.id,
            "run_at": t.finished_at.strftime("%m-%d %H:%M") if t.finished_at else "—",
            "score": t.overall_score,
            "delta": delta,
            "hosts": t.total_hosts or 0,
            "issues": issues,
            "warning": t.warning_count or 0,
            "error": t.error_count or 0,
            "critical": t.critical_count or 0,
        })

    scores = [r["score"] for r in rows if r["score"] is not None]
    task_ids = [r["task_id"] for r in rows]
    return {
        "rows": rows,
        "missing": missing,
        "task_ids": task_ids,
        "totals": {
            "template_count": len(tids),
            "covered": len(rows),
            "total_hosts": sum(r["hosts"] for r in rows),
            "total_issues": sum(r["issues"] for r in rows),
            "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
        },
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
    rs.sort(key=lambda r: _SEV_ORDER.get(r.severity, 9))
    return [{
        "host": r.host_name,
        "check": r.check_name + (f"[{r.instance}]" if r.instance else ""),
        "value": f"{r.current_value}{r.unit or ''}",
        "severity": r.severity.value if isinstance(r.severity, Severity) else str(r.severity),
    } for r in rs[:limit]]


# ─── AI 与降级 ──────────────────────────────────────────

def _plan_ai_input(plan: ReportPlan, snap: dict, categories: dict,
                   start: datetime, end: datetime) -> dict:
    """构造与综合日报同构的分类分析输入（复用 ai_digest 提示词模板）。"""
    cats = {}
    for key, cat in (categories or {}).items():
        if not cat or cat.get("total_checks", 0) == 0:
            continue
        cats[key] = {
            "label": cat["label"], "score": cat["score"],
            "total_checks": cat["total_checks"],
            "healthy": cat.get("healthy", 0), "warning": cat.get("warning", 0),
            "error": cat.get("error", 0), "critical": cat.get("critical", 0),
            "worst_hosts": [
                {"host": h["host"], "score": h["score"], "issues": h["issues"]}
                for h in (cat.get("host_stats") or [])[:5]
            ],
            "top_issues": (cat.get("top_issues") or [])[:5],
        }
    totals = dict(snap["totals"])
    totals["report_count"] = snap["totals"]["covered"]
    return {
        "date": end.strftime("%Y-%m-%d"),
        "window": (f"计划「{plan.name}」 {start.strftime('%m-%d %H:%M')} ~ "
                   f"{end.strftime('%m-%d %H:%M')}"),
        "categories": cats,
        "totals": totals,
        "missing_templates": snap["missing"],
    }


def _fallback_plan_overview(ai_input: dict) -> str:
    t = ai_input.get("totals") or {}
    parts = [
        "<p><strong>AI 分析暂不可用（未启用或调用失败），以下为静态汇总。</strong></p>",
        f"<p>本期覆盖 {t.get('covered', 0)}/{t.get('template_count', 0)} 个模板，"
        f"主机 {t.get('total_hosts', 0)} 台，问题 {t.get('total_issues', 0)} 个，"
        f"平均得分 {t.get('avg_score') if t.get('avg_score') is not None else '-'}。</p>",
    ]
    if ai_input.get("missing_templates"):
        parts.append(f"<p style='color:#dc2626'>⚠ 缺失模板（当期无成功巡检）："
                     f"{escape('、'.join(ai_input['missing_templates']))}</p>")
    cats = ai_input.get("categories") or {}
    if cats:
        parts.append("<p><strong>分类概览：</strong></p><ul>")
        for _k, c in cats.items():
            iss = c.get("warning", 0) + c.get("error", 0) + c.get("critical", 0)
            parts.append(f"<li>{c.get('label','')}：{c.get('score')}分，"
                         f"{c.get('total_checks',0)} 项检查，{iss} 项问题</li>")
        parts.append("</ul>")
    return "".join(parts)


# ─── 渲染（精简骨架：概览卡 + 模板表 + 异常明细 + AI，无附件）───

def _score_color(v) -> str:
    if v is None:
        return "#999"
    n = float(v)
    return "#16a34a" if n >= 90 else "#d97706" if n >= 70 else "#dc2626"


def _render_plan_html(plan: ReportPlan, digest: DigestReport, snap: dict,
                      top_issues: List[dict]) -> str:
    label = PERIOD_LABEL.get(plan.period_type, "")
    t = snap["totals"]
    win = (f"{digest.date_start.strftime('%Y-%m-%d %H:%M')} ~ "
           f"{digest.date_end.strftime('%Y-%m-%d %H:%M')}")

    miss_html = ""
    if snap["missing"]:
        miss_html = (
            "<div style='background:#fef2f2;border:1px solid #dc2626;border-radius:8px;"
            "padding:10px 14px;margin:10px 0;color:#991b1b;font-weight:600'>"
            f"⚠ 以下模板本期未执行或执行失败：{escape('、'.join(snap['missing']))}</div>")

    kpis = "".join(
        f"<td style='text-align:center;padding:10px 18px;border:1px solid #e5e7eb'>"
        f"<div style='font-size:22px;font-weight:800;color:{c}'>{v}</div>"
        f"<div style='font-size:11px;color:#6b7280'>{n}</div></td>"
        for v, n, c in (
            (t["avg_score"] if t["avg_score"] is not None else "—", "平均得分", _score_color(t["avg_score"])),
            (f"{t['covered']}/{t['template_count']}", "模板覆盖", "#111827"),
            (t["total_hosts"], "主机数", "#111827"),
            (t["total_issues"], "问题数", "#d97706" if t["total_issues"] else "#16a34a"),
            (len(snap["missing"]), "缺失模板", "#dc2626" if snap["missing"] else "#16a34a"),
        )
    )

    rows_html = ""
    for r in snap["rows"]:
        d = r["delta"]
        d_s = "—" if d is None else (f"<span style='color:{'#16a34a' if d>0 else '#dc2626' if d<0 else '#999'}'>"
                                      f"{'+' if d>0 else ''}{d}</span>")
        rows_html += (
            "<tr>"
            f"<td style='padding:7px 10px;border-bottom:1px solid #eee;font-weight:600'>{escape(r['template_name'])}</td>"
            f"<td style='padding:7px 10px;border-bottom:1px solid #eee;font-family:monospace'>{r['run_at']}</td>"
            f"<td style='padding:7px 10px;border-bottom:1px solid #eee;font-weight:700;color:{_score_color(r['score'])}'>{r['score'] if r['score'] is not None else '—'}</td>"
            f"<td style='padding:7px 10px;border-bottom:1px solid #eee'>{d_s}</td>"
            f"<td style='padding:7px 10px;border-bottom:1px solid #eee'>{r['hosts']}</td>"
            f"<td style='padding:7px 10px;border-bottom:1px solid #eee'>{r['warning']} / {r['error']} / {r['critical']}</td>"
            "</tr>")
    for name in snap["missing"]:
        rows_html += (
            "<tr><td colspan='6' style='padding:7px 10px;border-bottom:1px solid #eee;"
            f"color:#dc2626;font-weight:600'>⚠ {escape(name)} —— 本期缺失（未执行/执行失败）</td></tr>")

    issues_html = ""
    for i in top_issues:
        sev_color = {"critical": "#991b1b", "error": "#dc2626", "warning": "#d97706"}.get(i["severity"], "#666")
        issues_html += (
            "<tr>"
            f"<td style='padding:6px 10px;border-bottom:1px solid #eee'><span style='color:{sev_color};font-weight:700'>{i['severity'].upper()}</span></td>"
            f"<td style='padding:6px 10px;border-bottom:1px solid #eee'>{escape(i['host'])}</td>"
            f"<td style='padding:6px 10px;border-bottom:1px solid #eee'>{escape(i['check'])}</td>"
            f"<td style='padding:6px 10px;border-bottom:1px solid #eee;font-family:monospace'>{escape(i['value'])}</td>"
            "</tr>")
    if not issues_html:
        issues_html = ("<tr><td style='padding:10px;color:#16a34a;border-bottom:1px solid #eee'>"
                       "本期无告警/错误/严重级别异常 ✅</td></tr>")

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>计划{label} · {escape(plan.name)}</title>
</head>
<body style="margin:0;padding:0;background:#f1f5f9;">
<div style="max-width:860px;margin:0 auto;padding:16px 8px;font-family:-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;color:#111827">
  <h2 style="margin:6px 0;font-size:18px">📋 {escape(plan.name)} · 计划{label}</h2>
  <div style="font-size:12px;color:#6b7280;margin-bottom:10px">统计窗口：{escape(win)} 　生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</div>
  {miss_html}
  <table style="border-collapse:collapse;margin:8px 0"><tr>{kpis}</tr></table>
  <h3 style="font-size:14px;margin:16px 0 6px">模板得分</h3>
  <table style="border-collapse:collapse;width:100%;font-size:12px">
    <tr style="background:#f3f4f6;text-align:left">
      <th style="padding:7px 10px">模板</th><th style="padding:7px 10px">最近执行</th>
      <th style="padding:7px 10px">得分</th><th style="padding:7px 10px">环比</th>
      <th style="padding:7px 10px">主机</th><th style="padding:7px 10px">告警/错误/严重</th>
    </tr>{rows_html}
  </table>
  <h3 style="font-size:14px;margin:16px 0 6px">异常明细（Top {len(top_issues) or '无'}）</h3>
  <table style="border-collapse:collapse;width:100%;font-size:12px">
    <tr style="background:#f3f4f6;text-align:left">
      <th style="padding:6px 10px">级别</th><th style="padding:6px 10px">主机</th>
      <th style="padding:6px 10px">检查项</th><th style="padding:6px 10px">当前值</th>
    </tr>{issues_html}
  </table>
  <h3 style="font-size:14px;margin:16px 0 6px">🤖 AI 整体分析</h3>
  <div style="font-size:12px;line-height:1.8;border:1px solid #e9d5ff;background:#faf5ff;border-radius:8px;padding:12px 14px">
    {digest.ai_overview or ''}
  </div>
</div>
</body>
</html>"""


# ─── 发送 ───────────────────────────────────────────────

async def _send_plan_report(db: Session, plan: ReportPlan, digest: DigestReport,
                            snap: dict) -> List[str]:
    """按 plan.notify_method 多渠道发送；email=HTML 正文，IM=文本摘要。返回触达描述。"""
    from app.services.notify_service import NotifyService
    channels = [c.strip() for c in (plan.notify_method or "").split(",") if c.strip()]
    if not channels:
        logger.info(f"[plan] 计划 {plan.id} 未配置通知渠道，仅生成不发送")
        return []
    label = PERIOD_LABEL.get(plan.period_type, "")
    t = snap["totals"]
    sent: List[str] = []
    if "email" in channels:
        to_list = [x.strip() for x in (plan.notify_target or "").split(",") if x.strip()]
        if to_list and _send_plan_email(db, plan, digest, label):
            sent += [f"email:{x}" for x in to_list]
    im_text = (f"> **计划**: {plan.name}\n\n"
               f"> **平均得分**: {t['avg_score'] if t['avg_score'] is not None else '—'}/100\n\n"
               f"> **模板覆盖**: {t['covered']}/{t['template_count']}\n\n"
               f"> **主机**: {t['total_hosts']} | **问题**: {t['total_issues']}\n\n"
               + (f"> ⚠️ **缺失模板**: {', '.join(snap['missing'])}\n\n" if snap["missing"] else "")
               + f"> **窗口**: {digest.date_start:%m-%d %H:%M} ~ {digest.date_end:%m-%d %H:%M}")
    notify = NotifyService()
    for ch in channels:
        try:
            if ch == "wechat":
                ok = await notify.send_wechat(f"📋 计划{label}: {plan.name}", im_text)
            elif ch == "dingtalk":
                ok = await notify.send_dingtalk(f"📋 计划{label}: {plan.name}", im_text)
            else:
                continue
            if ok:
                sent.append(f"{ch}:ok")
        except Exception as e:
            logger.error(f"[plan] 渠道 {ch} 发送异常: {e}")
    return sent


def _send_plan_email(db: Session, plan: ReportPlan, digest: DigestReport, label: str) -> bool:
    import smtplib
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    from email.utils import formataddr
    from app.models.models import SystemSetting

    def sget(key, default=""):
        row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
        return (row.value if row and row.value else default)

    host, user, password = sget("smtp_host"), sget("smtp_user"), sget("smtp_password")
    if not host or not user:
        logger.warning("[plan] SMTP 未配置，计划报告邮件跳过")
        return False
    port = int(sget("smtp_port", "587") or 587)
    from_addr = sget("smtp_from") or user
    to_list = [x.strip() for x in (plan.notify_target or "").split(",") if x.strip()]
    sys_title = sget("system_title", "Zabbix Patrol")
    msg = MIMEMultipart()
    msg["Subject"] = f"[{sys_title}] {plan.name} · 计划{label}（{digest.date_end:%Y-%m-%d}）"
    msg["From"] = formataddr((sys_title, from_addr))
    msg["To"] = ", ".join(to_list)
    body = digest.report_html or ""
    try:
        from premailer import transform
        body = transform(body)      # CSS 内联，同 v1.2.1 Webmail 兼容修复
    except Exception:
        pass
    msg.attach(MIMEText(body, "html", "utf-8"))
    try:
        server = smtplib.SMTP_SSL(host, port, timeout=30) if port == 465 else smtplib.SMTP(host, port, timeout=30)
        if port != 465:
            server.starttls()
        server.login(user, password)
        server.sendmail(from_addr, to_list, msg.as_string())
        server.quit()
        logger.info(f"[plan] 计划报告邮件已发送: {plan.name} -> {len(to_list)} 人")
        return True
    except Exception as e:
        logger.error(f"[plan] 计划报告邮件发送失败: {e}")
        return False


# ─── 主入口 ─────────────────────────────────────────────

async def generate_plan_report(db: Session, plan: ReportPlan,
                               now: Optional[datetime] = None,
                               manual: bool = False) -> Optional[DigestReport]:
    """生成并发送一份计划报告。返回 DigestReport；判重命中且非手动时返回 None。"""
    now = now or datetime.now()
    start, end, biz = window_for(plan, now)

    existing = db.query(DigestReport).filter(
        DigestReport.period_type == plan.period_type,
        DigestReport.biz_date == biz,
        DigestReport.plan_id == plan.id,
    ).first()
    if existing and not manual:
        logger.info(f"[plan] 计划 {plan.name} {biz} 报告已存在，跳过")
        return None
    if existing and manual:
        db.delete(existing)
        db.flush()

    snap = _collect(db, plan, start, end)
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

    from app.services.ai import digest as ai_digest
    ai_input = _plan_ai_input(plan, snap, categories, start, end)
    ai_overview = await ai_digest.generate_daily_digest_overview(db, ai_input) \
        if (categories or task_ids) else None
    if not ai_overview:
        ai_overview = _fallback_plan_overview(ai_input)

    digest = DigestReport(
        period_type=plan.period_type,
        plan_id=plan.id,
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
    digest.report_html = _render_plan_html(plan, digest, snap, top_issues)
    db.add(digest)
    db.commit()
    db.refresh(digest)

    digest.notify_snapshot = await _send_plan_report(db, plan, digest, snap)
    db.commit()
    logger.info(f"[plan] 计划报告完成: {plan.name} {biz} score={digest.overall_avg_score} "
                f"covered={digest.total_reports}/{len(plan.template_ids or [])} sent={len(digest.notify_snapshot)}")
    return digest
