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
                func=_execute_inspection,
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

    def add_digest_jobs(self):
        """注册综合报告流水线调度（日报/周报/月报各一个全局 job）。

        新报告体系（废弃旧的逐计划周期报告逻辑）：
        - 综合日报：每天 23:55。阶段一为每个启用的 daily 计划生成纯统计子日报
          （不做 AI 分析、不单独发送）；阶段二由 AI 综合汇总当天所有子日报，
          生成一份综合日报并合并发送一封邮件（子日报作 HTML 附件）。
        - 综合周报：每周一 00:30，汇总上一完整自然周的所有综合日报，
          AI 做总体分析 + 详细趋势分析。
        - 综合月报：每月 1 日 00:30，汇总上一完整自然月的所有综合日报。
        """
        specs = [
            ("digest_daily", "daily", CronTrigger(hour=23, minute=55)),
            ("digest_weekly", "weekly", CronTrigger(day_of_week="mon", hour=0, minute=30)),
            ("digest_monthly", "monthly", CronTrigger(day=1, hour=0, minute=30)),
        ]
        for jid, period, trigger in specs:
            try:
                self.scheduler.add_job(
                    func=self._run_digest_safe,
                    trigger=trigger, id=jid, name=f"综合报告-{period}",
                    replace_existing=True,
                    kwargs={"period": period},
                    max_instances=1,
                    coalesce=True,
                    misfire_grace_time=3600,
                )
                logger.info(f"综合报告调度已注册: {jid}")
            except ConflictingIdError:
                logger.warning(f"综合报告调度 ID 冲突: {jid}")
            except Exception as e:
                logger.error(f"注册综合报告调度失败: {jid}: {e}")

    @staticmethod
    async def _run_digest_safe(period: str):
        """综合报告流水线安全包装：独立 Session + 异常兜底。"""
        logger.info(f"综合报告流水线触发: period={period}")
        from app.services.digest_service import run_digest_pipeline
        db = SessionLocal()
        try:
            await run_digest_pipeline(db, period, manual=False)
        except Exception as e:
            db.rollback()
            logger.error(f"综合报告({period})执行失败: {e}")
        finally:
            db.close()

    async def get_jobs(self) -> list[dict]:
        jobs = self.scheduler.get_jobs()
        return [{"id": job.id, "name": job.name, "next_run_time": job.next_run_time.isoformat() if job.next_run_time else None, "trigger": str(job.trigger),} for job in jobs]

async def _notify_exec_failure(schedule_job_id: int, error: str) -> None:
    """执行失败一行提醒：仅当任务归属某个启用的汇总分析计划、且系统未关闭
    exec_fail_notify 时，按该计划的通知渠道发送。成功执行不再有任何通知。"""
    try:
        db = SessionLocal()
        try:
            from app.models.models import SystemSetting, ReportPlan
            row = db.query(SystemSetting).filter(SystemSetting.key == "exec_fail_notify").first()
            if row and (row.value or "").lower() == "false":
                return
            job = db.query(ScheduleJobModel).filter(ScheduleJobModel.id == schedule_job_id).first()
            if not job or not job.plan_id:
                return
            plan = db.query(ReportPlan).filter(ReportPlan.id == job.plan_id).first()
            if not plan or not plan.enabled:
                return
            from app.services.notify_service import NotifyService
            await NotifyService().send_exec_failure(plan, job.name, error)
        finally:
            db.close()
    except Exception as e:
        logger.warning(f"执行失败提醒发送异常: {e}")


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
                await _notify_exec_failure(schedule_job_id, "模板不存在或已禁用")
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
                await _notify_exec_failure(schedule_job_id, "未配置有效 Zabbix 凭据")
                return

            engine = InspectionEngine(token)
            task = await engine.run(template, db)
            # v1.5.0 P4：单次巡检不再触发任何 AI（建议/概览），报告统一由计划/综合层做一次性 AI
            # 将任务名称改为巡检计划名称，并记录触发它的调度计划 ID（用于执行历史关联）
            schedule_job = db.query(ScheduleJobModel).filter(ScheduleJobModel.id == schedule_job_id).first()
            if schedule_job:
                task.template_name = schedule_job.name
                task.schedule_job_id = schedule_job.id
                task.trigger_type = "scheduled"
                db.commit()

            if schedule_job:
                schedule_job.last_run_at = datetime.now()
                schedule_job.last_run_status = "success"
                schedule_job.last_run_error = None
                db.commit()
                _persist_next_run(schedule_job.id)

            # v1.5.0 P4：成功不再发送执行期通知（完整报告由汇总分析计划统一发送）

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
            await _notify_exec_failure(schedule_job_id, str(e)[:200])
        finally:
            db.close()
