"""P1：Zabbix 只读白名单 + 采集游标/采集日志测试。"""
import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.models import (
    CollectionCursor, CollectionRun, InspectionTemplate, TaskStatus,
)
from app.services import scheduler_service as ss
from app.zabbix.client import READ_ONLY_METHODS, ZabbixAPIError, ZabbixClient


def _session():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


class _FakeResp:
    def __init__(self, payload):
        self._payload = payload
        self.text = ""

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _FakeHTTP:
    def __init__(self):
        self.calls = []

    async def post(self, url, json=None, headers=None):
        self.calls.append((url, json, headers))
        return _FakeResp({"jsonrpc": "2.0", "result": ["ok"], "id": json["id"]})


def test_write_method_rejected_before_network():
    client = ZabbixClient(url="https://z.example/api_jsonrpc.php")
    http = _FakeHTTP()
    client._client = http
    with pytest.raises(ZabbixAPIError) as exc:
        asyncio.run(client.call("host.create", {"host": "x"}))
    assert exc.value.code == 403
    assert http.calls == []
    assert "host.create" not in READ_ONLY_METHODS
    assert asyncio.run(client.call("host.get", {"output": ["hostid"]})) == ["ok"]
    assert len(http.calls) == 1


def test_login_allowed_and_read_methods_cover_services():
    assert {"user.login", "host.get", "item.get", "trend.get",
            "forecast.get", "timeleft.get"} <= READ_ONLY_METHODS


def test_public_apiinfo_version_omits_bearer_auth():
    client = ZabbixClient(url="https://z.example/api_jsonrpc.php")
    http = _FakeHTTP()
    client._client = http
    client._auth_token = "secret-token"

    asyncio.run(client.call("apiinfo.version", {}))
    assert "Authorization" not in http.calls[-1][2]

    asyncio.run(client.call("host.get", {"output": ["hostid"]}))
    assert http.calls[-1][2]["Authorization"] == "Bearer secret-token"


def test_client_retries_transient_transport_error(monkeypatch):
    """断连/对端关闭等传输异常应重试，第二次成功不影响调用方。"""
    import httpx
    from app.config import settings

    monkeypatch.setattr(settings, "ZABBIX_RETRY_BACKOFF_SECONDS", 0)

    class FlakyHTTP:
        def __init__(self):
            self.calls = 0

        async def post(self, url, json=None, headers=None):
            self.calls += 1
            if self.calls == 1:
                raise httpx.RemoteProtocolError(
                    "Server disconnected without sending a response.")
            return _FakeResp({"jsonrpc": "2.0", "result": ["ok"], "id": json["id"]})

    client = ZabbixClient(url="https://z.example/api_jsonrpc.php")
    http = FlakyHTTP()
    client._client = http
    assert asyncio.run(client.call("host.get", {"output": ["hostid"]})) == ["ok"]
    assert http.calls == 2


def test_client_transport_retry_exhausted_keeps_exception_class(monkeypatch):
    """重试耗尽后抛 ZabbixAPIError，空 str 异常仍带类名，避免任务错误为空。"""
    import httpx
    from app.config import settings

    monkeypatch.setattr(settings, "ZABBIX_RETRY_BACKOFF_SECONDS", 0)

    class DeadHTTP:
        def __init__(self):
            self.calls = 0

        async def post(self, url, json=None, headers=None):
            self.calls += 1
            raise httpx.ConnectError("")

    client = ZabbixClient(url="https://z.example/api_jsonrpc.php")
    http = DeadHTTP()
    client._client = http
    with pytest.raises(ZabbixAPIError) as exc:
        asyncio.run(client.call("host.get", {}))
    assert http.calls == 3
    assert "host.get" in str(exc.value)
    assert "ConnectError" in str(exc.value)


def test_client_does_not_retry_non_transient_http_error(monkeypatch):
    """普通 4xx 不属于瞬时链路故障，直接失败不重试。"""
    import httpx
    from app.config import settings

    monkeypatch.setattr(settings, "ZABBIX_RETRY_BACKOFF_SECONDS", 0)

    class ForbiddenHTTP:
        def __init__(self):
            self.calls = 0

        async def post(self, url, json=None, headers=None):
            self.calls += 1
            req = httpx.Request("POST", url)
            return httpx.Response(403, request=req)

    client = ZabbixClient(url="https://z.example/api_jsonrpc.php")
    http = ForbiddenHTTP()
    client._client = http
    with pytest.raises(ZabbixAPIError) as exc:
        asyncio.run(client.call("host.get", {}))
    assert http.calls == 1
    assert exc.value.code == 403


