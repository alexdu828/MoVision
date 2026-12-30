"""评审 C1 回归：数据新鲜度 / 主机可用性校验。

背景：主机失联或监控项停更时 Zabbix 冻结 lastvalue 为历史值，旧引擎直接判阈值，
产出系统性假"健康"（3 天未上报仍 HEALTHY）。

覆盖：delay 解析、新鲜度闸门（陈旧/不受支持/新鲜/从未采集/低频不误杀）、
_check_single_host 端到端（桩服务，无 DB/网络）、_execute_checks 禁用主机过滤。
"""

import asyncio
import time
from types import SimpleNamespace

from app.models.models import Severity
from app.services import inspector as inspector_mod
from app.services.inspector import InspectionEngine


def _stub_item(**overrides) -> dict:
    """Zabbix item.get 桩返回（含 C1 新增 lastclock/state/delay 字段）。"""
    item = {
        "itemid": "10001",
        "hostid": "10",
        "name": "CPU 使用率",
        "key_": "system.cpu.util[,user]",
        "value_type": "0",
        "units": "%",
        "lastvalue": "99",
        "prevvalue": "5",
        "lastclock": str(int(time.time())),  # 默认 1 秒前上报 → 新鲜
        "state": "0",
        "delay": "60s",
    }
    item.update(overrides)
    return item


# CPU 99 > warning 90：无闸门时旧实现会判 WARNING——陈旧数据必须被闸门拦截
_CPU_CHECK = {
    "name": "CPU 使用率",
    "type": "cpu_usage",
    "enabled": True,
    "item_key": "system.cpu.util[,user]",
    "warning": {"operator": "gt", "value": 90},
}


class _StubItemService:
    def __init__(self, items):
        self._items = items

    async def get_by_host(self, host_id, search=None):
        return self._items

    async def get_by_keys(self, host_id, keys):
        return self._items


class _StubHistoryService:
    pass


class _StubClient:
    pass


def _run_single_host(items, checks=None):
    """直接驱动 _check_single_host（桩服务，无 DB/网络）。"""
    engine = InspectionEngine("dummy-token")
    task = SimpleNamespace(id=1)
    host = {"hostid": "10", "name": "db-01", "interfaces": [{"ip": "10.0.0.1"}]}
    return asyncio.run(engine._check_single_host(
        host, checks if checks is not None else [_CPU_CHECK],
        _StubClient(), _StubItemService(items), _StubHistoryService(), task,
    ))


class _FakeZabbixClient:
    """host.get/item.get 分发桩（_execute_checks 用，无网络）。"""

    def __init__(self, hosts, items):
        self._hosts = hosts
        self._items = items
        self.calls: list[str] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def call(self, method, params):
        self.calls.append(method)
        if method == "host.get":
            return self._hosts
        if method == "item.get":
            return self._items
        return []


def _template():
    return SimpleNamespace(id=1, checks=[_CPU_CHECK], host_group_ids=[1], host_ids=None)


# ─── 1) delay 解析 ─────────────────────────────────────────────

def test_parse_delay_seconds():
    eng = InspectionEngine("dummy-token")
    assert eng._parse_delay_seconds("30s") == 30
    assert eng._parse_delay_seconds("5m") == 300
    assert eng._parse_delay_seconds("1h") == 3600
    assert eng._parse_delay_seconds("1d") == 86400
    # 灵活间隔：取尾段单位近似
    assert eng._parse_delay_seconds("1/30s") == 30
    assert eng._parse_delay_seconds("0/1-5,1h") == 3600
    # 无单位纯数字按秒解析（Zabbix 部分监控项返回 "86400"）
    assert eng._parse_delay_seconds("86400") == 86400
    # 默认采集间隔 / 无法识别 → None（回落宽限窗口下限）
    assert eng._parse_delay_seconds("0") is None
    assert eng._parse_delay_seconds("") is None
    assert eng._parse_delay_seconds(None) is None
    assert eng._parse_delay_seconds("flexible") is None


# ─── 2) 新鲜度闸门 ─────────────────────────────────────────────

def test_gate_stale_item_flagged():
    eng = InspectionEngine("dummy-token")
    old = str(int(time.time()) - 86400)  # 1 天前上报，delay 60s → 窗口 600s → 陈旧
    issue = eng._freshness_issue(_stub_item(lastclock=old))
    assert issue is not None and issue["kind"] == "stale"
    assert "数据陈旧" in issue["reason"] and "末次上报" in issue["reason"]


def test_gate_fresh_item_passes():
    eng = InspectionEngine("dummy-token")
    assert eng._freshness_issue(_stub_item()) is None


def test_gate_long_interval_item_not_false_killed():
    """低频项按 2×采集间隔计算窗口，不被 600s 宽限下限误杀。"""
    eng = InspectionEngine("dummy-token")
    # delay=1d → 窗口 max(2d, 600s)=2d；1 天前上报 → 仍新鲜
    assert eng._freshness_issue(
        _stub_item(delay="1d", lastclock=str(int(time.time()) - 86400))) is None
    # 3 天前上报 → 超 2d 窗口 → 陈旧
    issue = eng._freshness_issue(
        _stub_item(delay="1d", lastclock=str(int(time.time()) - 3 * 86400)))
    assert issue is not None and issue["kind"] == "stale"


