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
from datetime import datetime, time, timedelta
from html import escape
from typing import List, Optional

from sqlalchemy.orm import Session
from app.services import report_style as rst
from app.services.digest_service import report_end_date, report_window_end_date
from app.services.product_info import get_product_name
from app.services.chain_state import sev_str as _sev_str
from app.services.biz_propagation import node_participates_in_score

from app.models.models import (
    DigestReport, InspectionResult, InspectionTask, InspectionTemplate,
    ReportPlan, Severity, TaskStatus,
)

logger = logging.getLogger(__name__)

from app.services.report_style import PERIOD_LABEL
from app.services.thresholds import format_result_threshold
from app.services.plan_report_collect import (
    SEV_ORDER as _SEV_ORDER,
    _base_check_name,
    _period_series,
    _prev_window,
    _sev_value,
    _template_task_details,
)
from app.services.plan_report_chain import (
    _STATUS_COLOR,
    _STATUS_LABEL,
    _chain_fallback_overview,
    _chain_report_data,
    _chain_resend_data,
    _chain_status_banner,
    _render_chain_plan_html,
)
from app.services.plan_report_render import (
    _fallback_plan_overview,
    _plan_ai_input,
    _render_plan_html,
)
MAX_DETAIL_ATTACHMENT_BYTES = 10 * 1024 * 1024


# ─── 窗口与数据采集 ─────────────────────────────────────

