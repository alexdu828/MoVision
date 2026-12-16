"""汇总分析计划编排（v1.5.0 P2）。

职责：
- ensure_plan_jobs：计划保存后，为其 template_ids 自动创建/更新执行任务
  （ScheduleJob.plan_id 回填），cron = 发送时刻 - exec_lead_minutes，
  多模板按 +2min 错峰；已移除的模板对应任务禁用（不删除，保执行历史）。
- plan_send_trigger：计划到点生成并发送计划报告的调度入口。
- 调度注册/反注册辅助（供路由与启动装载复用）。

设计文档：docs/汇总分析计划改造方案.md §4.1
"""

import logging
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
    h, m = (int(x) for x in (send_time or "18:30").split(":"))
    return h * 60 + m


def _days(val, default: list[int]) -> list[int]:
    """发送日字段归一：兼容标量（旧数据/测试直构）与列表，去重排序。"""
    if val is None:
        return default
    if isinstance(val, int):
        return [val]
    days = [int(v) for v in val if isinstance(v, (int, str)) and str(v).isdigit()]
    return sorted(set(days)) or default


def exec_cron_for(plan: ReportPlan, index: int) -> str:
    """第 index 个模板的执行 cron：发送时刻 - 提前量 + 2*index 分钟错峰。

    daily    →  每天执行
    weekly   →  发送日列表（可多选，如周三、周五）各自执行
    monthly  →  发送日列表（几号，可多选）各自执行
    v1.10.1 M2 跨零点（raw < 0，即发送时刻 - 提前量 + 错峰 < 00:00）：执行落在
    前一日——weekly 星期几前移一天（周一发送 → 周日执行）、monthly 日期前移一天
    （1 号无法前移，由 validate_plan_schedule 在保存时拦截）；daily 无星期概念，
    仅取时刻（窗口语义已按“前一自然日”覆盖前一日执行）。
    """
    raw = _send_time_minutes(plan.send_time) - (plan.exec_lead_minutes or 60) + 2 * index
    wrap = raw < 0
    hh, mm = divmod(raw % (24 * 60), 60)
    if plan.period_type == "weekly":
        dows = ",".join(_DOW_NAMES[(d - 1) % 7 if wrap else d]
                        for d in _days(plan.day_of_week, [0]))
        return f"{mm} {hh} * * {dows}"
    if plan.period_type == "monthly":
        doms = ",".join(str(d - 1 if wrap else d) for d in _days(plan.day_of_month, [1]))
        return f"{mm} {hh} {doms} * *"
    return f"{mm} {hh} * * *"


def validate_plan_schedule(period_type: str, target_type: str, send_time: str,
                           exec_lead_minutes: Optional[int], day_of_month) -> Optional[str]:
    """保存时调度配置预校验（评审 M2）。返回错误消息，通过返回 None。

    跨零点执行（发送时刻 - 提前量 < 00:00）对 daily（窗口=前一自然日）/
    weekly（cron 星期前移一天）/ monthly 日期≥2（cron 日期前移一天）均已正确处理；
    唯一例外是 monthly 1 号 + 跨零点：执行应落在上月最后一天，cron 无法表达 →
    明确拒绝，避免产生“看似正常却永远没数据”的计划。
    chain 计划无独立执行任务（巡检由发送 job 内联触发），不受此限制。
    """
    if target_type == "chain":
        return None
    if period_type != "monthly" or _send_time_minutes(send_time) - (exec_lead_minutes or 60) >= 0:
        return None
    if 1 in _days(day_of_month, [1]):
        return ("发送时刻减执行提前量跨零点，且月报发送日含 1 号——执行需落在上月最后一天，"
                "cron 无法表达；请调整发送时刻（不早于执行提前量）或移除 1 号发送日")
    return None


def ensure_plan_jobs(db: Session, plan: ReportPlan) -> List[ScheduleJob]:
    """幂等编排计划下执行任务。返回当前应启用的任务列表。"""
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
        wanted.append(job)
    # 计划中已移除的模板：禁用其任务（保留行以维持执行历史归属）
    stale = db.query(ScheduleJob).filter(
        ScheduleJob.plan_id == plan.id,
    ).all()
    for j in stale:
        if j not in wanted and j.enabled:
            j.enabled = False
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


def plan_send_trigger(plan: ReportPlan):
    """计划报告发送 job 的 CronTrigger（多发送日逗号列表）。"""
    from apscheduler.triggers.cron import CronTrigger
    hh, mm = divmod(_send_time_minutes(plan.send_time), 60)
    if plan.period_type == "weekly":
        dows = ",".join(_DOW_NAMES[d] for d in _days(plan.day_of_week, [0]))
        return CronTrigger(day_of_week=dows, hour=hh, minute=mm)
    if plan.period_type == "monthly":
        doms = ",".join(str(d) for d in _days(plan.day_of_month, [1]))
        return CronTrigger(day=doms, hour=hh, minute=mm)
    return CronTrigger(hour=hh, minute=mm)


def register_plan_send_job(plan: ReportPlan) -> bool:
    """注册（或替换）计划的发送 job。"""
    from apscheduler.jobstores.base import ConflictingIdError
    from app.services.scheduler_service import get_scheduler
    try:
        get_scheduler().add_job(
            func=_run_plan_safe,
            trigger=plan_send_trigger(plan),
            id=f"plan_report_{plan.id}",
            name=f"计划报告-{plan.name}",
            replace_existing=True,
            kwargs={"plan_id": plan.id},
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )
        return True
    except Exception as e:
        logger.error(f"计划报告调度注册失败 plan={plan.id}: {e}")
        return False


def unregister_plan_send_job(plan_id: int) -> None:
    """从调度器移除该计划的报告发送 job（计划停用/删除时调用；报告历史保留）。"""
    from app.services.scheduler_service import get_scheduler
    try:
        get_scheduler().remove_job(f"plan_report_{plan_id}")
    except Exception:
        pass


async def _run_plan_safe(plan_id: int):
    """调度安全包装：独立 Session + 异常兜底，与综合报告同风格。"""
    from app.database import SessionLocal
    from app.services.plan_report_service import generate_plan_report
    logger.info(f"计划报告调度触发: plan_id={plan_id}")
    db = SessionLocal()
    try:
        plan = db.query(ReportPlan).filter(ReportPlan.id == plan_id).first()
        if not plan or not plan.enabled:
            return
        await generate_plan_report(db, plan, manual=False)
    except Exception as e:
        db.rollback()
        logger.error(f"计划报告({plan_id})生成失败: {e}")
    finally:
        db.close()


def load_all_plan_jobs(db: Session) -> int:
    """启动装载：注册所有启用计划的发送 job。返回注册数。"""
    plans = db.query(ReportPlan).filter(ReportPlan.enabled == True).all()
    n = sum(1 for p in plans if register_plan_send_job(p))
    if n:
        logger.info(f"计划报告调度已加载: {n} 个计划")
    return n
