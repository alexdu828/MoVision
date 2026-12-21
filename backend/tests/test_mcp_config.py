"""MCP 服务配置：校验、CRUD、脱敏、掩码保留、连接测试、注册表同步。"""

import asyncio
import json
import sys
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.models import AuditLog, MCPServer
from app.routers.settings import mcp as settings_router
from app.schemas.mcp import MCPServerIn, MCPServerTestIn
from app.services.ai import mcp as mcp_registry
from app.services.ai import mcp_settings
from app.services.ai import mcp_transport
from app.services.ai.mcp import MCPToolSpec


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine, tables=[MCPServer.__table__, AuditLog.__table__])
    s = sessionmaker(bind=engine)()
    mcp_registry.clear_mcp_clients()
    yield s
    s.close()
    mcp_registry.clear_mcp_clients()


ADMIN = type("TP", (), {"sub": "admin", "role": "admin", "pv": 0})()


def _call(fn, *a, **kw):
    return asyncio.run(fn(*a, **kw))


def _stdio_payload(name="ops-tools", **kw):
    data = {
        "name": name,
        "description": "运维工具箱",
        "enabled": True,
        "transport": "stdio",
        "command": "python",
        "args": ["-m", "demo"],
        "url": "",
        "headers": {},
        "env": {"API_TOKEN": "s3cr3t-token", "LOG_LEVEL": "info"},
        "timeout": 20,
    }
    data.update(kw)
    return data


def _http_payload(name="web-tools", **kw):
    data = {
        "name": name,
        "description": "HTTP 工具",
        "enabled": True,
        "transport": "http",
        "command": "",
        "args": [],
        "url": "https://mcp.example.com/mcp?token=url-secret",
        "headers": {"Authorization": "Bearer header-secret", "X-Trace": "trace-1"},
        "env": {},
        "timeout": 15,
    }
    data.update(kw)
    return data


def _create(db, payload):
    return _call(
        settings_router.create_mcp_server,
        MCPServerIn(**payload), db=db, user=ADMIN, _r=ADMIN)


# ─── 传输层 ──────────────────────────────────────────────

def test_normalize_tool_result():
    assert mcp_transport.normalize_tool_result({
        "content": [{"type": "text", "text": "line1"}, {"type": "text", "text": "line2"}],
    }) == "line1\nline2"
    assert mcp_transport.normalize_tool_result({"content": [{"type": "image", "data": "x"}]}) == {
        "content": [{"type": "image", "data": "x"}]}
    with pytest.raises(RuntimeError, match="工具失败"):
        mcp_transport.normalize_tool_result({
            "isError": True, "content": [{"type": "text", "text": "工具失败"}],
        })


def test_streamable_http_transport_handshake_pagination_call(monkeypatch):
    seen_requests = []
    original_client = httpx.AsyncClient

    async def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        if request.method == "DELETE":
            return httpx.Response(200)
        body = json.loads(request.content.decode())
        method = body.get("method")
        if method == "initialize":
            return httpx.Response(200, headers={"Mcp-Session-Id": "sess-1"}, json={
                "jsonrpc": "2.0", "id": body["id"],
                "result": {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}}},
            })
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/list":
            if "cursor" not in (body.get("params") or {}):
                result = {"tools": [{"name": "first", "description": "第一页", "inputSchema": {}}],
                          "nextCursor": "page-2"}
            else:
                result = {"tools": [{"name": "second", "description": "第二页", "inputSchema": {}}]}
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})
        if method == "tools/call":
            return httpx.Response(200, json={
                "jsonrpc": "2.0", "id": body["id"],
                "result": {"content": [{"type": "text", "text": "call-ok"}]},
            })
        return httpx.Response(400, text="bad method")

    def _client(*args, **kwargs):
        kwargs.pop("transport", None)
        return original_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(mcp_transport, "httpx", SimpleNamespace(
        AsyncClient=_client, Timeout=httpx.Timeout))
    client = mcp_transport.build_mcp_client({
        "name": "remote", "transport": "http", "url": "https://mcp.example.com/mcp",
        "headers": {"Authorization": "Bearer x"}, "timeout": 5,
    })
    tools = asyncio.run(client.list_tools())
    assert [t.name for t in tools] == ["first", "second"]
    assert [t.openai_name for t in tools] == ["mcp__remote__first", "mcp__remote__second"]
    result = asyncio.run(client.call_tool("first", {"q": 1}))
    assert result == "call-ok"
    assert any(r.method == "DELETE" for r in seen_requests)
    post_reqs = [r for r in seen_requests if r.method == "POST" and r.headers.get("mcp-session-id") == "sess-1"]
    assert post_reqs
    assert all(r.headers.get("authorization") == "Bearer x" for r in post_reqs)


