"""APScheduler 调度服务管理"""

import logging
from datetime import datetime

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.jobstores.base import ConflictingIdError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.models.models import ScheduleJob as ScheduleJobModel, InspectionTemplate, SystemSetting, ScheduleType
from app.services.inspector import InspectionEngine

logger = logging.getLogger(__name__)


def _persist_next_run(job_id: int) -> None:
    """将 APScheduler 内存中的 next_run_time 同步回 DB，供前端展示"""
    try:
        aps_job = get_scheduler().get_job(str(job_id))
        if not aps_job or not aps_job.next_run_time:
            return
        db = SessionLocal()
        try:
            sj = db.query(ScheduleJobModel).filter(ScheduleJobModel.id == job_id).first()
            if sj:
                sj.next_run_at = aps_job.next_run_time
                db.commit()
        except Exception:
            db.rollback()
        finally:
            db.close()
    except Exception:
        pass


async def _resolve_zabbix_token(db: Session) -> str:
    """每次执行时动态解析 Zabbix 鉴权凭据：优先 api_token（需校验有效性），
    失效则回退 username+password 登录。

    避免启动时固化 token 导致改凭据后必须重启后端；同时避免"一串坏 api_token
    把自动巡检路径一锅端"——api_token 校验不通过时仍能靠 username/password 救场。
    """
    from app.zabbix.client import ZabbixClient
    api_url = settings.ZABBIX_API_URL
    timeout = settings.ZABBIX_API_TIMEOUT
    url_row = db.query(SystemSetting).filter(SystemSetting.key == "zabbix_api_url").first()
    if url_row and url_row.value:
        api_url = url_row.value
    t = db.query(SystemSetting).filter(SystemSetting.key == "zabbix_api_timeout").first()
    if t and t.value:
        timeout = int(t.value)

    uname = db.query(SystemSetting).filter(SystemSetting.key == "zabbix_username").first()
    pwd = db.query(SystemSetting).filter(SystemSetting.key == "zabbix_password").first()
    apitok = db.query(SystemSetting).filter(SystemSetting.key == "zabbix_api_token").first()

    async def _token_valid(tok: str) -> bool:
        if not tok:
            return False
        try:
            async with ZabbixClient(url=api_url, timeout=timeout) as client:
                client._auth_token = tok
                await client.call("host.get", {"output": ["hostid"], "limit": 1})
            return True
        except Exception as e:
            logger.warning("Zabbix api_token 校验失败，将回退用户名/密码: %s", e)
            return False

    async def _login_userpass() -> str:
        if not (uname and uname.value and pwd is not None and pwd.value):
            return ""
        try:
            async with ZabbixClient(url=api_url, timeout=timeout) as client:
                return await client.login(uname.value, pwd.value)
        except Exception as e:
            logger.warning("动态登录 Zabbix 失败: %s", e)
            return ""

    if apitok and apitok.value and await _token_valid(apitok.value.strip()):
        return apitok.value.strip()
    return await _login_userpass()

_scheduler: AsyncIOScheduler | None = None


def get_scheduler() -> AsyncIOScheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = AsyncIOScheduler()
        _scheduler.start()
    return _scheduler


