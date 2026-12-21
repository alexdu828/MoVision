"""单次报告 Zabbix 告警构建与近期已处理故障查询测试。"""

import asyncio
import time
from types import SimpleNamespace

from app.routers.reports import zabbix as reports_mod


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


class _FakeResolvedClient:
    def __init__(self, recoveries, problems, triggers):
        self._recoveries = recoveries
        self._problems = problems
        self._triggers = triggers
        self.calls = []
        self.closed = False
        self._client = SimpleNamespace(aclose=self._aclose)

    async def _aclose(self):
        self.closed = True

    async def call(self, method, params):
        self.calls.append((method, params))
        if method == "event.get":
            if str(params.get("value")) == "0":
                return self._recoveries
            if str(params.get("value")) == "1":
                return self._problems
        if method == "trigger.get":
            return self._triggers
        return []


def test_fetch_zabbix_resolved_problems_filters_and_matches():
    recoveries = [
        {"eventid": "R1", "objectid": "T1", "clock": "1700000200", "name": "CPU 高", "suppressed": "0"},
        {"eventid": "R2", "objectid": "T2", "clock": "1700000150", "name": "磁盘满", "suppressed": "0"},
        {"eventid": "R3", "objectid": "T1", "clock": "1700000100", "name": "CPU 高", "suppressed": "1"},
        {"eventid": "R4", "objectid": "T3", "clock": "1700000050", "name": "内存高", "suppressed": "0"},
        {"eventid": "R5", "objectid": "T4", "clock": "1700000010", "name": "从属", "suppressed": "0"},
    ]
    problems = [
        {"eventid": "P1", "objectid": "T1", "clock": "1700000000", "name": "CPU 高",
         "severity": "4", "acknowledged": "1", "r_eventid": "R1", "suppressed": "0", "cause_eventid": "0"},
        {"eventid": "P2", "objectid": "T2", "clock": "1699999000", "name": "磁盘满",
         "severity": "3", "acknowledged": "0", "r_eventid": "R2", "suppressed": "0", "cause_eventid": "0"},
        {"eventid": "P4", "objectid": "T3", "clock": "1699999000", "name": "内存高",
         "severity": "2", "acknowledged": "0", "r_eventid": "R4", "suppressed": "0", "cause_eventid": "0"},
        {"eventid": "P5", "objectid": "T4", "clock": "1699999000", "name": "从属",
         "severity": "2", "acknowledged": "0", "r_eventid": "R5", "suppressed": "0", "cause_eventid": "C9"},
    ]
    triggers = [
        {"triggerid": "T1", "status": "0", "hosts": [
            {"hostid": "h1", "host": "web-01", "name": "web-01", "status": "0"},
        ]},
        {"triggerid": "T2", "status": "0", "hosts": [
            {"hostid": "h2", "host": "web-02", "name": "web-02", "status": "1"},
        ]},
        {"triggerid": "T3", "status": "1", "hosts": [
            {"hostid": "h3", "host": "web-03", "name": "web-03", "status": "0"},
        ]},
    ]
    fake = _FakeResolvedClient(recoveries, problems, triggers)
    before = int(time.time())
    items = asyncio.run(reports_mod._fetch_zabbix_resolved_problems(fake, limit=10, days=7))

    assert len(items) == 1
    item = items[0]
    assert item["eventid"] == "P1"
    assert item["recovery_eventid"] == "R1"
    assert item["name"] == "CPU 高"
    assert item["severity"] == 4
    assert item["severity_label"] == "严重"
    assert item["clock"] == 1700000000
    assert item["r_clock"] == 1700000200
    assert item["duration_seconds"] == 200
    assert item["acknowledged"] is True
    assert item["hosts"] == [{"hostid": "h1", "name": "web-01"}]

    rec_call = next(p for m, p in fake.calls if m == "event.get" and str(p.get("value")) == "0")
    assert rec_call["source"] == 0
    assert rec_call["object"] == 0
    assert before - 7 * 86400 - 5 <= rec_call["time_from"] <= before - 7 * 86400 + 5
    assert rec_call["limit"] >= 500

    prob_call = next(p for m, p in fake.calls if m == "event.get" and str(p.get("value")) == "1")
    assert prob_call["source"] == 0
    assert prob_call["object"] == 0
    assert prob_call["time_from"] == rec_call["time_from"] - 90 * 86400
    assert {"T1", "T2", "T3", "T4"} <= set(prob_call["objectids"])

    trigger_call = next(p for m, p in fake.calls if m == "trigger.get")
    assert trigger_call["triggerids"] == ["T1", "T2", "T3"]


def test_fetch_zabbix_resolved_problems_group_filter_and_limit():
    recoveries = [
        {"eventid": "R1", "objectid": "T1", "clock": "1700000100", "name": "旧故障", "suppressed": "0"},
        {"eventid": "R2", "objectid": "T2", "clock": "1700000200", "name": "新故障", "suppressed": "0"},
    ]
    problems = [
        {"eventid": "P1", "objectid": "T1", "clock": "1700000000", "name": "旧故障",
         "severity": "2", "acknowledged": "0", "r_eventid": "R1", "suppressed": "0", "cause_eventid": "0"},
        {"eventid": "P2", "objectid": "T2", "clock": "1700000000", "name": "新故障",
         "severity": "3", "acknowledged": "0", "r_eventid": "R2", "suppressed": "0", "cause_eventid": "0"},
    ]
    triggers = [
        {"triggerid": "T1", "status": "0", "hosts": [
            {"hostid": "h1", "host": "web-01", "name": "web-01", "status": "0"},
        ]},
        {"triggerid": "T2", "status": "0", "hosts": [
            {"hostid": "h2", "host": "web-02", "name": "web-02", "status": "0"},
        ]},
    ]
    fake = _FakeResolvedClient(recoveries, problems, triggers)
    before = int(time.time())
    items = asyncio.run(reports_mod._fetch_zabbix_resolved_problems(fake, groupids=[7], limit=1, days=3))

    assert [it["eventid"] for it in items] == ["P2"]
    event_calls = [p for m, p in fake.calls if m == "event.get"]
    assert len(event_calls) == 2
    assert all(p["groupids"] == [7] for p in event_calls)
    assert before - 3 * 86400 - 5 <= event_calls[0]["time_from"] <= before - 3 * 86400 + 5


def test_resolved_problems_endpoint_closes_client(monkeypatch):
    recoveries = [
        {"eventid": "R1", "objectid": "T1", "clock": "1700000200", "name": "CPU 高", "suppressed": "0"},
    ]
    problems = [
        {"eventid": "P1", "objectid": "T1", "clock": "1700000000", "name": "CPU 高",
         "severity": "4", "acknowledged": "1", "r_eventid": "R1", "suppressed": "0", "cause_eventid": "0"},
    ]
    triggers = [
        {"triggerid": "T1", "status": "0", "hosts": [
            {"hostid": "h1", "host": "web-01", "name": "web-01", "status": "0"},
        ]},
    ]
    fake = _FakeResolvedClient(recoveries, problems, triggers)

    async def fake_get_client(_user=None):
        return fake

    monkeypatch.setattr(reports_mod, "get_zabbix_client", fake_get_client)
    res = asyncio.run(reports_mod.get_zabbix_resolved_problems(
        host_group_ids=None, days=7, limit=10, user=None,
    ))

    assert res["days"] == 7
    assert res["total"] == 1
    assert res["items"][0]["eventid"] == "P1"
    assert fake.closed is True