def test_stdio_transport_roundtrip():
    script = r'''
import sys, json
for line in sys.stdin:
    msg = json.loads(line)
    method = msg.get("method")
    if method == "initialize":
        print(json.dumps({"jsonrpc":"2.0","id":msg["id"],"result":{"protocolVersion":"2025-03-26","capabilities":{"tools":{}}}}), flush=True)
    elif method == "tools/list":
        print(json.dumps({"jsonrpc":"2.0","id":msg["id"],"result":{"tools":[{"name":"ping","description":"ping tool","inputSchema":{"type":"object"}}]}}), flush=True)
    elif method == "tools/call":
        print(json.dumps({"jsonrpc":"2.0","id":msg["id"],"result":{"content":[{"type":"text","text":"ping:" + str(msg["params"].get("arguments",{}).get("x",""))}]}}), flush=True)
'''
    client = mcp_transport.build_mcp_client({
        "name": "local", "transport": "stdio", "command": sys.executable,
        "args": ["-c", script], "env": {}, "timeout": 5,
    })
    tools = asyncio.run(client.list_tools())
    assert [t.name for t in tools] == ["ping"]
    assert asyncio.run(client.call_tool("ping", {"x": 42})) == "ping:42"


# ─── 入参校验 ────────────────────────────────────────────

def test_schema_validation():
    with pytest.raises(ValidationError):
        MCPServerIn(**_stdio_payload(name="bad name"))
    with pytest.raises(ValidationError):
        MCPServerIn(**_stdio_payload(command=""))
    with pytest.raises(ValidationError):
        MCPServerIn(**_http_payload(url="ftp://example.com/mcp"))
    with pytest.raises(ValidationError):
        MCPServerIn(**_http_payload(transport="grpc"))
    with pytest.raises(ValidationError):
        MCPServerIn(**_stdio_payload(timeout=0))
    with pytest.raises(ValidationError):
        MCPServerIn(**_stdio_payload(env={"": "x"}))
    ok = MCPServerTestIn(**_http_payload(), id=3)
    assert ok.transport == "http" and ok.id == 3 and ok.timeout == 15


# ─── CRUD / 脱敏 / 注册表 ────────────────────────────────

def test_create_masks_secrets_and_encrypts_storage(db):
    res = _create(db, _http_payload())
    assert res["id"] > 0
    assert res["headers"] == {"Authorization": "******", "X-Trace": "******"}
    assert "header-secret" not in str(res)
    assert "url-secret" not in res["url"]
    assert res["url"] == "https://mcp.example.com/mcp?token=******"

    row = db.get(MCPServer, res["id"])
    assert row.headers_enc and "header-secret" not in row.headers_enc
    assert mcp_settings.decode_secret_map(row.headers_enc) == {
        "Authorization": "Bearer header-secret", "X-Trace": "trace-1"}

    # env 仅敏感键脱敏
    env_res = _create(db, _stdio_payload())
    assert env_res["env"] == {"API_TOKEN": "******", "LOG_LEVEL": "info"}
    assert "s3cr3t-token" not in str(env_res)
    row2 = db.get(MCPServer, env_res["id"])
    assert "s3cr3t-token" not in (row2.env_enc or "")

    # 查询接口返回同样脱敏
    listed = _call(settings_router.list_mcp_servers, db=db, user=ADMIN)
    assert len(listed) == 2
    dumped = str(listed)
    assert "header-secret" not in dumped
    assert "s3cr3t-token" not in dumped
    assert "url-secret" not in dumped


def test_create_duplicate_name_rejected(db):
    _create(db, _stdio_payload())
    with pytest.raises(Exception) as exc:
        _create(db, _stdio_payload())
    assert getattr(exc.value, "status_code", None) == 409


def test_create_mask_placeholder_without_existing_rejected(db):
    with pytest.raises(Exception) as exc:
        _create(db, _stdio_payload(env={"API_TOKEN": "******"}))
    assert getattr(exc.value, "status_code", None) == 400


def test_update_preserves_masked_and_empty_secret_and_replaces_other(db):
    created = _create(db, _http_payload())
    sid = created["id"]
    old_row = db.get(MCPServer, sid)
    assert "header-secret" not in old_row.headers_enc

    # 掩码与空串都保留旧值；显式新值覆盖；不存在的头键被删除
    upd = _http_payload(
        name="web-tools",
        url="https://mcp.example.com/mcp?token=******",
        headers={"Authorization": "******", "X-Trace": ""},
        timeout=25,
    )
    res = _call(
        settings_router.update_mcp_server, sid, MCPServerIn(**upd),
        db=db, user=ADMIN, _r=ADMIN)
    assert res["timeout"] == 25
    assert res["headers"]["Authorization"] == "******"
    row_after = db.get(MCPServer, sid)
    assert mcp_settings.decode_secret_map(row_after.headers_enc) == {
        "Authorization": "Bearer header-secret", "X-Trace": "trace-1"}
    assert "header-secret" not in row_after.headers_enc

    # 删除 X-Trace（键不再提交），更新 Authorization 真实值
    upd2 = _http_payload(headers={"Authorization": "Bearer new-secret"})
    res2 = _call(
        settings_router.update_mcp_server, sid, MCPServerIn(**upd2),
        db=db, user=ADMIN, _r=ADMIN)
    assert res2["headers"] == {"Authorization": "******"}
    assert mcp_settings.decode_secret_map(db.get(MCPServer, sid).headers_enc) == {
        "Authorization": "Bearer new-secret"}
    assert db.get(MCPServer, sid).url == "https://mcp.example.com/mcp?token=url-secret"
    assert "url-secret" not in res2["url"]


