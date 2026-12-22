"""巡检执行引擎回归：阈值非法输入/ne/0 阈值、matched_items 空数组与 null 语义、
趋势预取同步跟随实例选择。纯桩服务，不触 DB/网络。"""

import asyncio
import time
from types import SimpleNamespace

from app.models.models import Severity
from app.services.inspector import InspectionEngine


def _fresh_item(**overrides):
    item = {
        "itemid": "1001", "hostid": "10", "name": "CPU 使用率",
        "key_": "system.cpu.util[,user]", "value_type": "0", "units": "%",
        "lastvalue": "50", "prevvalue": "5",
        "lastclock": str(int(time.time())), "state": "0", "delay": "60s",
    }
    item.update(overrides)
    return item


class _StubItemService:
    def __init__(self, items):
        self._items = items

    async def get_by_host(self, host_id, search=None):
        return list(self._items)

    async def get_by_keys(self, host_id, keys):
        return [it for it in self._items if it.get("key_") in keys]


class _StubHistoryService:
    pass


class _StubClient:
    async def call(self, method, params=None):
        return []


def _run(checks, items, engine=None):
    engine = engine or InspectionEngine("dummy-token")
    task = SimpleNamespace(id=1)
    host = {"hostid": "10", "name": "db-01", "interfaces": [{"ip": "10.0.0.1"}]}
    results = asyncio.run(engine._check_single_host(
        host, checks, _StubClient(), _StubItemService(items),
        _StubHistoryService(), task,
    ))
    # 告警状态伪检查项由 Zabbix 活动问题合成，单独测试；本组用例只断言模板检查项
    return [r for r in results if r.check_type != "alert_status"]


# ─── 阈值判断 ────────────────────────────────────────────

def test_evaluate_threshold_invalid_inputs_are_unknown():
    eng = InspectionEngine("dummy-token")
    check = {"warning": {"operator": "gt", "value": 80},
             "error": {"operator": "gt", "value": 90}}
    for bad in (None, True, False, float("nan"), float("inf"), float("-inf"), "50"):
        assert eng._evaluate_threshold(bad, check) == Severity.UNKNOWN

    for bad_check in (
        {"warning": {"operator": "around", "value": 1}},
        {"warning": {"operator": "gt", "value": "bad"}},
        {"warning": {"operator": "gt", "value": float("nan")}},
        {"warning": {"operator": "gt", "value": float("inf")}},
        {"error": {"operator": "bad", "value": 1},
         "warning": {"operator": "gt", "value": 1}},
    ):
        assert eng._evaluate_threshold(1.0, bad_check) == Severity.UNKNOWN


def test_evaluate_threshold_ne_and_zero_valid():
    eng = InspectionEngine("dummy-token")
    assert eng._evaluate_threshold(0.0, {"warning": {"operator": "gt", "value": 0}}) == Severity.HEALTHY
    assert eng._evaluate_threshold(1.0, {"warning": {"operator": "gt", "value": 0}}) == Severity.WARNING
    assert eng._evaluate_threshold(1.0, {"warning": {"operator": "ne", "value": 0}}) == Severity.WARNING
    assert eng._evaluate_threshold(0.0, {"warning": {"operator": "ne", "value": 0}}) == Severity.HEALTHY
    assert eng._evaluate_threshold(0.0, {"error": {"operator": "ne", "value": 0}}) == Severity.HEALTHY


def test_describe_threshold_ne_and_zero():
    eng = InspectionEngine("dummy-token")
    assert eng._describe_threshold({"operator": "ne", "value": 0}) == "≠ 0"
    assert eng._describe_threshold({"operator": "gt", "value": 0}) == "> 0"
    assert eng._describe_threshold({"operator": "gt", "value": None}) == ""
    assert eng._describe_threshold({}) == ""


# ─── matched_items 语义 ──────────────────────────────────

CPU_CHECK = {
    "type": "cpu_usage", "name": "CPU 使用率",
    "item_key": "system.cpu.util[,user]",
    "warning": {"operator": "gt", "value": 80},
    "enabled": True,
}


def test_matched_items_empty_array_means_none_selected():
    check = dict(CPU_CHECK, matched_items=[])
    results = _run([check], [_fresh_item()])
    assert len(results) == 1
    assert results[0].severity == Severity.UNKNOWN
    assert "未选择匹配实例" in results[0].current_value

    # null / 缺省 = 不筛选
    check_null = dict(CPU_CHECK, matched_items=None)
    results = _run([check_null], [_fresh_item()])
    assert len(results) == 1 and results[0].severity == Severity.HEALTHY
    results = _run([CPU_CHECK], [_fresh_item()])
    assert len(results) == 1 and results[0].severity == Severity.HEALTHY


def test_missing_item_reason_still_item_not_found():
    check = dict(CPU_CHECK, item_key="no.such.key")
    results = _run([check], [_fresh_item()])
    assert len(results) == 1
    assert results[0].severity == Severity.UNKNOWN
    assert "监控项不存在" in results[0].current_value


DISK_CHECK = {
    "type": "disk_usage", "name": "磁盘使用率",
    "item_key": "vfs.fs.size",
    "warning": {"operator": "gt", "value": 80},
    "enabled": True,
}


def _disk_items():
    return [
        _fresh_item(itemid="1", key_="vfs.fs.size[/a,pused]", lastvalue="50"),
        _fresh_item(itemid="2", key_="vfs.fs.size[/b,pused]", lastvalue="70"),
    ]


def test_matched_items_filters_results_and_trend_prefetch():
    captured = []

    async def fake_fetch(client, item_ids):
        captured.append(list(item_ids))
        return {}

    eng = InspectionEngine("dummy-token")
    eng._fetch_trends = fake_fetch

    # 部分选择：只执行并预取 /a
    results = _run([dict(DISK_CHECK, matched_items=["/a"])], _disk_items(), eng)
    assert [r.instance for r in results] == ["/a"]
    assert results[0].severity == Severity.HEALTHY
    assert captured[-1] == [1]

    # 全不选：不执行任何实例，也不预取趋势
    results = _run([dict(DISK_CHECK, matched_items=[])], _disk_items(), eng)
    assert len(results) == 1 and results[0].severity == Severity.UNKNOWN
    assert "未选择匹配实例" in results[0].current_value
    assert captured[-1] == [1]  # 未再次调用预取

    # null = 不筛选：两实例都执行、都预取
    results = _run([dict(DISK_CHECK, matched_items=None)], _disk_items(), eng)
    assert sorted(r.instance for r in results) == ["/a", "/b"]
    assert captured[-1] == [1, 2]


def test_alert_status_pseudo_check_from_active_problems():
    class _ProblemClient:
        async def call(self, method, params=None):
            if method == "problem.get":
                return [
                    {"eventid": "1", "name": "High CPU", "severity": "4", "acknowledged": "0"},
                    {"eventid": "2", "name": "Info", "severity": "1", "acknowledged": "0"},
                ]
            return []

    eng = InspectionEngine("dummy-token")
    task = SimpleNamespace(id=7)
    host = {"hostid": "10", "name": "db-01", "interfaces": [{"ip": "10.0.0.1"}]}
    results = asyncio.run(eng._check_single_host(
        host, [CPU_CHECK], _ProblemClient(), _StubItemService([_fresh_item()]),
        _StubHistoryService(), task,
    ))
    alert = [r for r in results if r.check_type == "alert_status"][0]
    assert alert.task_id == 7
    assert alert.severity == Severity.CRITICAL
    assert alert.raw_value == 1.0
    assert alert.detail["max_severity"] == 4
