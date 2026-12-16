"""APScheduler 调度服务管理"""

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.jobstores.base import ConflictingIdError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.models.models import (
    ScheduleJob as ScheduleJobModel, InspectionTemplate, SystemSetting,
    ScheduleType, TaskStatus,
)
from app.services.inspector import InspectionEngine

logger = logging.getLogger(__name__)


def _load_digest_settings() -> dict:
    """读取全局报告调度配置（DB 覆盖默认，异常回落默认值）。

    v1.9.0：全局日报已下线，仅周报/月报可调度。
    """
    from app.routers.settings import DEFAULT_SETTINGS
    cfg = {k: DEFAULT_SETTINGS[k] for k in
           ("digest_weekly_day", "digest_weekly_time",
            "digest_monthly_day", "digest_monthly_time")}
    try:
        from app.models.models import SystemSetting
        db = SessionLocal()
        try:
            rows = db.query(SystemSetting).filter(SystemSetting.key.in_(list(cfg))).all()
            for r in rows:
                if r.value:
                    cfg[r.key] = r.value
        finally:
            db.close()
    except Exception as e:
        logger.warning(f"读取全局报告调度配置失败，用默认值: {e}")
    return cfg


def digest_job_specs(cfg: dict) -> list:
    """(job_id, period, CronTrigger) 列表；纯函数便于单测。

    v1.9.0：全局日报下线，仅注册周报/月报两个 job。
    """
    def hm(v, dh, dm):
        """解析 HH:MM → (时, 分)；非法值回落调用方默认。"""
        try:
            h, m = (int(x) for x in str(v).split(":"))
            return h, m
        except Exception:
            return dh, dm
    weh, wem = hm(cfg.get("digest_weekly_time"), 0, 30)
    moh, mom = hm(cfg.get("digest_monthly_time"), 0, 30)
    try:
        wd = int(cfg.get("digest_weekly_day", 0)) % 7
    except (TypeError, ValueError):
        wd = 0
    try:
        md = min(max(int(cfg.get("digest_monthly_day", 1)), 1), 28)
    except (TypeError, ValueError):
        md = 1
    dow_names = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    return [
        ("digest_weekly", "weekly", CronTrigger(day_of_week=dow_names[wd], hour=weh, minute=wem)),
        ("digest_monthly", "monthly", CronTrigger(day=md, hour=moh, minute=mom)),
    ]


def validate_schedule_input(schedule_type: str, cron_expression: str | None,
                            interval_seconds: int | None) -> str | None:
    """调度参数预校验（评审 M5）：返回错误信息，None 表示合法。

    cron 用与注册路径完全相同的 CronTrigger.from_crontab 解析，保证校验口径与
    实际注册行为一致；调度类型仅支持 cron/interval（与 SchedulerService.add_job
    的分支一致），其余（含遗留枚举值 once）一律拒绝——此前非法输入可入库，
    注册时才抛错，产出"列表里有、永不触发"的僵尸任务。
    interval 仅拦负数（0/None 沿用注册路径的 3600 兜底语义）。
    """
    st = getattr(schedule_type, "value", schedule_type)
    if st not in ("cron", "interval"):
        return f"不支持的调度类型 {st!r}（仅支持 cron / interval）"
    if st == "cron":
        expr = (cron_expression or "").strip()
        if not expr:
            return "cron 调度必须提供 cron_expression"
        try:
            CronTrigger.from_crontab(expr)
        except Exception as e:
            return f"非法 cron 表达式 {expr!r}：{e}"
    else:
        if interval_seconds is not None and interval_seconds < 0:
            return f"interval_seconds 不能为负数（当前 {interval_seconds}）"
    return None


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


async def _resolve_zabbix_conn(db: Session) -> tuple[str, str, int, bool]:
    """每次执行时动态解析 Zabbix 连接（避免启动时固化，改凭据无需重启后端）。

    复用 get_zabbix_client 唯一解析入口（API Token 校验失败自动回退用户名/密码）；
    无可用凭据时返回空 token，由调用方落失败状态。
    """
    from app.routers.auth import get_zabbix_client
    try:
        client = await get_zabbix_client()
    except Exception as e:
        logger.warning("定时巡检解析 Zabbix 凭据失败: %s", e)
        return "", settings.ZABBIX_API_URL, settings.ZABBIX_API_TIMEOUT, settings.ZABBIX_VERIFY_SSL
    return client._auth_token, client.url, client.timeout, client.verify


_scheduler: AsyncIOScheduler | None = None


def _build_scheduler() -> AsyncIOScheduler:
    """构造调度器；时区显式绑定 settings.APP_TIMEZONE（评审 C2）。

    APS 默认取系统本地时区——容器缺 tzdata 时静默漂移到 UTC，CronTrigger 触发时刻整体
    错位 8 小时。显式绑定后触发时区与应用时区契约（biz_date/报告窗口）恒一致。
    """
    return AsyncIOScheduler(timezone=ZoneInfo(settings.APP_TIMEZONE))