def test_registry_follows_enabled_updates_and_delete(db):
    created = _create(db, _stdio_payload())
    assert [c.server_name for c in mcp_registry.get_mcp_clients()] == ["ops-tools"]

    # 停用后从注册表移除
    disabled = _stdio_payload(enabled=False)
    _call(settings_router.update_mcp_server, created["id"], MCPServerIn(**disabled),
          db=db, user=ADMIN, _r=ADMIN)
    assert mcp_registry.get_mcp_clients() == []

    # 启用后重新注册
    _call(settings_router.update_mcp_server, created["id"], MCPServerIn(**_stdio_payload()),
          db=db, user=ADMIN, _r=ADMIN)
    assert [c.server_name for c in mcp_registry.get_mcp_clients()] == ["ops-tools"]

    # 再建一个启用服务，删除首个后仅剩新服务
    second = _create(db, _http_payload())
    _call(settings_router.delete_mcp_server, created["id"], db=db, user=ADMIN, _r=ADMIN)
    assert db.get(MCPServer, created["id"]) is None
    assert [c.server_name for c in mcp_registry.get_mcp_clients()] == ["web-tools"]
    assert second["id"] > 0


def test_load_enabled_clients_only_enabled(db):
    _create(db, _stdio_payload(name="on", enabled=True))
    _create(db, _stdio_payload(name="off", enabled=False))
    clients = mcp_settings.load_enabled_mcp_clients(db)
    assert [c.server_name for c in clients] == ["on"]


# ─── 测试连接（mock 客户端）─────────────────────────────

class FakeClient:
    def __init__(self, tools=None, error=None):
        self.tools = tools or []
        self.error = error

    async def list_tools(self):
        if self.error:
            raise self.error
        return list(self.tools)


def test_test_draft_uses_saved_secrets_for_masks(db, monkeypatch):
    created = _create(db, _http_payload())
    captured = {}

    def _factory(cfg):
        captured.update(cfg)
        return FakeClient(tools=[
            MCPToolSpec(server=cfg["name"], name="query_alerts", description="查询告警")
        ])

    monkeypatch.setattr(mcp_settings, "build_runtime_client", _factory)
    payload = MCPServerTestIn(**_http_payload(
        id=created["id"], headers={"Authorization": "******", "X-Trace": ""}))
    res = _call(
        settings_router.test_mcp_server_draft, payload,
        db=db, user=ADMIN, _r=ADMIN)
    assert res["success"] is True
    assert res["tools"] == [{
        "name": "query_alerts",
        "description": "查询告警",
        "openai_name": "mcp__web-tools__query_alerts",
    }]
    assert captured["headers"] == {
        "Authorization": "Bearer header-secret", "X-Trace": "trace-1"}


def test_test_draft_failure_sanitizes_url_token(db, monkeypatch):
    def _factory(cfg):
        return FakeClient(error=RuntimeError(
            "连接 https://mcp.example.com/mcp?token=url-secret 失败"))

    monkeypatch.setattr(mcp_settings, "build_runtime_client", _factory)
    res = _call(
        settings_router.test_mcp_server_draft,
        MCPServerTestIn(**_http_payload()),
        db=db, user=ADMIN, _r=ADMIN)
    assert res["success"] is False
    assert "url-secret" not in res["message"]
    assert "******" in res["message"]
    assert res["tools"] == []


def test_test_saved_and_not_found(db, monkeypatch):
    created = _create(db, _stdio_payload())
    seen = {}

    def _factory(cfg):
        seen.update(cfg)
        return FakeClient(tools=[])

    monkeypatch.setattr(mcp_settings, "build_runtime_client", _factory)
    res = _call(
        settings_router.test_saved_mcp_server, created["id"],
        db=db, user=ADMIN, _r=ADMIN)
    assert res["success"] is True and res["tools"] == []
    assert seen["env"]["API_TOKEN"] == "s3cr3t-token"
    assert "s3cr3t-token" not in str(res)
    with pytest.raises(Exception) as exc:
        _call(settings_router.test_saved_mcp_server, 999, db=db, user=ADMIN, _r=ADMIN)
    assert getattr(exc.value, "status_code", None) == 404
