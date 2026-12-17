"""巡检编排服务 — 手动触发后的执行记录关联与调度状态同步。

v1.5.0 P4 精简：单次巡检报告全面去 AI（AI 分析统一上移到计划报告/全局综合报告，
由 plan_report_service / digest_service 负责），本模块不再触发：
- AI 逐检查项建议生成（trigger_ai_suggestions，随子建议链路删除）
- 单次报告 AI 概览（trigger_ai_overview，随 ai/overview.py 删除）
- 每次执行一封的详细报告邮件（dispatch_notify 已废除，完整报告由计划发送；
  执行失败提醒见 scheduler_service._notify_exec_failure）
"""

import logging

from app.models.models import ScheduleJob, TaskStatus

logger = logging.getLogger(__name__)


async def run_inspection_with_notify(db, user, template, task, schedule_job_id=None) -> None:
    """手动触发巡检的后续编排：关联执行历史归属 + 同步调度状态。不做通知。"""
    if not schedule_job_id:
        return

    schedule = db.query(ScheduleJob).filter(ScheduleJob.id == schedule_job_id).first()
    if not schedule:
        return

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
        schedule.last_run_error = (task.error_message or "巡检执行失败")[:500]
    db.commit()
