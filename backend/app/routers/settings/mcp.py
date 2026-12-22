"""系统设置 MCP 服务配置路由"""

import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import MCPServer
from app.routers.auth import TokenPayload, get_current_user, require_role
from app.schemas.mcp import MCPServerIn, MCPServerTestIn

logger = logging.getLogger(__name__)
router = APIRouter()


def _mcp_sync_best_effort(db) -> None:
    try:
        from app.services.ai.mcp_settings import sync_mcp_clients
        sync_mcp_clients(db)
    except Exception as e:
        logger.warning("刷新 MCP 运行时客户端失败（重启后仍按新配置加载）: %s", e)


def _sanitize_mcp_error(e: Exception) -> str:
    import re as _re
    text = str(e).strip() or type(e).__name__
    text = _re.sub(
        r"([?&](?:token|key|api_key|secret|password|access_token)=)[^&\s'\"]+",
        r"\1******", text, flags=_re.IGNORECASE)
    return text[:400]


async def _run_mcp_test(runtime_config: dict) -> dict:
    import asyncio
    import time
    from app.services.ai.mcp_settings import build_runtime_client

    started = time.perf_counter()
    timeout = float(runtime_config.get("timeout") or 30)
    try:
        client = build_runtime_client(runtime_config)
        tools = await asyncio.wait_for(client.list_tools(), timeout=timeout + 5.0)
        duration_ms = int((time.perf_counter() - started) * 1000)
        tool_list = [
            {
                "name": t.name,
                "description": t.description,
                "openai_name": t.openai_name,
            }
            for t in tools
        ]
        return {
            "success": True,
            "message": f"连接成功，发现 {len(tool_list)} 个工具",
            "tools": tool_list,
            "duration_ms": duration_ms,
        }
    except asyncio.TimeoutError:
        return {
            "success": False,
            "message": f"连接超时（{timeout:g}s）",
            "tools": [],
            "duration_ms": int((time.perf_counter() - started) * 1000),
        }
    except Exception as e:
        logger.warning("MCP 连接测试失败（%s）: %s", runtime_config.get("name"), _sanitize_mcp_error(e))
        return {
            "success": False,
            "message": _sanitize_mcp_error(e),
            "tools": [],
            "duration_ms": int((time.perf_counter() - started) * 1000),
        }