def test_collect_incremental_skips_fresh_cursor_and_full_recollects(monkeypatch):
    db = _session()
    try:
        db.add_all([
            InspectionTemplate(id=1, name="A", host_group_ids=[1], checks=[], enabled=True),
            InspectionTemplate(id=2, name="B", host_group_ids=[1], checks=[], enabled=True),
        ])
        db.commit()

        async def fake_conn(_db):
            return "tok", "http://z", 10, True

        monkeypatch.setattr(ss, "_resolve_zabbix_conn", fake_conn)
        seq = iter(range(1, 100))

        class FakeEngine:
            def __init__(self, *a, **kw):
                pass

            async def run(self, template, db, trigger_type="manual", task=None):
                now = datetime.now()
                return SimpleNamespace(id=next(seq), status=TaskStatus.COMPLETED,
                                       started_at=now, finished_at=now, error_message=None)

        monkeypatch.setattr(ss, "InspectionEngine", FakeEngine)

        first = asyncio.run(ss.collect_templates(db, mode="incremental"))
        assert first == [1, 2]
        assert db.query(CollectionCursor).count() == 2
        run1 = db.query(CollectionRun).order_by(CollectionRun.id.desc()).first()
        assert run1.mode == "incremental" and run1.status == "success"
        assert run1.collected_count == 2 and run1.skipped_count == 0

        second = asyncio.run(ss.collect_templates(db, mode="incremental"))
        assert second == []
        run2 = db.query(CollectionRun).order_by(CollectionRun.id.desc()).first()
        assert run2.collected_count == 0 and run2.skipped_count == 2

        full = asyncio.run(ss.collect_templates(db, mode="full"))
        assert full == [3, 4]
        run3 = db.query(CollectionRun).order_by(CollectionRun.id.desc()).first()
        assert run3.mode == "full" and run3.collected_count == 2 and run3.skipped_count == 0
        cursors = {c.template_id: c.last_task_id for c in db.query(CollectionCursor).all()}
        assert cursors == {1: 3, 2: 4}
    finally:
        db.close()


def test_collect_logs_failed_task_and_does_not_advance_cursor(monkeypatch):
    db = _session()
    try:
        db.add(InspectionTemplate(id=1, name="A", host_group_ids=[1], checks=[], enabled=True))
        db.commit()

        async def fake_conn(_db):
            return "tok", "http://z", 10, True

        monkeypatch.setattr(ss, "_resolve_zabbix_conn", fake_conn)

        class FakeEngine:
            def __init__(self, *a, **kw):
                pass

            async def run(self, template, db, trigger_type="manual", task=None):
                now = datetime.now()
                return SimpleNamespace(id=9, status=TaskStatus.FAILED,
                                       started_at=now, finished_at=now,
                                       error_message="zabbix timeout")

        monkeypatch.setattr(ss, "InspectionEngine", FakeEngine)
        assert asyncio.run(ss.collect_templates(db, mode="incremental")) == [9]
        run = db.query(CollectionRun).first()
        assert run.status == "failed" and "zabbix timeout" in run.error
        assert db.query(CollectionCursor).count() == 0
    finally:
        db.close()


def test_resolve_zabbix_conn_keeps_real_error(monkeypatch):
    """凭据解析失败时上抛真实原因，供调度任务记录与通知。"""
    import app.routers.auth as auth_mod

    class FakeError(Exception):
        detail = "Zabbix API 暂时不可达（RemoteProtocolError），请检查 Zabbix 服务/网络后重试。"

    async def fake_client():
        raise FakeError()

    monkeypatch.setattr(auth_mod, "get_zabbix_client", fake_client)
    with pytest.raises(RuntimeError) as exc:
        asyncio.run(ss._resolve_zabbix_conn(None))
    assert "暂时不可达" in str(exc.value)
