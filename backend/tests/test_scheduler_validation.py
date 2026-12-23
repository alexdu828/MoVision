"""评审 M5 回归：调度参数预校验 + 注册失败不吞。

背景：非法 cron 此前可入库（注册时才在 from_crontab 抛错 → 500 + 僵尸 DB 行），
add_job 注册异常仅 log 吞掉（任务"列表里有、永不触发"）。

覆盖：validate_schedule_input 各分支、add_job 失败上抛/正常注册/禁用跳过
（桩调度器，无真实 APScheduler 生命周期）。
"""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.models.models import ScheduleType
from app.services import scheduler_service as ss
from app.services.scheduler_service import SchedulerService, validate_schedule_input


# ─── 1) 预校验：合法放行 ─────────────────────────────────

def test_validate_valid_passes():
    assert validate_schedule_input("cron", "0 8 * * *", None) is None
    assert validate_schedule_input("cron", "*/5 * * * *", 3600) is None
    # DB 枚举成员（str 子类）同样接受
    assert validate_schedule_input(ScheduleType.CRON, "0 8 * * *", None) is None
    assert validate_schedule_input("interval", None, 3600) is None
    assert validate_schedule_input("interval", None, None) is None  # 注册路径兜底 3600
    assert validate_schedule_input("interval", None, 0) is None     # 0 亦兜底（既有语义）
    future = datetime.now() + timedelta(hours=1)
    assert validate_schedule_input(ScheduleType.ONCE, None, None, future) is None


# ─── 2) 预校验：非法拒绝 ─────────────────────────────────

@pytest.mark.parametrize("bad", ["99 * * * *", "0 8 * *", "abc", "", None])
def test_validate_invalid_cron_rejected(bad):
    err = validate_schedule_input("cron", bad, None)
    assert err is not None
    assert "cron" in err


def test_validate_unsupported_type_rejected():
    # 未知类型：入库即僵尸，必须拒之门外
    assert "不支持" in validate_schedule_input("banana", "0 8 * * *", None)


def test_validate_once_requires_future_run_at():
    assert "run_at" in validate_schedule_input(ScheduleType.ONCE, None, None)
    past = datetime.now() - timedelta(minutes=1)
    assert "晚于当前时间" in validate_schedule_input("once", None, None, past)
    # 更新存量已过期单次任务以停用时，不强制未来时间
    assert validate_schedule_input("once", None, None, past, require_future=False) is None


def test_validate_negative_interval_rejected():
    err = validate_schedule_input("interval", None, -5)
    assert err is not None and "负数" in err


# ─── 3) add_job：失败上抛、正常注册 ──────────────────────

class _FakeScheduler:
    """桩调度器：记录 add_job 调用，可注入异常；get_job 供 _persist_next_run 短路。"""

    def __init__(self, raise_on_add: Exception | None = None):
        self.added: list[dict] = []
        self.raise_on_add = raise_on_add

    def add_job(self, **kwargs):
        if self.raise_on_add:
            raise self.raise_on_add
        self.added.append(kwargs)

    def remove_job(self, job_id):
        pass

    def get_job(self, job_id):
        return None


def _make_svc(monkeypatch, fake):
    monkeypatch.setattr(ss, "get_scheduler", lambda: fake)
    return SchedulerService()


def _job(**overrides):
    kw = dict(
        id=7, name="每日巡检", enabled=True,
        schedule_type="cron", cron_expression="0 8 * * *",
        interval_seconds=3600, run_at=None, template_id=1,
    )
    kw.update(overrides)
    return SimpleNamespace(**kw)


def test_add_job_invalid_cron_raises(monkeypatch):
    """绕过路由预校验的遗留坏行：注册必须上抛而非静默。"""
    fake = _FakeScheduler()
    svc = _make_svc(monkeypatch, fake)
    with pytest.raises(RuntimeError, match="注册失败"):
        asyncio.run(svc.add_job(_job(cron_expression="99 * * * *")))
    assert fake.added == []


def test_add_job_unsupported_type_raises(monkeypatch):
    fake = _FakeScheduler()
    svc = _make_svc(monkeypatch, fake)
    with pytest.raises(RuntimeError):
        asyncio.run(svc.add_job(_job(schedule_type="banana")))
    assert fake.added == []


def test_add_job_once_requires_run_at(monkeypatch):
    fake = _FakeScheduler()
    svc = _make_svc(monkeypatch, fake)
    with pytest.raises(RuntimeError, match="注册失败"):
        asyncio.run(svc.add_job(_job(schedule_type=ScheduleType.ONCE)))
    assert fake.added == []


def test_add_job_once_registers_date_trigger(monkeypatch):
    fake = _FakeScheduler()
    svc = _make_svc(monkeypatch, fake)
    future = datetime.now() + timedelta(hours=1)
    asyncio.run(svc.add_job(_job(schedule_type=ScheduleType.ONCE, run_at=future)))
    assert len(fake.added) == 1
    assert fake.added[0]["misfire_grace_time"] is None
    trigger = fake.added[0]["trigger"]
    assert trigger.run_date.replace(tzinfo=None) == future


def test_add_job_scheduler_error_propagates(monkeypatch):
    fake = _FakeScheduler(raise_on_add=RuntimeError("aps down"))
    svc = _make_svc(monkeypatch, fake)
    with pytest.raises(RuntimeError, match="注册失败"):
        asyncio.run(svc.add_job(_job()))


def test_add_job_valid_registers(monkeypatch):
    fake = _FakeScheduler()
    svc = _make_svc(monkeypatch, fake)
    asyncio.run(svc.add_job(_job()))
    assert len(fake.added) == 1
    assert fake.added[0]["id"] == "7"
    assert fake.added[0]["misfire_grace_time"] == 300


def test_add_job_disabled_skips(monkeypatch):
    """禁用任务：不注册也不报错（即便 cron 非法）。"""
    fake = _FakeScheduler()
    svc = _make_svc(monkeypatch, fake)
    asyncio.run(svc.add_job(_job(enabled=False, cron_expression="99 * * * *")))
    assert fake.added == []