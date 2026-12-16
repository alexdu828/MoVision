"""评审 C2 回归：时区契约。

覆盖：APP_TIMEZONE 默认值 / 非法时区 fail-fast / apply_app_timezone 进程对齐 /
调度器显式绑定时区。不依赖数据库与网络。
"""

import os
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from app.config import Settings, apply_app_timezone, settings
from app.services import scheduler_service


def _zone_available(name: str) -> bool:
    try:
        ZoneInfo(name)
        return True
    except Exception:
        return False


@pytest.fixture
def restore_tz():
    """用例结束后恢复进程 TZ（tzset 状态不随环境变量自动刷新，须手工还原）。"""
    original = os.environ.get("TZ")
    yield
    if original is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = original
    if hasattr(time, "tzset"):
        time.tzset()


def test_app_timezone_defaults_to_shanghai():
    assert Settings().APP_TIMEZONE == "Asia/Shanghai"


def test_invalid_app_timezone_rejected(monkeypatch):
    monkeypatch.setenv("PATROL_APP_TIMEZONE", "Mars/Olympus_Mons")
    with pytest.raises(RuntimeError, match="IANA 时区"):
        Settings()


def test_apply_app_timezone_aligns_process_local_time(restore_tz, monkeypatch):
    if not _zone_available("Asia/Shanghai"):
        pytest.skip("当前环境缺时区数据（tzdata）")
    monkeypatch.setattr(settings, "APP_TIMEZONE", "Asia/Shanghai")
    apply_app_timezone()
    assert os.environ["TZ"] == "Asia/Shanghai"
    # Asia/Shanghai 无夏令时：对齐后进程本地时间应恒为 UTC+8
    offset = datetime.now() - datetime.now(timezone.utc).replace(tzinfo=None)
    assert abs(offset.total_seconds() - 8 * 3600) < 300


def test_build_scheduler_binds_app_timezone(monkeypatch):
    if not _zone_available("Asia/Shanghai"):
        pytest.skip("当前环境缺时区数据（tzdata）")
    monkeypatch.setattr(scheduler_service.settings, "APP_TIMEZONE", "Asia/Shanghai")
    assert scheduler_service._build_scheduler().timezone == ZoneInfo("Asia/Shanghai")