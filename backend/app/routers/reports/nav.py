"""侧边栏导航徽标：活跃故障数与未送达报告数（轻量汇总）。

- active_problems：与故障分析页「Zabbix 当前问题」同口径的活跃问题数；
  Zabbix 不可达时返回 null，前端不展示故障徽标（不阻断导航加载）。
- failed_reports：投递失败（send_failed）的综合报告数，与报告页「未送达」筛选口径一致。
"""

import logging
import time

from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import DigestReport
from app.routers.auth import TokenPayload, get_current_user, get_zabbix_client
from .zabbix import _fetch_zabbix_problems

logger = logging.getLogger(__name__)
router = APIRouter()

_MAX_ACTIVE_PROBLEMS = 500
# 活跃问题数短缓存：多个打开的管理端页面并发轮询时共享一次 Zabbix 查询
_ACTIVE_CACHE_TTL_SECONDS = 30.0
_ACTIVE_CACHE_ERROR_TTL_SECONDS = 10.0
_active_problems_cache: tuple[float, int | None] | None = None


async def _get_active_problems() -> int | None:
    """获取活跃问题数（带短 TTL 缓存；失败时返回 None 并短缓存降级结果）。"""
    global _active_problems_cache
    now = time.monotonic()
    cached = _active_problems_cache
    if cached is not None and now < cached[0]:
        return cached[1]

    active_problems: int | None = None
    ttl = _ACTIVE_CACHE_ERROR_TTL_SECONDS
    client = None
    try:
        client = await get_zabbix_client()
        items = await _fetch_zabbix_problems(client, limit=_MAX_ACTIVE_PROBLEMS)
        active_problems = len(items)
        ttl = _ACTIVE_CACHE_TTL_SECONDS
    except Exception as e:
        logger.warning("导航徽标获取 Zabbix 活跃问题数失败: %s", e)
    finally:
        if client is not None and getattr(client, "_client", None):
            try:
                await client._client.aclose()
            except Exception as e:
                logger.warning("关闭 Zabbix 客户端失败: %s", e)

    _active_problems_cache = (now + ttl, active_problems)
    return active_problems


@router.get("/nav-badges")
async def get_nav_badges(
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """返回侧边栏徽标计数。"""
    failed_reports = (
        db.query(func.count(DigestReport.id))
        .filter(DigestReport.status == "send_failed")
        .scalar()
        or 0
    )

    active_problems = await _get_active_problems()
    return {"active_problems": active_problems, "failed_reports": int(failed_reports)}
