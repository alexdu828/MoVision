"""侧边栏导航徽标接口单测：未送达报告计数与 Zabbix 故障数降级。"""

import asyncio
import time
from datetime import date, datetime

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.models import DigestReport
from app.routers.reports import nav

USER = type("TP", (), {"sub": "admin", "role": "admin", "pv": 0})()


class _FakeHttpClient:
    def __init__(self):
        self.closed = False

    async def aclose(self):
        self.closed = True


class _FakeZabbixClient:
    def __init__(self):
        self._client = _FakeHttpClient()


@pytest.fixture(autouse=True)
def _reset_nav_cache(monkeypatch):
    monkeypatch.setattr(nav, "_active_problems_cache", None)


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine, tables=[DigestReport.__table__])
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _mk_digest(db, status="success", biz_day=date(2026, 12, 1)):
    db.add(DigestReport(
        period_type="weekly",
        plan_id=0,
        date_start=datetime(2026, 11, 24, 0, 0),
        date_end=datetime(2026, 12, 1, 0, 0),
        biz_date=biz_day,
        status=status,
    ))
    db.commit()


def test_nav_badges_counts_failed_reports_and_active_problems(db, monkeypatch):
    _mk_digest(db, "send_failed", date(2026, 12, 1))
    _mk_digest(db, "send_failed", date(2026, 12, 2))
    _mk_digest(db, "success", date(2026, 12, 3))

    fake_client = _FakeZabbixClient()

    async def _fake_get_client(user=None):
        return fake_client

    async def _fake_fetch(client, groupids=None, limit=100):
        assert client is fake_client
        return [{"eventid": i} for i in range(4)]

    monkeypatch.setattr(nav, "get_zabbix_client", _fake_get_client)
    monkeypatch.setattr(nav, "_fetch_zabbix_problems", _fake_fetch)

    res = asyncio.run(nav.get_nav_badges(db=db, user=USER))

    assert res == {"active_problems": 4, "failed_reports": 2}
    assert fake_client._client.closed is True


def test_nav_badges_caches_active_problems_until_expiry(db, monkeypatch):
    calls = {"clients": 0, "fetches": 0}

    async def _fake_get_client(user=None):
        calls["clients"] += 1
        return _FakeZabbixClient()

    async def _fake_fetch(client, groupids=None, limit=100):
        calls["fetches"] += 1
        return [{"eventid": 1}]

    monkeypatch.setattr(nav, "get_zabbix_client", _fake_get_client)
    monkeypatch.setattr(nav, "_fetch_zabbix_problems", _fake_fetch)

    first = asyncio.run(nav.get_nav_badges(db=db, user=USER))
    second = asyncio.run(nav.get_nav_badges(db=db, user=USER))
    assert first == second == {"active_problems": 1, "failed_reports": 0}
    assert calls == {"clients": 1, "fetches": 1}

    # 缓存过期后重新拉取 Zabbix
    monkeypatch.setattr(nav, "_active_problems_cache", (time.monotonic() - 1, 1))
    third = asyncio.run(nav.get_nav_badges(db=db, user=USER))
    assert third["active_problems"] == 1
    assert calls == {"clients": 2, "fetches": 2}


def test_nav_badges_short_caches_zabbix_failure(db, monkeypatch):
    calls = {"clients": 0}

    async def _boom(user=None):
        calls["clients"] += 1
        raise RuntimeError("zabbix down")

    monkeypatch.setattr(nav, "get_zabbix_client", _boom)

    assert asyncio.run(nav.get_nav_badges(db=db, user=USER))["active_problems"] is None
    assert asyncio.run(nav.get_nav_badges(db=db, user=USER))["active_problems"] is None
    assert calls["clients"] == 1


def test_nav_badges_degrades_when_zabbix_unavailable(db, monkeypatch):
    _mk_digest(db, "send_failed")

    async def _boom(user=None):
        raise RuntimeError("zabbix down")

    monkeypatch.setattr(nav, "get_zabbix_client", _boom)

    res = asyncio.run(nav.get_nav_badges(db=db, user=USER))

    assert res == {"active_problems": None, "failed_reports": 1}
