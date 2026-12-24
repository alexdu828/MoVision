"""Zabbix 智能巡检系统 - FastAPI 入口"""

import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.config import apply_app_timezone, settings
from app.routers import auth, templates, inspections, scheduler, reports, periodic_reports, faults
from app.routers import settings as settings_router
from app.routers import users as users_router
from app.routers import report_plans as report_plans_router
from app.routers import plan_groups as plan_groups_router
from app.routers import business as business_router
from app.routers import trends as trends_router
from app.routers import collection as collection_router

logger = logging.getLogger(__name__)


def _seed_admin() -> None:
    """若 patrol_users 为空且配置了种子密码，则创建初始管理员（强制首登改密）。"""
    if not settings.ADMIN_PASSWORD:
        return
    try:
        from app.database import SessionLocal
        from app.models.models import PatrolUser
        from app.security import hash_password
        db = SessionLocal()
        try:
            if db.query(PatrolUser).count() == 0:
                db.add(PatrolUser(
                    username=settings.ADMIN_USER,
                    password_hash=hash_password(settings.ADMIN_PASSWORD),
                    role="admin",
                    password_version=0,
                    must_change_password=True,
                    is_active=True,
                ))
                db.commit()
                logger.info("已创建初始管理员账号: %s（首次登录需改密）", settings.ADMIN_USER)
        finally:
            db.close()
    except Exception as e:
        logger.error("创建初始管理员失败: %s", e)


def _cleanup_old_audit_logs() -> None:
    try:
        from app.database import SessionLocal
        from app.services.audit_service import cleanup_old_audit_logs
        db = SessionLocal()
        try:
            cleanup_old_audit_logs(db)
        finally:
            db.close()
    except Exception as e:
        logger.warning("审计日志保留期清理失败: %s", e)


def _cleanup_old_data() -> None:
    """启动时清理超过保留期的巡检任务/结果/报告（默认 90 天）。"""
    try:
        from app.database import SessionLocal
        from app.services.retention_service import cleanup_expired_data
        db = SessionLocal()
        try:
            cleanup_expired_data(db)
            from app.services.patrol_fault_service import cleanup_fault_history
            cleanup_fault_history(db)
        finally:
            db.close()
    except Exception as e:
        logger.warning("业务数据保留期清理失败: %s", e)


def _cleanup_expired_artifacts() -> None:
    """启动时清理已过期的 AI Artifact 文件（阶段三）。"""
    try:
        from app.database import SessionLocal
        from app.services.ai.artifacts import cleanup_expired_artifacts
        db = SessionLocal()
        try:
            result = cleanup_expired_artifacts(db)
            if result.get("expired"):
                logger.info("启动清理过期 AI Artifact: %s", result)
        finally:
            db.close()
    except Exception as e:
        logger.warning("AI Artifact 过期清理失败: %s", e)


def _encrypt_existing_secrets() -> None:
    """A4：启动时把存量明文敏感配置原地加密（幂等）。"""
    try:
        from app.database import SessionLocal
        from app.services.secret_box import encrypt_existing_settings
        db = SessionLocal()
        try:
            changed = encrypt_existing_settings(db)
            if changed:
                logger.info("启动迁移：已加密 %d 条敏感系统配置", changed)
        finally:
            db.close()
    except Exception as e:
        logger.error("敏感配置存量加密失败: %s", e)


def _load_mcp_clients() -> None:
    """启动时把已启用的 MCP 服务配置注册到进程内注册表。"""
    try:
        from app.database import SessionLocal
        from app.services.ai.mcp_settings import sync_mcp_clients
        db = SessionLocal()
        try:
            clients = sync_mcp_clients(db)
            if clients:
                logger.info("已加载 %d 个启用的 MCP 服务", len(clients))
        finally:
            db.close()
    except Exception as e:
        logger.error("加载 MCP 服务配置失败（设置页保存后仍会刷新）: %s", e)