def get_scheduler() -> AsyncIOScheduler:
    """获取进程级 AsyncIOScheduler 单例（首次调用即启动）。"""
    global _scheduler
    if _scheduler is None:
        _scheduler = _build_scheduler()
        _scheduler.start()
    return _scheduler


class SchedulerService:
    """调度任务管理服务"""

    def __init__(self):
        self.scheduler = get_scheduler()

    async def add_job(self, job: ScheduleJobModel):
        """按 DB 行注册巡检执行 job（仅支持 cron/interval）。

        评审 M5：注册失败不再静默吞掉——触发器构建与 add_job 的异常统一包装为
        RuntimeError 上抛，由调用方处置（路由层回滚并报 5xx；启动重放循环与计划
        重排循环逐任务捕获，避免单条坏数据拖垮整体）。ID 冲突仍按警告处理
        （replace_existing 下不应发生，属既有判定）。
        """
        if not job.enabled:
            return

        job_id = str(job.id)
        # schedule_type 在 DB 中存为枚举成员（如 ScheduleType.CRON），需取 .value 转为字符串再比较
        st = job.schedule_type.value if isinstance(job.schedule_type, ScheduleType) else job.schedule_type
        try:
            if st == "cron" and job.cron_expression:
                trigger = CronTrigger.from_crontab(job.cron_expression)
            elif st == "interval":
                trigger = IntervalTrigger(seconds=job.interval_seconds or 3600)
            else:
                raise ValueError(
                    f"无法构建调度触发器: schedule_type={st!r}, "
                    f"cron_expression={job.cron_expression!r}"
                )
            self.scheduler.add_job(
                func=_execute_inspection,
                trigger=trigger, id=job_id, name=job.name,
                replace_existing=True,
                kwargs={"template_id": job.template_id, "schedule_job_id": job.id},
                # v1.9.1：与 digest/计划发送 job 对齐，防止长任务跨越触发点并发重入同一模板
                max_instances=1,
                coalesce=True,
                misfire_grace_time=300,
            )
            logger.info(f"调度任务已注册: {job.name} (id={job_id})")
            _persist_next_run(job.id)
        except ConflictingIdError:
            logger.warning(f"调度任务 ID 冲突: {job_id}")
        except Exception as e:
            logger.error(f"注册调度任务失败: {e}")
            raise RuntimeError(f"调度任务 {job.name}(id={job_id}) 注册失败: {e}") from e

    async def remove_job(self, job_id: int):
        """按 id 从调度器移除 job。"""
        try:
            self.scheduler.remove_job(str(job_id))
            logger.info(f"调度任务已移除: {job_id}")
        except Exception as e:
            logger.warning(f"移除调度任务失败: {e}")

    def add_digest_jobs(self):
        """注册全局综合报告调度（v1.9.0 起仅周报/月报，全局日报已下线），触发时间可在
        系统设置配置：digest_weekly_day+time / digest_monthly_day+time，
        缺省 每周一 00:30 / 每月 1 日 00:30。保存设置时会即时重注册；
        顺带清理旧版遗留的 digest_daily job（全局日报下线）。
        """
        # 旧版本遗留：进程内可能还挂着已下线的全局日报调度，删除之
        try:
            self.scheduler.remove_job("digest_daily")
        except Exception:
            pass
        specs = digest_job_specs(_load_digest_settings())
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
            token, api_url, api_timeout, api_verify = await _resolve_zabbix_conn(db)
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

            engine = InspectionEngine(token, api_url=api_url, timeout=api_timeout, verify=api_verify)
            task = await engine.run(template, db)
            # v1.5.0 P4：单次巡检不再触发任何 AI（建议/概览），报告统一由计划/综合层做一次性 AI
            # 将任务名称改为巡检计划名称，并记录触发它的调度计划 ID（用于执行历史关联）
            schedule_job = db.query(ScheduleJobModel).filter(ScheduleJobModel.id == schedule_job_id).first()
            if schedule_job:
                task.template_name = schedule_job.name
                task.schedule_job_id = schedule_job.id
                task.trigger_type = "scheduled"
                db.commit()

            # engine.run 不抛异常也可能 FAILED（内部已吞掉运行期异常）：
            # 按任务真实状态回写调度状态，避免"任务失败但面板显示成功"、失败提醒失联。
            if task.status == TaskStatus.FAILED:
                err = (task.error_message or "巡检执行失败")[:500]
                if schedule_job:
                    schedule_job.last_run_at = datetime.now()
                    schedule_job.last_run_status = "failed"
                    schedule_job.last_run_error = err
                    db.commit()
                await _notify_exec_failure(schedule_job_id, err[:200])
                logger.warning(f"定时巡检任务失败: task_id={task.id}: {err}")
                return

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
