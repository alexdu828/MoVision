"""APScheduler 调度服务管理"""

import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.jobstores.base import ConflictingIdError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.models.models import (
    ScheduleJob as ScheduleJobModel, InspectionTemplate, SystemSetting,
    ScheduleType, TaskStatus, CollectionCursor, CollectionRun,
)
from app.services.inspector import InspectionEngine

logger = logging.getLogger(__name__)


def _load_digest_settings() -> dict:
    """读取全局报告调度配置（DB 覆盖默认，异常回落默认值）。

    v1.9.0：全局日报已下线，仅周报/月报可调度。
    """
    from app.routers.settings.core import DEFAULT_SETTINGS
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
    weh, wem = hm(cfg.get("digest_weekly_time"), 8, 0)
    moh, mom = hm(cfg.get("digest_monthly_time"), 8, 0)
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
                            interval_seconds: int | None,
                            run_at: datetime | None = None,
                            require_future: bool = True) -> str | None:
    """调度参数预校验（评审 M5）：返回错误信息，None 表示合法。

    cron 用与注册路径完全相同的 CronTrigger.from_crontab 解析，保证校验口径与
    实际注册行为一致；支持 cron / interval / once（与 SchedulerService.add_job
    的分支一致）。once 必须提供晚于当前时间的 run_at，避免入库即错过。
    interval 仅拦负数（0/None 沿用注册路径的 3600 兜底语义）。
    """
    st = getattr(schedule_type, "value", schedule_type)
    if st not in ("cron", "interval", "once"):
        return f"不支持的调度类型 {st!r}（仅支持 cron / interval / once）"
    if st == "cron":
        expr = (cron_expression or "").strip()
        if not expr:
            return "cron 调度必须提供 cron_expression"
        try:
            CronTrigger.from_crontab(expr)
        except Exception as e:
            return f"非法 cron 表达式 {expr!r}：{e}"
    elif st == "once":
        if run_at is None:
            return "单次调度必须提供 run_at"
        if require_future and run_at <= datetime.now():
            return "单次执行时间必须晚于当前时间"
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
    解析失败时保留真实原因上抛，由调用方落失败状态并通知，避免把瞬时断连
    统一伪装成「未配置有效 Zabbix 凭据」。
    """
    from app.routers.auth import get_zabbix_client
    try:
        client = await get_zabbix_client()
    except Exception as e:
        detail = getattr(e, "detail", None)
        msg = detail if isinstance(detail, str) and detail else (str(e).strip() or type(e).__name__)
        logger.warning("定时巡检解析 Zabbix 凭据失败: %s", msg)
        raise RuntimeError(msg) from e
    if not client._auth_token:
        raise RuntimeError("未配置有效 Zabbix 凭据")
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
            elif st == "once" and getattr(job, "run_at", None):
                trigger = DateTrigger(run_date=job.run_at)
            else:
                raise ValueError(
                    f"无法构建调度触发器: schedule_type={st!r}, "
                    f"cron_expression={job.cron_expression!r}, "
                    f"run_at={getattr(job, 'run_at', None)!r}"
                )
            self.scheduler.add_job(
                func=_execute_inspection,
                trigger=trigger, id=job_id, name=job.name,
                replace_existing=True,
                kwargs={"template_id": job.template_id, "schedule_job_id": job.id},
                # v1.9.1：与 digest/计划发送 job 对齐，防止长任务跨越触发点并发重入同一模板
                max_instances=1,
                coalesce=True,
                # once 允许在服务重启后补执行一次，避免单次计划被静默跳过
                misfire_grace_time=None if st == "once" else 300,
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

    def add_collection_job(self):
        """注册每日采集 job（默认 23:00，可经系统设置 collect_time 调整）。

        采集与报告发送解耦：发送 job 只聚合窗口内已落库任务；此 job 负责每日
        巡检全部启用模板。
        """
        from app.routers.settings.core import DEFAULT_SETTINGS
        try:
            db = SessionLocal()
            try:
                row = db.query(SystemSetting).filter(SystemSetting.key == "collect_time").first()
                raw = (row.value if row and row.value else DEFAULT_SETTINGS.get("collect_time", "23:00"))
            finally:
                db.close()
            h, m = (int(x) for x in str(raw).split(":"))
        except Exception:
            h, m = 23, 0
        trigger = CronTrigger(hour=h, minute=m)
        try:
            self.scheduler.add_job(
                func=self._run_collection_safe,
                trigger=trigger, id="collect_daily", name="每日巡检采集",
                replace_existing=True, max_instances=1, coalesce=True,
                misfire_grace_time=3600,
            )
            logger.info("每日采集调度已注册: %02d:%02d", h, m)
        except Exception as e:
            logger.error("注册每日采集调度失败: %s", e)
            raise

    @staticmethod
    def _record_collection_run(success: bool, error: str | None = None):
        db = SessionLocal()
        try:
            row = db.query(ScheduleJobModel).filter(ScheduleJobModel.kind == "collect_daily").first()
            if row is None:
                row = ScheduleJobModel(
                    name="每日巡检采集", template_id=None, kind="collect_daily",
                    schedule_type=ScheduleType.CRON, cron_expression="0 23 * * *",
                    enabled=True,
                )
                db.add(row)
            row.last_run_at = datetime.now()
            row.last_run_status = "success" if success else "failed"
            row.last_run_error = None if success else (error or "执行失败")[:500]
            db.commit()
        except Exception as e:
            db.rollback()
            logger.warning("采集调度运行状态回写失败: %s", e)
        finally:
            db.close()

    @staticmethod
    async def _run_collection_safe():
        logger.info("每日巡检采集触发")
        db = SessionLocal()
        err = None
        try:
            await collect_templates(db)
        except Exception as e:
            db.rollback()
            err = str(e)
            logger.error("每日巡检采集失败: %s", e)
        finally:
            db.close()
            SchedulerService._record_collection_run(err is None, err)

    def add_retention_job(self):
        """注册每日保留期清理 job（03:30 清理 90 天前巡检数据）。"""
        try:
            self.scheduler.add_job(
                func=self._run_retention_safe,
                trigger=CronTrigger(hour=3, minute=30),
                id="retention_cleanup", name="业务数据保留期清理",
                replace_existing=True, max_instances=1, coalesce=True,
                misfire_grace_time=3600,
            )
            logger.info("业务数据保留期清理调度已注册: 03:30")
        except Exception as e:
            logger.error("注册保留期清理调度失败: %s", e)
            raise

    @staticmethod
    async def _run_retention_safe():
        db = SessionLocal()
        try:
            from app.services.retention_service import cleanup_expired_data
            from app.services.patrol_fault_service import cleanup_fault_history
            cleanup_expired_data(db)
            cleanup_fault_history(db)
        except Exception as e:
            db.rollback()
            logger.error("业务数据保留期清理任务失败: %s", e)
        try:
            from app.services.ai.artifacts import cleanup_expired_artifacts
            cleanup_expired_artifacts(db)
        except Exception as e:
            db.rollback()
            logger.warning("AI Artifact 过期清理任务失败: %s", e)
        finally:
            db.close()

    def add_zabbix_recovery_sync_job(self):
        """注册 Zabbix 恢复历史增量同步 job（默认每 5 分钟，可由配置调整）。"""
        try:
            minutes = max(1, int(getattr(settings, "ZABBIX_RECOVERY_SYNC_MINUTES", 5)))
            self.scheduler.add_job(
                func=self._run_zabbix_recovery_sync_safe,
                trigger=IntervalTrigger(minutes=minutes),
                id="zabbix_recovery_sync", name="Zabbix 恢复历史同步",
                replace_existing=True, max_instances=1, coalesce=True,
                misfire_grace_time=300,
            )
            logger.info("Zabbix 恢复历史同步调度已注册: 每 %d 分钟", minutes)
        except Exception as e:
            logger.error("注册 Zabbix 恢复历史同步调度失败: %s", e)
            raise

    @staticmethod
    async def _run_zabbix_recovery_sync_safe():
        db = SessionLocal()
        try:
            from app.services.zabbix_recovery_service import sync_recovery_history
            await sync_recovery_history(db)
        except Exception as e:
            logger.warning("Zabbix 恢复历史同步任务失败: %s", e)
        finally:
            db.close()

    def add_availability_job(self):
        """注册可用率自监控探针 job（每 5 分钟）。"""
        try:
            self.scheduler.add_job(
                func=self._run_availability_safe,
                trigger=IntervalTrigger(minutes=5),
                id="availability_probe", name="可用率自监控探针",
                replace_existing=True, max_instances=1, coalesce=True,
                misfire_grace_time=300,
            )
            logger.info("可用率自监控探针调度已注册: 每 5 分钟")
        except Exception as e:
            logger.error("注册可用率探针调度失败: %s", e)
            raise

    @staticmethod
    async def _run_availability_safe():
        db = SessionLocal()
        try:
            from app.services.availability_service import run_availability_probe
            await run_availability_probe(db)
        except Exception as e:
            db.rollback()
            logger.error("可用率自监控探针执行失败: %s", e)
        finally:
            db.close()

    def add_digest_jobs(self):
        """注册全局综合报告调度（v1.9.0 起仅周报/月报，全局日报已下线），触发时间可在
        系统设置配置：digest_weekly_day+time / digest_monthly_day+time，
        缺省 每周一 08:00 / 每月 1 日 08:00。保存设置时会即时重注册；
        顺带清理旧版遗留的 digest_daily job（全局日报下线）。
        """
        # 旧版本遗留：进程内可能还挂着已下线的全局日报调度，删除之
        try:
            self.scheduler.remove_job("digest_daily")
        except Exception:
            pass
        specs = digest_job_specs(_load_digest_settings())
        self._ensure_digest_rows(specs)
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
        # 注册完成后回写 APS 实际 next_run_time（首次注册时 add_job 前尚无该值）
        self._ensure_digest_rows(specs)

    @staticmethod
    def _ensure_digest_rows(specs):
        """M12：为全局综合报告调度建立可观测的 ScheduleJob 行（按 kind 幂等）。"""
        db = SessionLocal()
        try:
            for jid, period, trigger in specs:
                row = db.query(ScheduleJobModel).filter(
                    ScheduleJobModel.kind == jid).first()
                cron = (f"{trigger.fields[6]} {trigger.fields[5]} "
                        f"{trigger.fields[2]} {trigger.fields[1]} "
                        f"{trigger.fields[4]}")
                if row is None:
                    row = ScheduleJobModel(
                        name=f"综合报告-{period}", template_id=None, kind=jid,
                        schedule_type=ScheduleType.CRON, cron_expression=cron,
                        enabled=True,
                    )
                    db.add(row)
                    db.flush()
                else:
                    row.cron_expression = cron
                    row.enabled = True
                aps = get_scheduler().get_job(jid)
                if aps and aps.next_run_time:
                    row.next_run_at = aps.next_run_time
            db.commit()
        except Exception as e:
            db.rollback()
            logger.warning(f"综合报告调度 DB 行维护失败: {e}")
        finally:
            db.close()

    @staticmethod
    def _record_digest_run(period: str, success: bool, error: str | None = None):
        db = SessionLocal()
        try:
            row = db.query(ScheduleJobModel).filter(
                ScheduleJobModel.kind == f"digest_{period}").first()
            if row is None:
                return
            row.last_run_at = datetime.now()
            row.last_run_status = "success" if success else "failed"
            row.last_run_error = None if success else (error or "执行失败")[:500]
            aps = get_scheduler().get_job(f"digest_{period}")
            if aps and aps.next_run_time:
                row.next_run_at = aps.next_run_time
            db.commit()
        except Exception as e:
            db.rollback()
            logger.warning(f"综合报告调度运行状态回写失败: {e}")
        finally:
            db.close()

    @staticmethod
    async def _run_digest_safe(period: str):
        """综合报告流水线安全包装：独立 Session + 异常兜底 + M12 失败告警。"""
        logger.info(f"综合报告流水线触发: period={period}")
        from app.services.digest_service import run_digest_pipeline
        db = SessionLocal()
        err = None
        try:
            await run_digest_pipeline(db, period, manual=False)
        except Exception as e:
            db.rollback()
            err = str(e)
            logger.error(f"综合报告({period})执行失败: {e}")
            await _alert_digest_exec_failure(period, e)
        finally:
            db.close()
            SchedulerService._record_digest_run(period, err is None, err)


async def collect_templates(db: Session, template_ids: list[int] | None = None,
                            *, mode: str = "incremental",
                            trigger_type: str = "scheduled") -> list[int]:
    """执行一次巡检采集并落库；template_ids 为空则采集全部启用模板。

    采集模式：
    - incremental（默认）：读取每模板游标，游标仍在最小间隔内则跳过，避免重复采集；
    - full：忽略游标，全部模板重新采集。
    每次运行写 CollectionRun 日志，成功模板更新 CollectionCursor。
    返回本次落库的 InspectionTask ID 列表。供每日采集 job 与「立即采集」复用。
    """
    mode = "full" if str(mode).lower() == "full" else "incremental"
    now = datetime.now()
    run = CollectionRun(
        trigger_type=trigger_type, mode=mode,
        template_ids=list(template_ids) if template_ids else None,
        status="running", started_at=now, task_ids=[],
    )
    try:
        db.add(run)
        db.commit()
        db.refresh(run)
    except Exception as e:
        db.rollback()
        logger.warning("采集日志初始化失败（继续采集）: %s", e)
        run = None

    def _finish(status: str, task_ids: list[int], skipped: int = 0,
                error: str | None = None) -> None:
        if run is None:
            return
        try:
            run.status = status
            run.finished_at = datetime.now()
            run.collected_count = len(task_ids)
            run.skipped_count = skipped
            run.task_ids = list(task_ids)
            run.error = error[:2000] if error else None
            db.commit()
        except Exception as e:
            db.rollback()
            logger.warning("采集日志回写失败: %s", e)

    try:
        query = db.query(InspectionTemplate).filter(InspectionTemplate.enabled == True)  # noqa: E712
        if template_ids:
            query = query.filter(InspectionTemplate.id.in_(template_ids))
        templates = query.order_by(InspectionTemplate.id.asc()).all()
        if not templates:
            logger.warning("采集任务无可用模板")
            _finish("success", [])
            return []
        token, api_url, api_timeout, api_verify = await _resolve_zabbix_conn(db)
        if not token:
            raise RuntimeError("未配置有效 Zabbix 凭据，采集无法执行")

        interval = timedelta(seconds=max(0, settings.COLLECTION_INCREMENTAL_INTERVAL_SECONDS))
        task_ids: list[int] = []
        skipped = 0
        errors: list[str] = []
        for template in templates:
            cursor = db.query(CollectionCursor).filter(
                CollectionCursor.template_id == template.id).first()
            if (mode == "incremental" and interval.total_seconds() > 0
                    and cursor and cursor.last_collected_at
                    and now - cursor.last_collected_at < interval):
                skipped += 1
                continue
            try:
                engine = InspectionEngine(token, api_url=api_url, timeout=api_timeout, verify=api_verify)
                task = await engine.run(template, db, trigger_type=trigger_type)
            except Exception as e:
                db.rollback()
                errors.append(f"{template.name}: {e}")
                logger.error("模板采集异常 id=%s: %s", template.id, e)
                continue
            if task and task.id:
                task_ids.append(task.id)
                if task.status == TaskStatus.COMPLETED:
                    if cursor is None:
                        cursor = CollectionCursor(template_id=template.id)
                        db.add(cursor)
                    cursor.last_task_id = task.id
                    cursor.last_collected_at = task.finished_at or task.started_at or datetime.now()
                    db.commit()
                    from app.services.inspection_service import generate_inspection_ai
                    await generate_inspection_ai(db, task)
                else:
                    errors.append(f"{template.name}: {task.error_message or '执行失败'}")
        status = "failed" if errors else "success"
        _finish(status, task_ids, skipped=skipped,
                error="；".join(errors) if errors else None)
        logger.info("巡检采集完成 mode=%s: %d 个模板, %d 个任务, %d 个跳过, 失败 %d",
                    mode, len(templates), len(task_ids), skipped, len(errors))
        return task_ids
    except Exception as e:
        _finish("failed", [], error=str(e))
        raise


async def notify_plan_failure(plan_id: int, job_name: str, error: str) -> None:
    """M4：计划/业务链报告失败提醒——不受 schedule_job_id 限制，按计划渠道发送。"""
    try:
        db = SessionLocal()
        try:
            from app.models.models import ReportPlan
            row = db.query(SystemSetting).filter(SystemSetting.key == "exec_fail_notify").first()
            if row and (row.value or "").lower() == "false":
                return
            plan = db.query(ReportPlan).filter(ReportPlan.id == plan_id).first()
            if not plan or not plan.enabled:
                return
            from app.services.notify_service import NotifyService
            res = await NotifyService().send_exec_failure(plan, job_name, error[:500])
            if not any(res.values()):
                logger.error(f"计划失败提醒未送达 plan={plan_id} {job_name}: {error[:200]}")
        finally:
            db.close()
    except Exception as e:
        logger.warning(f"计划失败提醒发送异常: {e}")


async def _alert_digest_exec_failure(period: str, error: Exception) -> None:
    """M12：全局综合报告调度执行失败告警——IM Webhook 优先，未配置/失败则 error 日志兜底。"""
    try:
        from app.services.notify_service import NotifyService
        label = {"weekly": "周报", "monthly": "月报"}.get(period, period)
        title = f"⛔ 全局综合{label}执行失败"
        content = (f"> **时间**: {datetime.now():%Y-%m-%d %H:%M}\n\n"
                   f"> **错误**: {str(error)[:300]}")
        res = await NotifyService().send_delivery_failure(title, content, ["wechat", "dingtalk"])
        if not any(res.values()):
            logger.error(f"综合报告({period})执行失败且 IM 提醒不可用: {e}")
    except Exception as e:
        logger.error(f"综合报告失败提醒发送异常: {e}")


async def reconcile_missed_jobs(db: Session) -> list[str]:
    """N7：启动对账——检测 next_run_at 已过期但未执行的调度缺口并告警。

    判据：DB 记录的下一次执行时刻已超过宽限期仍未落执行记录
    （last_run_at 为空或早于该时刻）。只告警不自动补跑，避免与正常触发重复。
    """
    now = datetime.now()
    missed: list[str] = []
    try:
        rows = db.query(ScheduleJobModel).filter(ScheduleJobModel.enabled == True).all()
        for j in rows:
            if not j.next_run_at:
                continue
            if j.next_run_at > now - timedelta(seconds=300):
                continue
            if j.last_run_at and j.last_run_at >= j.next_run_at:
                continue
            missed.append(f"{j.name}(id={j.id}, 应执行 {j.next_run_at:%Y-%m-%d %H:%M})")
    except Exception as e:
        logger.warning(f"启动调度缺口对账失败: {e}")
        return []
    if not missed:
        return []
    text = "；".join(missed)
    logger.error(f"启动调度缺口对账：{len(missed)} 个任务漏检: {text}")
    try:
        from app.services.notify_service import NotifyService
        title = f"⚠️ 调度漏检告警（{len(missed)} 个任务）"
        content = (f"> **时间**: {now:%Y-%m-%d %H:%M}\n\n"
                   f"> **缺口**: {text[:800]}\n\n> **说明**: 服务宕机超过 misfire 宽限期导致任务被跳过")
        res = await NotifyService().send_delivery_failure(title, content, ["wechat", "dingtalk"])
        if not any(res.values()):
            logger.error("调度漏检告警 IM 不可用，已记录后端日志")
    except Exception as e:
        logger.warning(f"调度漏检告警发送异常: {e}")
    return missed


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
            await notify_plan_failure(job.plan_id, job.name, error)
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
            task = await engine.run(template, db, trigger_type="scheduled")
            # 将任务名称改为巡检计划名称，并记录触发它的调度计划/汇总分析计划 ID（M10）
            schedule_job = db.query(ScheduleJobModel).filter(ScheduleJobModel.id == schedule_job_id).first()
            if schedule_job:
                task.template_name = schedule_job.name
                task.schedule_job_id = schedule_job.id
                task.plan_id = schedule_job.plan_id
                task.trigger_type = "scheduled"
                db.commit()

            # engine.run 不抛异常也可能 FAILED（内部已吞掉运行期异常）：
            # 按任务真实状态回写调度状态，避免"任务失败但面板显示成功"、失败提醒失联。
            if task.status == TaskStatus.FAILED:
                err = ((task.error_message or "").strip() or "巡检执行失败")[:500]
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
                if not getattr(schedule_job, "retire_pending", False):
                    _persist_next_run(schedule_job.id)

            # v1.5.0 P4：成功不再发送执行期通知（完整报告由汇总分析计划统一发送）
            from app.services.inspection_service import generate_inspection_ai
            await generate_inspection_ai(db, task)

            logger.info(f"定时巡检完成: task_id={task.id}, score={task.overall_score}")
        except Exception as e:
            logger.exception(f"定时巡检执行失败: {e}")
            err_text = (str(e).strip() or type(e).__name__)[:500]
            try:
                if schedule_job is None:
                    schedule_job = db.query(ScheduleJobModel).filter(ScheduleJobModel.id == schedule_job_id).first()
                if schedule_job:
                    schedule_job.last_run_at = datetime.now()
                    schedule_job.last_run_status = "failed"
                    schedule_job.last_run_error = err_text
                    db.commit()
            except Exception:
                pass
            await _notify_exec_failure(schedule_job_id, err_text[:200])
        finally:
            # 旧执行任务双跑一个周期后停用：无论本次成功/失败，均在本轮结束后退场
            try:
                sj = db.query(ScheduleJobModel).filter(
                    ScheduleJobModel.id == schedule_job_id).first()
                if sj:
                    st = sj.schedule_type.value if isinstance(sj.schedule_type, ScheduleType) else sj.schedule_type
                    if st == "once":
                        # 单次调度触发后即消费：停用并清空下次执行时间，防止重启后重复触发
                        sj.enabled = False
                        sj.next_run_at = None
                        db.commit()
                    elif getattr(sj, "retire_pending", False):
                        sj.enabled = False
                        sj.retire_pending = False
                        db.commit()
                        try:
                            await SchedulerService().remove_job(sj.id)
                        except Exception:
                            pass
            except Exception:
                db.rollback()
            db.close()