def _reconcile_orphan_tasks() -> None:
    """M6：启动时把上次进程遗留的 RUNNING 任务收口为 FAILED。

    进程重启/崩溃后内存中的巡检协程已消失，RUNNING 行会永久悬挂，
    导致执行历史显示"运行中"且没有任何失败可见性。
    """
    try:
        from app.database import SessionLocal
        from app.models.models import InspectionTask, TaskStatus
        db = SessionLocal()
        try:
            rows = db.query(InspectionTask).filter(
                InspectionTask.status == TaskStatus.RUNNING).all()
            now = datetime.now()
            for t in rows:
                t.status = TaskStatus.FAILED
                t.error_message = "服务重启中断（任务未完成）"
                t.finished_at = now
                if t.started_at:
                    t.duration_seconds = (now - t.started_at).total_seconds()
                else:
                    t.duration_seconds = 0.0
            if rows:
                db.commit()
                logger.warning("启动对账：%d 个 RUNNING 孤儿任务已标记 FAILED", len(rows))
        finally:
            db.close()
    except Exception as e:
        logger.error("启动对账 RUNNING 任务失败: %s", e)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    # 时区契约（评审 C2）：先于种子/调度把进程本地时间对齐 APP_TIMEZONE，使 naive
    # datetime.now()（biz_date/窗口/last_run）与 APScheduler 触发时区一致；
    # 启动日志输出生效时区，使时区配置可审计（此前缺 tzdata 静默漂移、全程无报错）
    apply_app_timezone()
    logger.info(
        "应用时区=%s，进程本地时间=%s",
        settings.APP_TIMEZONE,
        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    )
    # 表结构由 Alembic 迁移接管（部署时执行: alembic upgrade head）
    # 启动时种子管理员（空表 + 配置了 PATROL_ADMIN_PASSWORD 时）
    _seed_admin()
    _encrypt_existing_secrets()
    _cleanup_old_audit_logs()
    _cleanup_old_data()
    _cleanup_expired_artifacts()
    _load_mcp_clients()
    _reconcile_orphan_tasks()
    # 启动定时任务调度器并加载已启用的计划
    try:
        from app.services.scheduler_service import get_scheduler, SchedulerService
        from app.database import SessionLocal
        from app.models.models import ScheduleJob
        get_scheduler()
        db = SessionLocal()
        try:
            try:
                from app.services.scheduler_service import reconcile_missed_jobs
                await reconcile_missed_jobs(db)
            except Exception as e:
                logger.error(f"启动调度缺口对账失败: {e}")
            jobs = db.query(ScheduleJob).filter(
                ScheduleJob.enabled == True, ScheduleJob.kind == "inspection").all()
            if jobs:
                svc = SchedulerService()
                loaded = 0
                for job in jobs:
                    # 评审 M5：逐任务隔离——add_job 现已上抛注册失败，单条遗留坏数据
                    # （非法 cron 等）记日志跳过，不拖垮其余计划的加载
                    try:
                        await svc.add_job(job)
                        loaded += 1
                    except Exception as e:
                        logger.error(f"启动注册调度任务失败 id={job.id} {job.name}: {e}")
                logger.info(f"已加载 {loaded}/{len(jobs)} 个定时巡检计划")
            else:
                logger.warning("无启用的定时巡检计划")
            # 注册全局综合报告调度（v1.9.0 起仅周报/月报；全局日报已下线，日报由计划轨承担）
            try:
                svc = SchedulerService()
                svc.add_digest_jobs()
                svc.add_collection_job()
                svc.add_retention_job()
                svc.add_availability_job()
                svc.add_zabbix_recovery_sync_job()
                logger.info("综合报告、每日采集、保留期清理、可用率探针与恢复历史同步调度已加载")
            except Exception as e:
                logger.error(f"加载综合报告调度失败: {e}")
            # 注册汇总分析计划的报告发送调度（v1.5.0，计划执行任务已含在上方 ScheduleJob 装载中）
            try:
                from app.services.plan_service import load_all_plan_jobs
                load_all_plan_jobs(db)
            except Exception as e:
                logger.error(f"加载计划报告调度失败: {e}")
        finally:
            db.close()   # 异常路径同样归还连接（旧实现中途抛错会泄漏会话）
    except Exception as e:
        logger.error(f"加载定时任务失败: {e}")
    yield


app = FastAPI(
    title="Zabbix 智能巡检系统",
    description="基于 Zabbix API 的自动化巡检工具",
    # 版本单一来源：与 health/config 保持一致（settings.APP_VERSION）
    version=settings.APP_VERSION,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

SLOW_REQUEST_THRESHOLD_MS = 800


@app.middleware("http")
async def log_request_duration(request: Request, call_next):
    """记录慢接口耗时，便于定位列表/状态等聚合请求瓶颈。"""
    started = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = (time.perf_counter() - started) * 1000
    if elapsed_ms >= SLOW_REQUEST_THRESHOLD_MS:
        logger.warning("慢请求 %s %s -> %s %.0fms",
                       request.method, request.url.path, response.status_code, elapsed_ms)
    else:
        logger.debug("请求 %s %s -> %s %.0fms",
                     request.method, request.url.path, response.status_code, elapsed_ms)
    return response

app.include_router(auth.router, prefix="/api/v1/auth", tags=["认证"])
app.include_router(users_router.router, prefix="/api/v1/auth", tags=["用户管理"])
app.include_router(templates.router, prefix="/api/v1/templates", tags=["巡检模板"])
app.include_router(inspections.router, prefix="/api/v1/inspections", tags=["巡检执行"])
app.include_router(scheduler.router, prefix="/api/v1/scheduler", tags=["定时任务"])
app.include_router(reports.router, prefix="/api/v1/reports", tags=["报告"])
app.include_router(periodic_reports.router, prefix="/api/v1/digests", tags=["综合报告"])
app.include_router(report_plans_router.router, prefix="/api/v1/report-plans", tags=["汇总分析计划"])
app.include_router(plan_groups_router.router, prefix="/api/v1/plan-groups", tags=["任务分组"])
app.include_router(settings_router.router, prefix="/api/v1/settings", tags=["系统设置"])
app.include_router(business_router.router, prefix="/api/v1/business", tags=["业务链"])
app.include_router(trends_router.router, prefix="/api/v1/trends", tags=["趋势分析"])
app.include_router(collection_router.router, prefix="/api/v1/collection", tags=["collection"])
app.include_router(faults.router, prefix="/api/v1/faults", tags=["故障处置与历史"])


@app.get("/api/v1/health")
async def health_check():
    """健康检查接口"""
    return {"status": "ok", "version": settings.APP_VERSION}