class SchedulerService:
    """调度任务管理服务"""

    def __init__(self):
        self.scheduler = get_scheduler()

    async def add_job(self, job: ScheduleJobModel):
        if not job.enabled:
            return

        job_id = str(job.id)
        # schedule_type 在 DB 中存为枚举成员（如 ScheduleType.CRON），需取 .value 转为字符串再比较
        st = job.schedule_type.value if isinstance(job.schedule_type, ScheduleType) else job.schedule_type
        if st == "cron" and job.cron_expression:
            trigger = CronTrigger.from_crontab(job.cron_expression)
        elif st == "interval":
            trigger = IntervalTrigger(seconds=job.interval_seconds or 3600)
        else:
            logger.warning(f"不支持的调度类型: {job.schedule_type}")
            return

        try:
            self.scheduler.add_job(
                func=self._execute_inspection,
                trigger=trigger, id=job_id, name=job.name,
                replace_existing=True,
                kwargs={"template_id": job.template_id, "schedule_job_id": job.id},
                misfire_grace_time=300,
            )
            logger.info(f"调度任务已注册: {job.name} (id={job_id})")
            _persist_next_run(job.id)
        except ConflictingIdError:
            logger.warning(f"调度任务 ID 冲突: {job_id}")
        except Exception as e:
            logger.error(f"注册调度任务失败: {e}")

    async def remove_job(self, job_id: int):
        try:
            self.scheduler.remove_job(str(job_id))
            logger.info(f"调度任务已移除: {job_id}")
        except Exception as e:
            logger.warning(f"移除调度任务失败: {e}")

    async def load_all_jobs(self, db: Session):
        jobs = db.query(ScheduleJobModel).filter(ScheduleJobModel.enabled == True).all()
        for job in jobs:
            await self.add_job(job)

    async def pause_job(self, job_id: int):
        try: self.scheduler.pause_job(str(job_id))
        except Exception as e: logger.warning(f"暂停调度任务失败: {e}")

    async def resume_job(self, job_id: int):
        try: self.scheduler.resume_job(str(job_id))
        except Exception as e: logger.warning(f"恢复调度任务失败: {e}")

    def add_periodic_jobs(self):
        """注册独立的周期聚合报告调度（日报/周报/月报各一个全局 job）。

        周期报告不再在「每次巡检执行」时顺手生成，避免双发与重叠；
        改由日终/周末/月末统一触发，遍历启用了对应 report_period 的计划各生成一份。
        """
        specs = [
            ("periodic_daily", "daily", CronTrigger(hour=23, minute=55)),
            ("periodic_weekly", "weekly", CronTrigger(day_of_week="sun", hour=23, minute=55)),
            ("periodic_monthly", "monthly", CronTrigger(day="last", hour=23, minute=55)),
        ]
        for jid, period, trigger in specs:
            try:
                self.scheduler.add_job(
                    func=self._aggregate_periodic_reports,
                    trigger=trigger, id=jid, name=f"周期报告-{period}",
                    replace_existing=True,
                    kwargs={"period": period},
                    misfire_grace_time=3600,
                )
                logger.info(f"周期报告调度已注册: {jid}")
            except ConflictingIdError:
                logger.warning(f"周期报告调度 ID 冲突: {jid}")
            except Exception as e:
                logger.error(f"注册周期报告调度失败: {jid}: {e}")

    @staticmethod
    async def _aggregate_periodic_reports(period: str):
        """日终/周末/月末触发：遍历启用了该 report_period 的计划，各生成一份周期聚合报告。"""
        logger.info(f"周期报告聚合触发: period={period}")
        db = SessionLocal()
        try:
            jobs = db.query(ScheduleJobModel).filter(
                ScheduleJobModel.enabled == True,
                ScheduleJobModel.report_period == period,
            ).all()
            from app.services.report_service import report_service
            for sj in jobs:
                try:
                    ptask, data = report_service.build_periodic_report(
                        db, sj.id, period, config_id=None
                    )
                    # 报告真 AI：生成整段概览并落库（须在生成/发送报告前完成，失败降级）
                    from app.services.ai.overview import generate_overview_for_periodic
                    overview = await generate_overview_for_periodic(db, period, data)
                    if overview:
                        ptask.ai_overview = overview
                        db.commit()
                    await report_service.notify_periodic_report(db, sj, ptask, data)
                except Exception as e:
                    db.rollback()
                    logger.warning(f"周期报告生成失败 schedule={sj.id}: {e}")
        finally:
            db.close()

    async def get_jobs(self) -> list[dict]:
        jobs = self.scheduler.get_jobs()
        return [{"id": job.id, "name": job.name, "next_run_time": job.next_run_time.isoformat() if job.next_run_time else None, "trigger": str(job.trigger),} for job in jobs]

    @staticmethod
    async def _execute_inspection(template_id: int, schedule_job_id: int):
        logger.info(f"定时巡检触发: template_id={template_id}, schedule_job_id={schedule_job_id}")
        db = SessionLocal()
        schedule_job = None
        try:
            template = db.query(InspectionTemplate).filter(InspectionTemplate.id == template_id, InspectionTemplate.enabled == True).first()
            if not template:
                logger.warning(f"模板不存在或已禁用: {template_id}")
                sj = db.query(ScheduleJobModel).filter(ScheduleJobModel.id == schedule_job_id).first()
                if sj:
                    sj.last_run_at = datetime.now()
                    sj.last_run_status = "failed"
                    sj.last_run_error = "模板不存在或已禁用"
                    db.commit()
                return

            # 每次执行动态解析 Zabbix 凭据（避免启动时固化，改凭据无需重启后端）
            token = await _resolve_zabbix_token(db)
            if not token:
                logger.error("未配置有效 Zabbix 凭据，定时巡检无法执行")
                sj = db.query(ScheduleJobModel).filter(ScheduleJobModel.id == schedule_job_id).first()
                if sj:
                    sj.last_run_at = datetime.now()
                    sj.last_run_status = "failed"
                    sj.last_run_error = "未配置有效 Zabbix 凭据"
                    db.commit()
                return

            engine = InspectionEngine(token)
            task = await engine.run(template, db)
            # 双触发编排：engine.run() 后 fire-and-forget 触发 AI 建议生成（主流程不 await）
            from app.services.inspection_service import trigger_ai_suggestions
            trigger_ai_suggestions(task.id)
            # 报告真 AI：先 await 概览落库，确保后续 email / report 能读到 ai_overview；
            # 刀二防护：失败不阻断主流程，报告回退静态概览
            from app.services.ai.overview import generate_overview_for_task
            try:
                await generate_overview_for_task(task.id)
            except Exception as e:
                logger.warning(f"AI 概览生成失败（已降级）task_id={task.id}: {e}")
            # 将任务名称改为巡检计划名称，并记录触发它的调度计划 ID（用于执行历史关联）
            schedule_job = db.query(ScheduleJobModel).filter(ScheduleJobModel.id == schedule_job_id).first()
            if schedule_job:
                task.template_name = schedule_job.name
                task.schedule_job_id = schedule_job.id
                if schedule_job.report_period:
                    task.trigger_type = "scheduled_" + schedule_job.report_period
                else:
                    task.trigger_type = "scheduled"
                db.commit()

            if schedule_job:
                schedule_job.last_run_at = datetime.now()
                schedule_job.last_run_status = "success"
                schedule_job.last_run_error = None
                db.commit()
                _persist_next_run(schedule_job.id)

            # 巡检执行只产出单次报告（InspectionTask）。周期聚合报告（日报/周报/月报）
            # 由独立的日终/周末/月末调度任务统一生成（见 add_periodic_jobs），
            # 避免每次执行都双发。无论是否周期计划，执行完成均推送一行摘要通知。
            if schedule_job:
                try:
                    from app.services.notify_service import NotifyService
                    await NotifyService().dispatch_notify(schedule_job, task)
                except Exception as e:
                    logger.warning(f"巡检结果通知发送失败: {e}")

            logger.info(f"定时巡检完成: task_id={task.id}, score={task.overall_score}")
        except Exception as e:
            logger.exception(f"定时巡检执行失败: {e}")
            try:
                if schedule_job is None:
                    schedule_job = db.query(ScheduleJobModel).filter(ScheduleJobModel.id == schedule_job_id).first()
                if schedule_job:
                    schedule_job.last_run_at = datetime.now()
                    schedule_job.last_run_status = "failed"
                    schedule_job.last_run_error = str(e)[:500]
                    db.commit()
            except Exception:
                pass
        finally:
            db.close()
