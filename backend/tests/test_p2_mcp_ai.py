"""P2 测试：Zabbix MCP 只读白名单/预置/审计脱敏、Token 预警、AI 独立开关、可用率自监控。"""
import asyncio
from datetime import date, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.database import Base
from app.models.models import (
    AICallLog, AuditLog, AvailabilityProbe, CollectionRun, DigestReport,
    InspectionTask, MCPCallLog, MCPServer, SystemSetting, TaskStatus,
)
from app.services.ai import mcp as mcp_registry
from app.services.ai.mcp import (
    MCPToolSpec, call_registered_mcp_tool, discover_mcp_tools,
    is_read_only_mcp_tool,
)
from app.services.ai.mcp_audit import list_mcp_calls, record_mcp_call, redact_sensitive
from app.services.ai.mcp_health import check_mcp_servers
from app.services.ai_usage_service import budget_status, record_ai_call, usage_summary
from app.services.availability_service import record_probe, summarize_availability


def _session(tables):
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine, tables=[t.__table__ for t in tables])
    return sessionmaker(bind=engine)()


class _FakeMCP:
    def __init__(self, name="zabbix-mcp", tools=None, result=None):
        self.server_name = name
        self._tools = tools or []
        self.calls = []
        self._result = result if result is not None else {"value": 1}

    async def list_tools(self):
        return list(self._tools)

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return self._result


def test_zabbix_mcp_read_only_whitelist_filters_write_tools():
    assert is_read_only_mcp_tool("host.get")
    assert is_read_only_mcp_tool("forecast.get")
    assert is_read_only_mcp_tool("get_host_cpu")
    assert not is_read_only_mcp_tool("host.create")
    assert not is_read_only_mcp_tool("problem.acknowledge")
    client = _FakeMCP(tools=[
        MCPToolSpec(server="zabbix-mcp", name="host.get"),
        MCPToolSpec(server="zabbix-mcp", name="host.delete"),
        MCPToolSpec(server="zabbix-mcp", name="forecast.get"),
    ])
    index = asyncio.run(discover_mcp_tools([client]))
    names = sorted(k for k in index)
    assert names == ["mcp__zabbix-mcp__forecast_get", "mcp__zabbix-mcp__host_get"]


def test_registered_mcp_tool_matches_and_blocks_writes():
    client = _FakeMCP(tools=[
        MCPToolSpec(server="zabbix-mcp", name="forecast.get"),
        MCPToolSpec(server="zabbix-mcp", name="host.delete"),
    ], result=[{"value": 88.5}])
    mcp_registry.replace_mcp_clients([client])
    try:
        out = asyncio.run(call_registered_mcp_tool("forecast.get", {"itemids": [1]}))
        assert out == [{"value": 88.5}]
        assert client.calls == [("forecast.get", {"itemids": [1]})]
        with pytest.raises(RuntimeError):
            asyncio.run(call_registered_mcp_tool("host.delete", {}))
    finally:
        mcp_registry.clear_mcp_clients()


def test_mcp_audit_redacts_and_lists():
    db = _session([MCPCallLog])
    try:
        args = {
            "token": "top-secret", "nested": {"password": "p@ss", "host": "db-1"},
            "url": "https://x.test/api?token=url-secret",
        }
        safe = redact_sensitive(args)
        assert safe["token"] == "******"
        assert safe["nested"]["password"] == "******"
        assert "url-secret" not in safe["url"]
        record_mcp_call(db, server="zabbix-mcp", tool="host.get", arguments=args,
                        success=False, error="Bearer abc.def https://x?token=abc",
                        duration_ms=12, operator="admin")
        rows = list_mcp_calls(db)
        assert len(rows) == 1
        assert rows[0]["arguments"]["token"] == "******"
        assert "abc" not in rows[0]["error"]
        assert rows[0]["success"] is False
    finally:
        db.close()


def test_zabbix_mcp_preset_uses_api_url_and_token():
    from app.routers.settings import mcp as router

    db = _session([MCPServer, SystemSetting, AuditLog])
    admin = SimpleNamespace(sub="admin", role="admin", pv=0)
    try:
        db.add(SystemSetting(key="zabbix_api_url", value="https://zbx.example/api_jsonrpc.php"))
        db.add(SystemSetting(key="zabbix_api_token", value="readonly-token"))
        db.commit()
        out = asyncio.run(router.apply_zabbix_mcp_preset(db=db, user=admin, _r=admin))
        assert out["name"] == "zabbix-mcp"
        assert out["url"] == "https://zbx.example/mcp"
        assert out["headers"]["Authorization"] == "******"
        row = db.query(MCPServer).filter(MCPServer.name == "zabbix-mcp").one()
        from app.services.ai.mcp_settings import row_runtime_config
        assert row_runtime_config(row)["headers"]["Authorization"] == "Bearer readonly-token"
        actions = [a.action for a in db.query(AuditLog).all()]
        assert "mcp_server_preset_zabbix" in actions
    finally:
        db.close()


