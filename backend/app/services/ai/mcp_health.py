"""MCP / Zabbix API 双轨健康检查（P2）。"""
from __future__ import annotations

import asyncio
import time
from typing import Any

from app.models.models import MCPServer
from app.services.ai.mcp import discover_mcp_tools
from app.services.ai.mcp_settings import build_runtime_client, row_runtime_config


async def check_mcp_servers(db, timeout: float = 8.0) -> list[dict[str, Any]]:
    rows = db.query(MCPServer).order_by(MCPServer.id).all()
    results: list[dict[str, Any]] = []
    for row in rows:
        started = time.perf_counter()
        item: dict[str, Any] = {
            "id": row.id, "name": row.name, "enabled": bool(row.enabled),
            "transport": row.transport, "healthy": False, "tool_count": 0,
            "error": "", "duration_ms": 0,
        }
        if not row.enabled:
            item["error"] = "服务未启用"
            results.append(item)
            continue
        try:
            client = build_runtime_client(row_runtime_config(row))
            tools = await asyncio.wait_for(client.list_tools(), timeout=timeout)
            item["healthy"] = True
            item["tool_count"] = len(tools or [])
        except asyncio.TimeoutError:
            item["error"] = f"连接超时（{timeout:g}s）"
        except Exception as exc:
            item["error"] = str(exc)[:300]
        item["duration_ms"] = int((time.perf_counter() - started) * 1000)
        results.append(item)
    return results


async def dual_track_health(db, zabbix_client=None, timeout: float = 8.0) -> dict[str, Any]:
    """返回 API 主通道与 MCP 第二通道健康状态及当前应使用的通道。"""
    api: dict[str, Any] = {"healthy": False, "error": "", "duration_ms": 0}
    started = time.perf_counter()
    if zabbix_client is None:
        api["error"] = "未配置 Zabbix 客户端"
    else:
        try:
            version = await asyncio.wait_for(zabbix_client.call("apiinfo.version", {}), timeout=timeout)
            api["healthy"] = True
            api["version"] = version
        except Exception as exc:
            api["error"] = str(exc)[:300]
    api["duration_ms"] = int((time.perf_counter() - started) * 1000)

    servers = await check_mcp_servers(db, timeout=timeout)
    enabled = [s for s in servers if s["enabled"]]
    mcp = {
        "healthy": any(s["healthy"] for s in enabled),
        "servers": servers,
    }
    if api["healthy"]:
        active = "api"
    elif mcp["healthy"]:
        active = "mcp"
    else:
        active = "local"
    return {
        "api": api,
        "mcp": mcp,
        "active_channel": active,
        "fallback_order": ["api", "mcp", "local"],
    }
