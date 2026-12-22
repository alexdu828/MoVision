"""汇总分析计划编排（v1.5.0 P2）。

职责：
- ensure_plan_jobs：计划保存后，为其 template_ids 自动创建/更新执行任务
  （ScheduleJob.plan_id 回填），cron = 发送时刻 - exec_lead_minutes，
  多模板按 +2min 错峰；已移除的模板对应任务禁用（不删除，保执行历史）。
- normalize_periods / effective_period：多选汇总周期归一与最高频周期选取（v1.11.0）。
- cycle_send_trigger / register_plan_send_job：按已选周期逐周期注册报告发送 job。
- 调度注册/反注册辅助（供路由与启动装载复用）。

设计文档：docs/汇总分析计划改造方案.md §4.1
"""

import logging
import re
from datetime import datetime, timedelta
from typing import List, Optional

from sqlalchemy.orm import Session

from app.models.models import (
    InspectionTemplate, ReportPlan, ScheduleJob, ScheduleType,
)

logger = logging.getLogger(__name__)

# day_of_week 语义：0=周一 … 6=周日（与既有综合周报 "mon" 口径一致，非 crontab 的 0=周日）
_DOW_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _send_time_minutes(send_time: str) -> int:
    h, m = (int(x) for x in (send_time or "08:00").split(":"))
    return h * 60 + m


def _days(val, default: list[int]) -> list[int]:
    """发送日字段归一：兼容标量（旧数据/测试直构）与列表，去重排序。"""
    if val is None:
        return default
    if isinstance(val, int):
        return [val]
    days = [int(v) for v in val if isinstance(v, (int, str)) and str(v).isdigit()]
    return sorted(set(days)) or default


# v1.11.0 汇总周期多选：periods JSON 列的归一与选取
_PERIOD_PRIORITY = {"daily": 0, "weekly": 1, "monthly": 2}
_TIME_RE = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


def normalize_periods(plan) -> list[dict]:
    """把任务的 periods 字段归一为 [{type, send_time, days}]（按类型去重，先见优先）。

    对历史/脏数据宽容（输出面永不 500）：非法类型丢弃、缺失字段取默认；
    daily 的 days 恒空；weekly/monthly 空或全非法时回落旧单选默认 [0]/[1]。
    返回按频率优先级排序（daily > weekly > monthly），首元素即最高频周期。
    """
    raw = getattr(plan, "periods", None) or []
    if isinstance(raw, dict):
        raw = [raw]
    out: list[dict] = []
    seen: set = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        ptype = item.get("type")
        if ptype not in _PERIOD_PRIORITY or ptype in seen:
            continue
        seen.add(ptype)
        send_time = str(item.get("send_time") or "08:00")
        if not _TIME_RE.fullmatch(send_time):
            send_time = "08:00"
        days = _days(item.get("days"), [])
        if ptype == "weekly":
            days = [d for d in days if 0 <= d <= 6] or [0]
        elif ptype == "monthly":
            days = [d for d in days if 1 <= d <= 28] or [1]
        else:
            days = []
        out.append({"type": ptype, "send_time": send_time, "days": days})
    out.sort(key=lambda p: _PERIOD_PRIORITY[p["type"]])
    return out


def effective_period(plan) -> dict:
    """最高频已选周期（daily > weekly > monthly），执行任务（ScheduleJob）据此编排。

    多周期并存时执行任务只有一条 cron——按最高频周期执行即可覆盖低频周期的
    数据窗口（周报/月报为周期累计口径，取窗口内最新数据仍然有效）；
    报告发送 job 按周期逐个独立注册（register_plan_send_job），不受此收敛影响。
    """
    periods = normalize_periods(plan)
    return periods[0] if periods else {"type": "daily", "send_time": "08:00", "days": []}


def exec_cron_for(plan: ReportPlan, index: int) -> str:
    """第 index 个模板的执行 cron：发送时刻 - 提前量 + 2*index 分钟错峰。

    v1.11.0 按最高频已选周期排程（effective_period：daily > weekly > monthly）：
    daily → 每天执行；weekly → 各发送日执行；monthly → 各发送日执行。
    v1.10.1 M2 跨零点（raw < 0，即发送时刻 - 提前量 + 错峰 < 00:00）：执行落在
    前一日——weekly 星期几前移一天（周一发送 → 周日执行）、monthly 日期前移一天
    （1 号无法前移，由 validate_plan_schedule 在保存时拦截）；daily 无星期概念，
    仅取时刻（窗口语义按执行日当天覆盖）。
    错峰偏移封顶为提前量 - 1 分钟：模板数较多/提前量较小时，最后一个模板仍保证
    在发送前至少 1 分钟执行，不会排到发送之后导致报告漏掉该模板。
    """
    period = effective_period(plan)
    lead = plan.exec_lead_minutes or 60
    offset = min(2 * index, max(0, lead - 1))
    raw = _send_time_minutes(period["send_time"]) - lead + offset
    wrap = raw < 0
    hh, mm = divmod(raw % (24 * 60), 60)
    if period["type"] == "weekly":
        dows = ",".join(_DOW_NAMES[(d - 1) % 7 if wrap else d] for d in period["days"])
        return f"{mm} {hh} * * {dows}"
    if period["type"] == "monthly":
        doms = ",".join(str(d - 1 if wrap else d) for d in period["days"])
        return f"{mm} {hh} {doms} * *"
    return f"{mm} {hh} * * *"