@router.get("/mcp-servers")
async def list_mcp_servers(
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """获取 MCP 服务配置列表（登录可读；敏感请求头/环境变量脱敏）。"""
    from app.services.ai.mcp_settings import serialize_mcp_server
    rows = db.query(MCPServer).order_by(MCPServer.id).all()
    return [serialize_mcp_server(r) for r in rows]


@router.post("/mcp-servers/test")
async def test_mcp_server_draft(
    payload: MCPServerTestIn,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """测试 MCP 服务连接并预览工具；可携带 id 使用已保存的掩码密钥。"""
    from app.services.ai.mcp_settings import payload_runtime_config
    existing = None
    if payload.id is not None:
        existing = db.get(MCPServer, payload.id)
        if not existing:
            raise HTTPException(status_code=404, detail="MCP 服务不存在")
    try:
        runtime = payload_runtime_config(payload, existing)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return await _run_mcp_test(runtime)


@router.post("/mcp-servers")
async def create_mcp_server(
    payload: MCPServerIn,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """新增 MCP 服务配置并即时刷新追问链路客户端。"""
    from sqlalchemy.exc import IntegrityError
    from app.services.ai.mcp_settings import apply_payload_to_row, payload_runtime_config, serialize_mcp_server
    from app.services.audit_service import audit

    if db.query(MCPServer).filter(MCPServer.name == payload.name).first():
        raise HTTPException(status_code=409, detail=f"MCP 服务标识「{payload.name}」已存在")
    try:
        runtime = payload_runtime_config(payload, None)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    row = MCPServer()
    apply_payload_to_row(row, payload, runtime)
    db.add(row)
    audit(db, "mcp_server_create", user.sub, payload.name,
          f"transport={payload.transport},enabled={payload.enabled}")
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"MCP 服务标识「{payload.name}」已存在")
    db.refresh(row)
    _mcp_sync_best_effort(db)
    return serialize_mcp_server(row)


@router.put("/mcp-servers/{server_id}")
async def update_mcp_server(
    server_id: int,
    payload: MCPServerIn,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """更新 MCP 服务配置（掩码密钥保留原值）并即时刷新客户端。"""
    from sqlalchemy.exc import IntegrityError
    from app.services.ai.mcp_settings import apply_payload_to_row, payload_runtime_config, serialize_mcp_server
    from app.services.audit_service import audit

    row = db.get(MCPServer, server_id)
    if not row:
        raise HTTPException(status_code=404, detail="MCP 服务不存在")
    dup = db.query(MCPServer).filter(
        MCPServer.name == payload.name, MCPServer.id != server_id).first()
    if dup:
        raise HTTPException(status_code=409, detail=f"MCP 服务标识「{payload.name}」已存在")
    try:
        runtime = payload_runtime_config(payload, row)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    apply_payload_to_row(row, payload, runtime)
    audit(db, "mcp_server_update", user.sub, payload.name,
          f"transport={payload.transport},enabled={payload.enabled}")
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"MCP 服务标识「{payload.name}」已存在")
    db.refresh(row)
    _mcp_sync_best_effort(db)
    return serialize_mcp_server(row)


@router.delete("/mcp-servers/{server_id}")
async def delete_mcp_server(
    server_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """删除 MCP 服务配置并即时从追问链路移除。"""
    from app.services.audit_service import audit

    row = db.get(MCPServer, server_id)
    if not row:
        raise HTTPException(status_code=404, detail="MCP 服务不存在")
    name = row.name
    db.delete(row)
    audit(db, "mcp_server_delete", user.sub, name, "")
    db.commit()
    _mcp_sync_best_effort(db)
    return {"ok": True}


@router.post("/mcp-servers/{server_id}/test")
async def test_saved_mcp_server(
    server_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """测试已保存 MCP 服务连接并预览工具（使用库中真实密钥）。"""
    from app.services.ai.mcp_settings import row_runtime_config
    row = db.get(MCPServer, server_id)
    if not row:
        raise HTTPException(status_code=404, detail="MCP 服务不存在")
    return await _run_mcp_test(row_runtime_config(row))


@router.post("/mcp-servers/preset/zabbix")
async def apply_zabbix_mcp_preset(
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """预置 Zabbix 8.0 MCP 服务（复用当前 Zabbix API 地址与只读 Token）。"""
    from app.services.ai.mcp_settings import (
        ZABBIX_MCP_PRESET_NAME, apply_payload_to_row, serialize_mcp_server, zabbix_mcp_preset,
    )
    from app.schemas.mcp import MCPServerIn
    from app.services.audit_service import audit

    preset = zabbix_mcp_preset(db)
    payload = MCPServerIn(**preset)
    row = db.query(MCPServer).filter(MCPServer.name == ZABBIX_MCP_PRESET_NAME).first()
    if row is None:
        row = MCPServer()
        db.add(row)
    apply_payload_to_row(row, payload, preset)
    audit(db, "mcp_server_preset_zabbix", user.sub, ZABBIX_MCP_PRESET_NAME,
          "Zabbix 8.0 MCP 预置（只读白名单）")
    db.commit()
    db.refresh(row)
    _mcp_sync_best_effort(db)
    return serialize_mcp_server(row)


@router.get("/mcp-servers/health")
async def mcp_servers_health(
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """逐服务探测 MCP 可用性（工具数/耗时/错误）。"""
    from app.services.ai.mcp_health import check_mcp_servers
    return {"servers": await check_mcp_servers(db)}


@router.get("/mcp-health")
async def mcp_dual_track_health(
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """Zabbix API / MCP / 本地回退三通道健康与当前生效通道。"""
    from app.services.ai.mcp_health import dual_track_health
    from app.routers.auth import get_zabbix_client
    client = None
    try:
        client = await get_zabbix_client(user)
    except Exception as exc:
        logger.debug("Zabbix API 健康检查不可用: %s", exc)
    return await dual_track_health(db, zabbix_client=client)


@router.get("/mcp-call-logs")
async def mcp_call_logs(
    days: int = 30,
    limit: int = 100,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """MCP 调用审计（参数/错误已脱敏）。"""
    from app.services.ai.mcp_audit import list_mcp_calls
    return {"items": list_mcp_calls(db, days=days, limit=limit)}
