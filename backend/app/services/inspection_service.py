"""巡检编排服务 — 从 router 下沉的周期报告 / 通知编排。

使 routers/inspections.run_inspection 仅做参数校验、鉴权与执行，
将「周期报告生成发送 / 非周期一行摘要通知」分支抽离到本模块统一维护。
"""

import asyncio
import logging

from app.models.models import ScheduleJob
from app.services.ai.tasks import enqueue_task_suggestions

logger = logging.getLogger(__name__)

# 持有 fire-and-forget 异步任务的强引用，避免其在执行途中被 GC 回收
# （asyncio.create_task 返回的任务若未被引用，可能在完成后/中途被回收）。
_pending_ai_tasks: set = set()


async def run_inspection_with_notify(db, user, template, task, schedule_job_id=None) -> None:
    """对手动触发的巡检任务做后续编排：周期报告生成发送 / 非周期一行摘要通知。

    本函数仅做编排，不含巡检执行（执行由 InspectionEngine 完成）。
    对应原 routers/inspections.run_inspection 中 schedule_job_id 分支的逻辑，
    与自动定时触发（scheduler_service._execute_inspection）行为保持一致。
    """
    if not schedule_job_id:
        return

    schedule = db.query(ScheduleJob).filter(ScheduleJob.id == schedule_job_id).first()
    if not schedule:
        return

    # 关联计划名称、触发类型与调度 ID，便于前端执行历史按 schedule_job_id 关联
    task.template_name = schedule.name
    task.schedule_job_id = schedule.id
    if schedule.report_period:
        task.trigger_type = "scheduled_" + schedule.report_period
    else:
        task.trigger_type = "scheduled"
    db.commit()

    # 同步更新调度计划的执行状态（last_run_at / last_run_status），
    # 确保手动触发路径与自动定时路径（_execute_inspection）的行为一致，
    # 修复"有执行记录但状态列仍为未执行"的数据不一致。
    from datetime import datetime as dt
    schedule.last_run_at = dt.now()
    schedule.last_run_status = "success"
    schedule.last_run_error = None
    db.commit()

    # 巡检执行只产出单次报告（InspectionTask）。周期聚合报告（日报/周报/月报）
    # 由独立的日终/周末/月末调度任务统一生成（见 scheduler_service.add_periodic_jobs），
    # 避免每次执行都双发。无论是否周期计划，执行完成均推送一行摘要通知。
    try:
        from app.services.notify_service import NotifyService
        await NotifyService().dispatch_notify(schedule, task)
    except Exception as e:
        logger.warning(f"巡检结果通知发送失败: {e}")


def trigger_ai_suggestions(task_id: int) -> None:
    """双触发编排：手动与定时巡检在 engine.run() 后共用。

    fire-and-forget 触发 AI 建议生成（异步后台任务），主流程不 await。
    后台任务自建 SessionLocal，不依赖当前请求事务，AI 失败不影响巡检主流程
    （与刀二防护一致：失败不写 source='ai'）。
    """
    try:
        task = asyncio.create_task(enqueue_task_suggestions(task_id))
        _pending_ai_tasks.add(task)
        # 任务完成后自动移除引用，避免 set 无限增长
        task.add_done_callback(_pending_ai_tasks.discard)
    except Exception as e:
        logger.warning("触发 AI 建议生成失败 task_id=%s: %s", task_id, e)


def trigger_ai_overview(task_id: int) -> None:
    """报告真 AI：engine.run() 后 fire-and-forget 生成整段巡检概览。

    与 trigger_ai_suggestions 共用双触发编排；主流程不 await，
    AI 失败/未开启则概览为空，报告回退静态概览（刀二防护）。
    """
    try:
        from app.services.ai.overview import generate_overview_for_task
        task = asyncio.create_task(generate_overview_for_task(task_id))
        _pending_ai_tasks.add(task)
        task.add_done_callback(_pending_ai_tasks.discard)
    except Exception as e:
        logger.warning("触发 AI 概览生成失败 task_id=%s: %s", task_id, e)