def validate_plan_schedule(periods, target_type: str,
                           exec_lead_minutes: Optional[int]) -> Optional[str]:
    """保存时调度配置预校验（评审 M2）。返回错误消息，通过返回 None。

    periods：周期列表（原始 JSON / PeriodConfig dump 均可，只读 type/send_time/days）。
    跨零点执行（发送时刻 - 提前量 < 00:00）对 daily（窗口=执行日当天）/

    weekly（cron 星期前移一天）/ monthly 日期≥2（cron 日期前移一天）均已正确处理；
    唯一例外是 monthly 1 号 + 跨零点：执行应落在上月最后一天，cron 无法表达 →
    明确拒绝（v1.11.0：对每个已选 monthly 周期逐一检查）。
    chain 任务无独立执行任务（巡检由发送 job 内联触发），不受此限制。
    """
    if target_type in ("chain", "all"):
        return None
    for p in periods or []:
        if not isinstance(p, dict) or p.get("type") != "monthly":
            continue
        if _send_time_minutes(p.get("send_time") or "08:00") - (exec_lead_minutes or 60) >= 0:
            continue
        if 1 in _days(p.get("days"), [1]):
            return ("发送时刻减执行提前量跨零点，且月报发送日含 1 号——执行需落在上月最后一天，"
                    "cron 无法表达；请调整该周期的发送时刻（不早于执行提前量）或移除 1 号发送日")
    return None


def ensure_plan_jobs(db: Session, plan: ReportPlan) -> List[ScheduleJob]:
    """幂等编排计划下执行任务。返回当前应启用的任务列表。

    target_type=all 不绑定固定模板，不创建按模板执行任务（由全局采集 job 负责）。
    """
    if (getattr(plan, "target_type", "templates") or "templates") == "all":
        tids = []
    else:
        tids = [t for t in (plan.template_ids or []) if isinstance(t, int)]
    tpl_map = {
        t.id: t for t in db.query(InspectionTemplate)
        .filter(InspectionTemplate.id.in_(tids or [-1])).all()
    }
    wanted = []
    for i, tid in enumerate(tids):
        tpl = tpl_map.get(tid)
        cron = exec_cron_for(plan, i)
        name = f"{plan.name}·{tpl.name if tpl else tid}"
        job = db.query(ScheduleJob).filter(
            ScheduleJob.plan_id == plan.id,
            ScheduleJob.template_id == tid,
        ).first()
        if job is None:
            job = ScheduleJob(
                name=name, template_id=tid, plan_id=plan.id,
                schedule_type=ScheduleType.CRON, cron_expression=cron,
                enabled=bool(plan.enabled),
            )
            db.add(job)
        else:
            job.name = name
            job.cron_expression = cron
            job.schedule_type = ScheduleType.CRON
            job.enabled = bool(plan.enabled)
            job.retire_pending = False
        wanted.append(job)
    # 计划中已移除的模板：旧执行任务双跑一个周期后自动停用（避免立即停用造成
    # 报告窗口出现无数据缺口）；计划停用则立即停用。
    stale = db.query(ScheduleJob).filter(
        ScheduleJob.plan_id == plan.id,
    ).all()
    for j in stale:
        if j in wanted:
            continue
        if not plan.enabled:
            j.enabled = False
            j.retire_pending = False
        elif j.enabled:
            j.retire_pending = True
    db.commit()
    for j in wanted:
        db.refresh(j)
    return wanted


def detach_plan_jobs(db: Session, plan_id: int) -> List[int]:
    """删除计划前摘离其执行任务：禁用 + plan_id 置空（避免外键阻塞删除）。

    任务行保留（执行历史 InspectionTask.schedule_job_id 仍指向它们），
    摘离后成为「独立任务」，可在明细里自行删除。返回受影响任务 ID。
    """
    jobs = db.query(ScheduleJob).filter(ScheduleJob.plan_id == plan_id).all()
    ids = [j.id for j in jobs]
    for j in jobs:
        j.enabled = False
        j.retire_pending = False
        j.plan_id = None
    db.commit()
    return ids


# ─── 调度器对接 ─────────────────────────────────────────

async def reschedule_plan(db: Session, plan: ReportPlan) -> None:
    """执行任务落库后同步 APScheduler：新增/更新 wanted、移除已禁用。"""
    from app.services.scheduler_service import SchedulerService
    svc = SchedulerService()
    jobs = ensure_plan_jobs(db, plan)
    active_ids = {j.id for j in jobs}
    # 旧执行任务在 retire_pending 期间保持注册，跑完一个周期后由执行回调停用
    for j in db.query(ScheduleJob).filter(ScheduleJob.plan_id == plan.id).all():
        if j.enabled and j.retire_pending:
            active_ids.add(j.id)
    # 该计划下所有历史上曾注册过的任务（含刚被禁用的）统一对账
    all_jobs = db.query(ScheduleJob).filter(ScheduleJob.plan_id == plan.id).all()
    for j in all_jobs:
        if j.id not in active_ids or not j.enabled:
            await svc.remove_job(j.id)
    for j in jobs:
        if j.enabled:
            await svc.add_job(j)


