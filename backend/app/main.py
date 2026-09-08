"""Zabbix 智能巡检系统 - FastAPI 入口"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.routers import auth, templates, inspections, scheduler, reports, periodic_reports
from app.routers import settings as settings_router
from app.routers import ai as ai_router
from app.routers import users as users_router
from app.routers import report_plans as report_plans_router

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


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    # 表结构由 Alembic 迁移接管（部署时执行: alembic upgrade head）
    # 启动时种子管理员（空表 + 配置了 PATROL_ADMIN_PASSWORD 时）
    _seed_admin()
    # 启动定时任务调度器并加载已启用的计划
    try:
        from app.services.scheduler_service import get_scheduler, SchedulerService
        from app.database import SessionLocal
        from app.models.models import ScheduleJob
        get_scheduler()
        db = SessionLocal()
        jobs = db.query(ScheduleJob).filter(ScheduleJob.enabled == True).all()
        if jobs:
            svc = SchedulerService()
            for job in jobs:
                await svc.add_job(job)
            logger.info(f"已加载 {len(jobs)} 个定时巡检计划")
        else:
            logger.warning("无启用的定时巡检计划")
        # 注册综合报告调度（日报/周报/月报由日终/周末/月末统一生成）
        try:
            svc = SchedulerService()
            svc.add_digest_jobs()
            logger.info("综合报告调度已加载")
        except Exception as e:
            logger.error(f"加载综合报告调度失败: {e}")
        # 注册汇总分析计划的报告发送调度（v1.5.0，计划执行任务已含在上方 ScheduleJob 装载中）
        try:
            from app.services.plan_service import load_all_plan_jobs
            load_all_plan_jobs(db)
        except Exception as e:
            logger.error(f"加载计划报告调度失败: {e}")
        db.close()
    except Exception as e:
        logger.error(f"加载定时任务失败: {e}")
    yield


app = FastAPI(
    title="Zabbix 智能巡检系统",
    description="基于 Zabbix API 的自动化巡检工具",
    version="1.4.0",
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

app.include_router(auth.router, prefix="/api/v1/auth", tags=["认证"])
app.include_router(users_router.router, prefix="/api/v1/auth", tags=["用户管理"])
app.include_router(templates.router, prefix="/api/v1/templates", tags=["巡检模板"])
app.include_router(inspections.router, prefix="/api/v1/inspections", tags=["巡检执行"])
app.include_router(scheduler.router, prefix="/api/v1/scheduler", tags=["定时任务"])
app.include_router(reports.router, prefix="/api/v1/reports", tags=["报告"])
app.include_router(periodic_reports.router, prefix="/api/v1/digests", tags=["综合报告"])
app.include_router(report_plans_router.router, prefix="/api/v1/report-plans", tags=["汇总分析计划"])
app.include_router(settings_router.router, prefix="/api/v1/settings", tags=["系统设置"])
app.include_router(ai_router.router, prefix="/api/v1/ai", tags=["AI建议"])


@app.get("/api/v1/health")
async def health_check():
    """健康检查接口"""
    return {"status": "ok", "version": "1.4.0"}