def test_mcp_server_health_reports_tool_count(monkeypatch):
    db = _session([MCPServer])
    try:
        db.add(MCPServer(name="zabbix-mcp", transport="http", url="https://zbx/mcp", enabled=True))
        db.commit()
        monkeypatch.setattr("app.services.ai.mcp_health.build_runtime_client",
                            lambda cfg: _FakeMCP(tools=[MCPToolSpec(server="zabbix-mcp", name="host.get")]))
        rows = asyncio.run(check_mcp_servers(db))
        assert rows[0]["healthy"] is True and rows[0]["tool_count"] == 1
    finally:
        db.close()


def test_token_budget_80_and_100_warning(monkeypatch):
    monkeypatch.setattr(settings, "AI_MONTHLY_TOKEN_BUDGET", 100)
    db = _session([AICallLog])
    try:
        assert budget_status(79, 100)["status"] == "ok"
        assert budget_status(80, 100)["status"] == "warning"
        assert budget_status(100, 100)["status"] == "exceeded"
        record_ai_call(db, scene="digest", model="m", success=True,
                       usage={"total_tokens": 80})
        s = usage_summary(db)
        assert s["budget_status"] == "warning"
        assert s["monthly_budget_ratio"] == 0.8
        assert s["over_budget"] is False
        assert "80%" in s["budget_warning"]
        record_ai_call(db, scene="digest", model="m", success=True,
                       usage={"total_tokens": 20})
        s2 = usage_summary(db)
        assert s2["budget_status"] == "exceeded"
        assert s2["over_budget"] is True
    finally:
        db.close()


def test_ai_digest_scene_switch_and_degrade_reason():
    from app.services.ai import digest

    db = _session([SystemSetting, AICallLog])
    try:
        for k, v in (("ai_enabled", "true"), ("ai_digest_enabled", "false"),
                     ("ai_api_url", "https://ai"), ("ai_api_key", "k"), ("ai_model", "m")):
            db.add(SystemSetting(key=k, value=v))
        db.commit()
        out = asyncio.run(digest.generate_daily_digest_overview(db, {"totals": {}}))
        assert out is None
        assert db._ai_degrade_reason == "AI 报告分析开关未启用"
        assert db.query(AICallLog).filter(AICallLog.success.is_(False)).count() == 1
    finally:
        db.close()


def test_followup_scene_switch_blocks_config():
    from app.routers.reports import ai as report_ai

    db = _session([SystemSetting])
    try:
        for k, v in (("ai_enabled", "true"), ("ai_followup_enabled", "false"),
                     ("ai_api_url", "https://ai"), ("ai_api_key", "k"), ("ai_model", "m")):
            db.add(SystemSetting(key=k, value=v))
        db.commit()
        assert report_ai._load_ai_config(db) is not None
        assert report_ai._load_ai_config_for_scene(db, "followup") is None
        assert report_ai._load_ai_config_for_scene(db) is not None
    finally:
        db.close()


def test_availability_summary_combines_probes_and_tasks():
    db = _session([AvailabilityProbe, InspectionTask, CollectionRun, DigestReport])
    try:
        record_probe(db, "app", True, 12, "ok")
        record_probe(db, "app", False, 50, "db timeout")
        now = datetime.now()
        db.add(InspectionTask(template_name="t", status=TaskStatus.COMPLETED, started_at=now))
        db.add(InspectionTask(template_name="t", status=TaskStatus.FAILED, started_at=now))
        db.add(CollectionRun(trigger_type="scheduled", mode="incremental", status="success", started_at=now))
        db.add(CollectionRun(trigger_type="scheduled", mode="incremental", status="failed", started_at=now))
        db.add(DigestReport(period_type="daily", plan_id=1, date_start=now, date_end=now,
                            biz_date=date.today(), status="send_failed"))
        db.commit()
        out = summarize_availability(db, days=7)
        assert out["probes"]["app"]["availability"] == 0.5
        assert out["probes"]["app"]["last_error"] == "db timeout"
        assert out["tasks"]["success_rate"] == 0.5
        assert out["collections"]["success_rate"] == 0.5
        assert out["reports"]["failed"] == 1
        assert out["app_availability"] == 0.5
    finally:
        db.close()
