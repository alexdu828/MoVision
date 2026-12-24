"""报告路由包：按导出/Zabbix/AI 拆分，对外保持单一 router。"""

from fastapi import APIRouter

from . import ai, artifacts, export, nav, zabbix

router = APIRouter()
router.include_router(export.router)
router.include_router(zabbix.router)
router.include_router(artifacts.router)
router.include_router(ai.router)
router.include_router(nav.router)
