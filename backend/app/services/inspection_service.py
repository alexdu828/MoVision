"""巡检编排服务 — 手动/定时巡检完成后的 AI 与调度状态同步。

单次巡检完成后：
- 同步生成报告 AI 概览（失败/未配置写入静态汇总）；
- fire-and-forget 触发问题 AI 建议批处理（独立 Session，不阻塞主流程）。
"""

import asyncio
import logging

from app.models.models import InspectionResult, ScheduleJob, TaskStatus

logger = logging.getLogger(__name__)

# 持有 fire-and-forget 异步任务的强引用，避免执行途中被 GC 回收。
_pending_ai_tasks: set = set()


def trigger_ai_suggestions(task_id: int) -> None:
    """异步触发问题建议生成；自建 Session，失败不影响巡检主流程。"""
    try:
        from app.services.ai.tasks import enqueue_task_suggestions

        task = asyncio.create_task(enqueue_task_suggestions(task_id))
        _pending_ai_tasks.add(task)
        task.add_done_callback(_pending_ai_tasks.discard)
    except Exception as e:
        logger.warning("触发 AI 问题建议生成失败 task_id=%s: %s", task_id, e)


async def generate_inspection_ai(db, task) -> None:
    """为已完成的单次巡检生成报告 AI 概览，并异步触发问题建议。"""
    if task is None or task.status != TaskStatus.COMPLETED:
        return
    try:
        from app.services.ai.config import load_ai_config
        from app.services.ai.overview import generate_task_overview

        cfg = load_ai_config(db)
        results = db.query(InspectionResult).filter(
            InspectionResult.task_id == task.id,
        ).all()
        await generate_task_overview(db, task, results)
        if cfg and cfg["use_suggestions"]:
            trigger_ai_suggestions(task.id)
    except Exception as e:
        logger.warning("单次巡检 AI 概览编排失败 task_id=%s: %s", getattr(task, "id", None), e)


async def run_inspection_with_notify(db, user, template, task, schedule_job_id=None) -> None:
    """手动触发巡检的后续编排：关联执行历史归属 + 同步调度状态 + 单次 AI。"""
    if schedule_job_id:
        schedule = db.query(ScheduleJob).filter(ScheduleJob.id == schedule_job_id).first()
        if schedule:
            # 关联计划名称与调度 ID，便于前端执行历史按 schedule_job_id 关联
            task.template_name = schedule.name
            task.schedule_job_id = schedule.id
            task.trigger_type = "scheduled"

            # 同步更新调度任务的执行状态，修复"有执行记录但状态列仍为未执行"的不一致；
            # engine.run 内部会吞掉运行期异常并返回 FAILED，必须按真实状态回写，不能一律成功。
            from datetime import datetime as dt
            schedule.last_run_at = dt.now()
            if task.status == TaskStatus.COMPLETED:
                schedule.last_run_status = "success"
                schedule.last_run_error = None
            else:
                schedule.last_run_status = "failed"
                schedule.last_run_error = ((task.error_message or "").strip() or "巡检执行失败")[:500]
            db.commit()

    await generate_inspection_ai(db, task)