def test_gate_numeric_day_interval_item_not_false_killed():
    """delay 无单位 "86400" 按秒解析：日更指标 21h 前上报仍新鲜。"""
    eng = InspectionEngine("dummy-token")
    assert eng._freshness_issue(
        _stub_item(delay="86400", lastclock=str(int(time.time()) - 21 * 3600))) is None
    issue = eng._freshness_issue(
        _stub_item(delay="86400", lastclock=str(int(time.time()) - 3 * 86400)))
    assert issue is not None and issue["kind"] == "stale"


def test_gate_push_or_daily_item_not_false_stale():
    """无固定采集间隔的推送/依赖/计算项（delay=0）不按 10 分钟窗口误判陈旧。"""
    eng = InspectionEngine("dummy-token")
    old = str(int(time.time()) - 21 * 3600)
    # 依赖/计算/trapper 项：每日 00:05 更新属正常
    for item_type in ("2", "15", "17", "18"):
        assert eng._freshness_issue(
            _stub_item(type=item_type, delay="0", lastclock=old)) is None
    # 轮询类 item（type=0）无显式间隔仍按宽限窗口拦截冻结数据
    issue = eng._freshness_issue(_stub_item(type="0", delay="0", lastclock=old))
    assert issue is not None and issue["kind"] == "stale"


def test_gate_unsupported_item_flagged():
    eng = InspectionEngine("dummy-token")
    issue = eng._freshness_issue(_stub_item(state="1"))
    assert issue is not None and issue["kind"] == "unsupported"


def test_gate_never_polled_not_double_judged():
    """lastclock=0/缺失（从未采集）：不走陈旧路径，由既有空值 UNKNOWN 路径处理。"""
    eng = InspectionEngine("dummy-token")
    assert eng._freshness_issue(_stub_item(lastclock="0")) is None
    assert eng._freshness_issue(_stub_item(lastclock="")) is None


# ─── 3) 端到端：陈旧→UNKNOWN、新鲜→正常判定 ─────────────────────

def test_check_single_host_stale_item_is_unknown():
    """陈旧数据：即使值超阈值（99>90）也不得判 CRITICAL，应 UNKNOWN + 原因。"""
    old = str(int(time.time()) - 7 * 86400)  # 7 天未上报
    results = _run_single_host([_stub_item(lastclock=old)])
    assert len(results) == 1
    r = results[0]
    assert r.severity == Severity.UNKNOWN
    assert r.current_value.startswith("N/A") and "数据陈旧" in r.current_value
    assert r.detail and r.detail.get("freshness", {}).get("kind") == "stale"
    assert r.raw_value is None


def test_check_single_host_fresh_item_evaluated():
    """新鲜数据：正常阈值判定路径不受影响（99 > warning 90 → WARNING）。"""
    results = _run_single_host([_stub_item()])
    assert len(results) == 1
    assert results[0].severity == Severity.WARNING
    assert results[0].current_value == "99"


# ─── 4) 禁用主机过滤 ───────────────────────────────────────────

def test_execute_checks_skips_disabled_hosts(monkeypatch):
    hosts = [
        {"hostid": "10", "name": "db-01", "status": "0", "interfaces": [{"ip": "10.0.0.1"}]},
        {"hostid": "11", "name": "db-02-disabled", "status": "1", "interfaces": []},
    ]
    fake = _FakeZabbixClient(hosts, [_stub_item()])
    monkeypatch.setattr(inspector_mod, "ZabbixClient", lambda **kw: fake)
    engine = InspectionEngine("dummy-token")
    results = asyncio.run(engine._execute_checks(_template(), SimpleNamespace(id=1)))
    assert {r.host_name for r in results} == {"db-01"}  # 禁用主机不参评
    assert fake.calls.count("host.get") == 1


def test_execute_checks_all_disabled_returns_empty(monkeypatch):
    hosts = [{"hostid": "11", "name": "db-02-disabled", "status": "1", "interfaces": []}]
    fake = _FakeZabbixClient(hosts, [])
    monkeypatch.setattr(inspector_mod, "ZabbixClient", lambda **kw: fake)
    engine = InspectionEngine("dummy-token")
    assert asyncio.run(engine._execute_checks(_template(), SimpleNamespace(id=1))) == []


def test_run_failure_records_exception_class_when_str_empty(monkeypatch):
    """异常 str 为空（如 httpx.ConnectError('')）时落库异常类名，任务错误不再为空。"""
    import httpx
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker
    from app.database import Base
    from app.models.models import TaskStatus

    engine_db = create_engine("sqlite://")

    @event.listens_for(engine_db, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine_db)
    db = sessionmaker(bind=engine_db)()
    try:
        eng = InspectionEngine("dummy-token")

        async def boom(template, task):
            raise httpx.ConnectError("")

        monkeypatch.setattr(eng, "_execute_checks", boom)
        task = asyncio.run(eng.run(SimpleNamespace(id=1, name="模板"), db,
                                   trigger_type="manual"))
        assert task.status == TaskStatus.FAILED
        assert task.error_message == "ConnectError"
    finally:
        db.close()