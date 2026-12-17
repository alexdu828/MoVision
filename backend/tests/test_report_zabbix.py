"""单次报告 Zabbix 告警构建：触发对象过滤、异常路径关闭客户端。"""

import asyncio
from types import SimpleNamespace

from app.routers import reports as reports_mod


class _FakeZabbixClient:
    def __init__(self, problems, fail=False):
        self._problems = problems
        self._fail = fail
        self.calls = []
        self.closed = False
        self._client = SimpleNamespace(aclose=self._aclose)

    async def _aclose(self):
        self.closed = True

    async def call(self, method, params):
        self.calls.append((method, params))
        if self._fail:
            raise RuntimeError("zabbix down")
        if method == "problem.get":
            return self._problems
        if method == "trigger.get":
            return [{"triggerid": "T1", "hosts": [
                {"hostid": "1", "host": "web-01", "name": "web-01"},
            ]}]
        return []


def _result(host_id=1):
    return SimpleNamespace(host_id=host_id)


def test_build_zabbix_alerts_filters_non_trigger_and_closes(monkeypatch):
    fake = _FakeZabbixClient([
        {"eventid": "1", "name": "CPU 高", "severity": "4", "clock": "1700000000",
         "acknowledged": "1", "object": "0", "objectid": "T1"},
        {"eventid": "2", "name": "内部事件", "severity": "2", "clock": "1700000001",
         "acknowledged": "0", "object": "1", "objectid": "I9"},
    ])

    async def fake_get_client(_user=None):
        return fake

    monkeypatch.setattr(reports_mod, "get_zabbix_client", fake_get_client)
    alerts = asyncio.run(reports_mod._build_zabbix_alerts([_result()], None))

    trigger_calls = [p for m, p in fake.calls if m == "trigger.get"]
    assert len(trigger_calls) == 1
    assert trigger_calls[0]["triggerids"] == ["T1"]
    first = next(a for a in alerts if a["name"] == "CPU 高")
    assert first["severity"] == 4
    assert first["host_name"] == "web-01"
    assert first["clock"] == 1700000000
    assert first["acknowledged"] is True
    assert fake.closed is True


def test_build_zabbix_alerts_closes_on_error(monkeypatch):
    fake = _FakeZabbixClient([], fail=True)

    async def fake_get_client(_user=None):
        return fake

    monkeypatch.setattr(reports_mod, "get_zabbix_client", fake_get_client)
    alerts = asyncio.run(reports_mod._build_zabbix_alerts([_result()], None))

    assert alerts == []
    assert fake.closed is True