def window_for(plan: ReportPlan, now: datetime, period_type: str | None = None):
    """返回 (date_start, date_end, biz_date)。

    v1.11.0 period_type：本次生成针对的周期轨（None = 最高频已选周期，
    见 plan_service.effective_period）；各窗口语义与单选时代一致。

    daily  : 前一日 00:00 ~ 当日 00:00，biz_date=报告日（发送日）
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
    # daily：前一日完整自然日（08:00 发送 D 日报，覆盖 D-1；biz_date=报告日 D）
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return today - timedelta(days=1), today, now.date()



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


def _collect(db: Session, plan: ReportPlan, start: datetime, end: datetime,
             period_type: Optional[str] = None) -> dict:
    """统计快照：模板行 + 缺失清单 + 合计 + 上周期环比 + 周/月趋势。

    period_type 为空时按旧调用语义视为日报（同长度前置窗口）；生成管线传入真实
    周期，以便周报/月报使用自然周期环比与趋势序列。

    模板行同时保留完整覆盖明细：配置/执行主机及跳过名单、检查项覆盖、
    UNKNOWN（缺失/不支持监控项）逐项明细；仅写入已有 JSON 字段，不改表结构。
    """
    pt = period_type or "daily"
    if (getattr(plan, "target_type", "templates") or "templates") == "all":
        tids = [t.id for t in db.query(InspectionTemplate)
                .filter(InspectionTemplate.enabled == True)  # noqa: E712
                .order_by(InspectionTemplate.id.asc()).all()]
    else:
        tids = [t for t in (plan.template_ids or []) if isinstance(t, int)]
    templates = {
        t.id: t for t in db.query(InspectionTemplate)
        .filter(InspectionTemplate.id.in_(tids or [-1])).all()
    }
    names = {tid: tpl.name for tid, tpl in templates.items()}
    cur = _latest_tasks(db, tids, start, end)

    prev_start, prev_end = _prev_window(pt, start, end)
    prev = _latest_tasks(db, tids, prev_start, prev_end)

    all_daily, all_weekly, run_counts = _period_series(db, tids, start, end)
    daily_series = all_daily if pt in ("weekly", "monthly") else []
    weekly_series = all_weekly if pt in ("weekly", "monthly") else []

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
                InspectionResult.check_type.label("check_type"),
                InspectionResult.check_name.label("check_name"),
                InspectionResult.instance.label("instance"),
                InspectionResult.severity.label("severity"),
                InspectionResult.current_value.label("current_value"),
                InspectionResult.raw_value.label("raw_value"),
                InspectionResult.unit.label("unit"),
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
                "check_type": rr.check_type,
                "check_name": rr.check_name,
                "instance": rr.instance,
                "severity": rr.severity,
                "current_value": rr.current_value,
                "raw_value": rr.raw_value,
                "unit": rr.unit,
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
            "score_detail": getattr(t, "score_detail", None),
            "runs": run_counts.get(tid, 0),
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

    from app.services.host_resource_top import build_host_resource_top
    resource_results = [item for items in results_by_task.values() for item in items]
    host_resource_top = build_host_resource_top(resource_results, limit=5)
    total_runs = sum(run_counts.values()) if run_counts else len(rows)
    return {
        "rows": rows,
        "missing": missing,
        "task_ids": task_ids,
        "host_resource_top": host_resource_top,
        "totals": {
            "template_count": len(tids),
            "covered": len(rows),
            "total_hosts": len(host_ids) + no_result_hosts,
            "total_issues": sum(r["issues"] for r in rows),
            "unknown": sum(int(r.get("unknown") or 0) for r in rows),
            "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
            "run_count": total_runs,
        },
        "prev_period": prev_period,
        "daily_series": daily_series,
        "weekly_series": weekly_series,
        "run_count": total_runs,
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


# ─── 发送 ───────────────────────────────────────────────

async def _send_plan_report_with_retry(db: Session, plan: ReportPlan, digest: DigestReport,
                                       snap: dict, max_attempts: int = 3) -> tuple[List[str], List[str]]:
    """自动重试投递（默认 3 次，指数退避）；每次尝试明细写入 digest.send_attempts。"""
    import asyncio
    attempts = list(getattr(digest, "send_attempts", None) or [])
    sent: List[str] = []
    failed: List[str] = []
    for i in range(max(1, max_attempts)):
        sent, failed = await _send_plan_report(db, plan, digest, snap)
        attempts.append({
            "attempt": len(attempts) + 1,
            "at": datetime.now().isoformat(timespec="seconds"),
            "sent": list(sent),
            "failed": list(failed),
        })
        digest.send_attempts = attempts
        if not failed or sent:
            break
        if i < max_attempts - 1:
            await asyncio.sleep(0.05 * (2 ** i))
    return sent, failed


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
                ok = await notify.send_wechat(
                    f"📋 任务{label}: {plan.name}", im_text,
                    getattr(plan, "wechat_webhook", "") or "")
            else:
                ok = await notify.send_dingtalk(
                    f"📋 任务{label}: {plan.name}", im_text,
                    getattr(plan, "dingtalk_webhook", "") or "")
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
        title, content, channels, plan.notify_target or "",
        wechat_webhook=getattr(plan, "wechat_webhook", "") or "",
        dingtalk_webhook=getattr(plan, "dingtalk_webhook", "") or "")
    if not any(results.values()):
        logger.error(f"[plan] 计划报告投递失败且提醒未送达（渠道不可用）: "
                     f"{plan.name} id={digest.id} {failed}")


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
                "template_count": digest.total_reports or len(plan.template_ids or []),
                "total_hosts": digest.total_hosts or 0,
                "total_issues": digest.total_issues or 0,
            },
            "missing": [],           # 原期缺失清单未持久化，补发摘要不含
            "task_ids": [],
            "rows": digest.trend_json or [],
        }
        sent, failed = await _send_plan_report_with_retry(db, plan, digest, snap, max_attempts=1)
        digest.send_attempts = list(digest.send_attempts or [])
    if sent:
        digest.notify_snapshot = sent
        digest.status = "success"
        logger.warning("[plan] 计划 %s 期 %s 补发成功（原 send_failed）: %s",
                       plan.name, digest.biz_date, sent)
        db.commit()
    else:
        logger.warning("[plan] 计划 %s 期 %s 补发仍失败，保持 send_failed: %s",
                       plan.name, digest.biz_date, failed)
        db.commit()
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

    from app.services.anomaly_service import build_anomaly_summary
    try:
        anomaly_summary = build_anomaly_summary(_cap_results) if _cap_results else None
    except Exception as e:
        logger.warning(f"[plan] 异常汇总失败（已降级）: {e}")
        anomaly_summary = None

    # 七类趋势风险：窗口内任务落库的 TrendRisk（含预测溯源）
    trend_risks = []
    try:
        from app.models.models import TrendRisk
        if snap["task_ids"]:
            trend_risks = [
                {
                    "host_name": r.host_name, "check_name": r.check_name,
                    "trend_type": r.trend_type, "trend_label": r.trend_label,
                    "risk_level": r.risk_level, "current_value": r.current_value,
                    "threshold": r.threshold, "forecast_value": r.forecast_value,
                    "timeleft_days": r.timeleft_days, "source": r.source,
                    "algorithm": r.algorithm, "native_function": r.native_function,
                    "fallback_reason": r.fallback_reason, "confidence": r.confidence,
                    "data_points": r.data_points,
                }
                for r in db.query(TrendRisk).filter(
                    TrendRisk.task_id.in_(snap["task_ids"]),
                ).order_by(TrendRisk.detected_at.desc()).limit(50).all()
            ]
    except Exception as e:
        logger.warning(f"[plan] 趋势风险读取失败（已降级）: {e}")

    from app.services.ai import digest as ai_digest
    ai_input = _plan_ai_input(plan, snap, categories, start, end,
                              period_type=period_type, top_issues=top_issues,
                              capacity_forecasts=capacity_forecasts,
                              anomaly_summary=anomaly_summary,
                              trend_risks=trend_risks)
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
                                           anomaly_summary=anomaly_summary,
                                           trend_risks=trend_risks,
                                           system_title=get_product_name(db))
    from app.services.report_export_service import build_plan_report_json
    digest.report_json = build_plan_report_json(
        plan, digest, snap, top_issues, capacity_forecasts,
        anomaly_summary, trend_risks)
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

    sent, failed = await _send_plan_report_with_retry(db, plan, digest, snap)
    digest.notify_snapshot = sent
    if failed and not sent:
        # 评审 M3：全部渠道失败 = 该期实际丢失，如实标记，页面不再显示假 success
        digest.status = "send_failed"
    db.commit()
    if failed:
        await _alert_plan_send_failure(plan, digest, failed)
    logger.info(f"[plan] 计划报告完成: {plan.name} {biz} score={digest.overall_avg_score} "
                f"covered={digest.total_reports}/{snap['totals']['template_count']} sent={len(sent)}"
                + (f" failed={len(failed)}渠道" if failed else ""))
    return digest


# ─── 业务链计划报告（P2）─────────────────────────────────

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
            "nodes": [{
                **{k: r.get(k) for k in (
                    "name", "status", "score", "score_enabled", "propagate_enabled", "weight",
                    "checks", "issues", "score_checks", "target_type", "host_group_name",
                    "host_count", "abnormal_hosts")},
                "score_participates": node_participates_in_score(r),
            } for r in data["node_rows"]],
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

    snap_at = (getattr(task, "finished_at", None) or getattr(task, "started_at", None)
               or getattr(task, "created_at", None))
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
        # 业务链状态快照：补发/复盘与正式报告同口径（含根节点集合计算出的链状态）。
        # 放进 chain_snapshot 子对象，避免被模板报告分类分析按维度 key 解析。
        category_json={"chain_snapshot": {
            "version": 1,
            "status": {
                "status": status.get("status"),
                "score": status.get("score"),
                "blame_node_id": status.get("blame_node_id"),
                "blame_path": list(status.get("blame_path") or []),
            },
            "node_count": len(data["node_rows"]),
            "impact": [
                {"chain_id": c.get("chain_id"), "chain_name": c.get("chain_name")}
                for c in data.get("impact") or []
            ],
            "snapshot_at": snap_at.isoformat() if snap_at else None,
        }},
    )
    digest.report_html = _render_chain_plan_html(
        plan, digest, data, system_title=get_product_name(db))
    from app.services.report_export_service import build_chain_report_json
    digest.report_json = build_chain_report_json(plan, digest, data)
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
    digest.send_attempts = list(digest.send_attempts or []) + [{
        "attempt": len(digest.send_attempts or []) + 1,
        "at": datetime.now().isoformat(timespec="seconds"),
        "sent": list(sent), "failed": list(failed),
    }]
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
                ok = await notify.send_wechat(
                    f"🔗 业务链{label}: {plan.name}", im_text,
                    getattr(plan, "wechat_webhook", "") or "")
            else:
                ok = await notify.send_dingtalk(
                    f"🔗 业务链{label}: {plan.name}", im_text,
                    getattr(plan, "dingtalk_webhook", "") or "")
            if ok:
                sent.append(f"{ch}:ok")
            else:
                failed.append(f"{ch}: 发送失败或未配置 Webhook")
        except Exception as e:
            logger.error(f"[plan] 渠道 {ch} 发送异常: {e}")
            failed.append(f"{ch}: {e}")
    return sent, failed