async def unregister_plan_jobs(db: Session, plan_id: int) -> None:
    """摘离计划关联的巡检执行任务（禁用作废任务并从调度器移除，保留执行历史）。"""
    from app.services.scheduler_service import SchedulerService
    svc = SchedulerService()
    for jid in detach_plan_jobs(db, plan_id):
        await svc.remove_job(jid)


def cycle_send_trigger(period: dict):
    """单个周期的报告发送 job CronTrigger（v1.11.0 多周期：每周期一个 job）。"""
    from apscheduler.triggers.cron import CronTrigger
    hh, mm = divmod(_send_time_minutes(period.get("send_time") or "08:00"), 60)
    if period.get("type") == "weekly":
        dows = ",".join(_DOW_NAMES[d] for d in _days(period.get("days"), [0]))
        return CronTrigger(day_of_week=dows, hour=hh, minute=mm)
    if period.get("type") == "monthly":
        doms = ",".join(str(d) for d in _days(period.get("days"), [1]))
        return CronTrigger(day=doms, hour=hh, minute=mm)
    return CronTrigger(hour=hh, minute=mm)


def _send_job_id(plan_id: int, ptype: str = "") -> str:
    """发送 job 的调度器 id：历史单 job（plan_report_{id}）与按周期 id 并存，清理用。"""
    return f"plan_report_{plan_id}" + (f"_{ptype}" if ptype else "")


def register_plan_send_job(plan: ReportPlan) -> int:
    """按已选周期逐个注册报告发送 job（v1.11.0 多周期），返回成功注册数。

    注册前先移除历史单 job id 与全部周期 id，周期缩减/切换后不残留旧调度。
    """
    from app.services.report_style import PERIOD_LABEL
    from app.services.scheduler_service import get_scheduler
    svc = get_scheduler()
    for ptype in ("", "daily", "weekly", "monthly"):
        try:
            svc.remove_job(_send_job_id(plan.id, ptype))
        except Exception:
            pass
    n = 0
    for p in normalize_periods(plan):
        try:
            svc.add_job(
                func=_run_plan_safe,
                trigger=cycle_send_trigger(p),
                id=_send_job_id(plan.id, p["type"]),
                name=f"任务报告-{plan.name}·{PERIOD_LABEL.get(p['type'], p['type'])}",
                replace_existing=True,
                kwargs={"plan_id": plan.id, "period_type": p["type"]},
                max_instances=1,
                coalesce=True,
                misfire_grace_time=3600,
            )
            n += 1
        except Exception as e:
            logger.error(f"任务报告调度注册失败 plan={plan.id} period={p['type']}: {e}")
    return n


def unregister_plan_send_job(plan_id: int) -> None:
    """从调度器移除该任务的全部报告发送 job（含历史单 job id；停用/删除时调用）。"""
    from app.services.scheduler_service import get_scheduler
    svc = get_scheduler()
    for ptype in ("", "daily", "weekly", "monthly"):
        try:
            svc.remove_job(_send_job_id(plan_id, ptype))
        except Exception:
            pass


async def _run_plan_safe(plan_id: int, period_type: Optional[str] = None):
    """调度安全包装：独立 Session + 异常兜底，与综合报告同风格。

    period_type：本 job 负责的周期轨（v1.11.0 每周期一个发送 job）；
    None（历史 id 兜底）时由 generate_plan_report 取最高频已选周期。
    """
    from app.database import SessionLocal
    from app.services.plan_report_service import generate_plan_report
    logger.info(f"任务报告调度触发: plan_id={plan_id} period={period_type or 'auto'}")
    db = SessionLocal()
    plan_name = f"计划#{plan_id}"
    try:
        plan = db.query(ReportPlan).filter(ReportPlan.id == plan_id).first()
        if not plan or not plan.enabled:
            return
        plan_name = plan.name
        await generate_plan_report(db, plan, manual=False, period_type=period_type)
    except Exception as e:
        db.rollback()
        logger.exception(f"任务报告({plan_id})生成失败: {e}")
        # M4：计划报告生成失败必须走告警通道，不能静默
        try:
            from app.services.scheduler_service import notify_plan_failure
            await notify_plan_failure(plan_id, f"{plan_name} 报告生成", str(e))
        except Exception as ne:
            logger.warning(f"任务报告失败提醒发送异常: {ne}")
    finally:
        db.close()


def load_all_plan_jobs(db: Session) -> int:
    """启动装载：为所有启用任务按其已选周期注册发送 job。返回注册 job 数。"""
    plans = db.query(ReportPlan).filter(ReportPlan.enabled == True).all()
    n = 0
    for p in plans:
        n += register_plan_send_job(p)
    if n:
        logger.info(f"任务报告调度已加载: {n} 个 job（{len(plans)} 个任务）")
    return n
