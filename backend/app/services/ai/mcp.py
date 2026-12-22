"""MCP（Model Context Protocol）工具调用扩展层。

当前未内置具体 MCP 服务端配置；模块提供：
- ``MCPClient`` 协议与 ``MCPToolSpec`` / 调用记录结构；
- 进程内注册表（``register_mcp_client`` / ``get_mcp_clients``），后续接入 MCP 服务时注册即可；
- 工具名到 OpenAI function tool 的映射与 MCP 调用记录归一。

追问链路默认读取 ``get_mcp_clients()``；无注册客户端时完全走原有纯文本/多模态对话。
"""

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

logger = logging.getLogger(__name__)

MCP_MAX_ROUNDS = 4
MCP_MAX_RESULT_CHARS = 6000
MCP_MAX_CALL_RECORDS = 12

# Zabbix 8.0 MCP 只读工具白名单（按服务名识别 zabbix 服务端）：
# 允许只读查询，拒绝 create/update/delete/execute/acknowledge 等写操作。
ZABBIX_MCP_READ_ONLY_RE = re.compile(
    r"(^|[._-])(get|list|query|read|search|forecast|timeleft|baselinewma|baselinedev|version|status)([._-]|$)"
    r"|^(get|list|query|read)_",
    re.IGNORECASE,
)
MCP_WRITE_VERB_RE = re.compile(
    r"(^|[._-])(create|update|delete|remove|add|set|execute|ack|acknowledge|close|disable|enable|"
    r"import|export|write|modify|apply|put|post|patch)([._-]|$)",
    re.IGNORECASE,
)


def is_zabbix_mcp_server(server_name: str | None) -> bool:
    return "zabbix" in str(server_name or "").lower()


def is_read_only_mcp_tool(tool_name: str | None) -> bool:
    """Zabbix MCP 工具只读判定：白名单命中且不含写动词。"""
    name = str(tool_name or "").strip()
    if not name:
        return False
    if MCP_WRITE_VERB_RE.search(name):
        return False
    if name.lower() == "apiinfo.version":
        return True
    return bool(ZABBIX_MCP_READ_ONLY_RE.search(name))


def is_mcp_tool_allowed(server_name: str | None, tool_name: str | None) -> bool:
    """非 Zabbix 服务保持原有全部工具可用；Zabbix 服务强制只读白名单。"""
    if not is_zabbix_mcp_server(server_name):
        return True
    return is_read_only_mcp_tool(tool_name)


@dataclass
class MCPToolSpec:
    """单个 MCP 工具的声明（来自 MCP server tools/list）。"""

    server: str
    name: str
    description: str = ""
    input_schema: dict = field(default_factory=dict)

    @property
    def openai_name(self) -> str:
        """映射为 OpenAI function 名：``mcp__{server}__{tool}``，仅含 [a-zA-Z0-9_-] 且 ≤64 字符。"""
        raw = f"mcp__{self.server}__{self.name}"
        safe = re.sub(r"[^a-zA-Z0-9_-]", "_", raw)
        if len(safe) <= 64:
            return safe
        # 超长时保留可识别前缀并追加短哈希，避免同名截断冲突
        import hashlib
        digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
        return f"{safe[:55]}_{digest}"

    def to_openai_tool(self) -> dict:
        schema = self.input_schema if isinstance(self.input_schema, dict) else {}
        return {
            "type": "function",
            "function": {
                "name": self.openai_name,
                "description": self.description or self.name,
                "parameters": schema or {"type": "object", "properties": {}},
            },
        }


class MCPClient(Protocol):
    """MCP 客户端协议；后续真实 MCP 传输（stdio / SSE / streamable HTTP）实现该协议即可。"""

    server_name: str

    async def list_tools(self) -> list[MCPToolSpec]:
        ...

    async def call_tool(self, name: str, arguments: dict) -> Any:
        ...


@dataclass
class MCPToolCallRecord:
    """单次工具调用记录，随追问响应返回并用于前端折叠展示。"""

    id: str
    server: str
    tool: str
    arguments: Any
    result: str = ""
    error: str = ""
    duration_ms: int = 0

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "server": self.server,
            "tool": self.tool,
            "arguments": self.arguments,
            "result": self.result,
            "error": self.error,
            "duration_ms": self.duration_ms,
        }


_CLIENTS: list[MCPClient] = []


def register_mcp_client(client: MCPClient) -> None:
    """注册 MCP 客户端（幂等；按对象身份去重）。"""
    if client not in _CLIENTS:
        _CLIENTS.append(client)


def unregister_mcp_client(client: MCPClient) -> None:
    if client in _CLIENTS:
        _CLIENTS.remove(client)


def clear_mcp_clients() -> None:
    _CLIENTS.clear()


def replace_mcp_clients(clients: list[MCPClient]) -> None:
    """整体替换注册表（设置页保存/启停/启动加载时使用，确保配置即时生效）。"""
    _CLIENTS.clear()
    for client in clients:
        register_mcp_client(client)


def get_mcp_clients() -> list[MCPClient]:
    """返回当前已注册的 MCP 客户端副本；默认空列表。"""
    return list(_CLIENTS)


def stringify_mcp_result(result: Any, limit: int = MCP_MAX_RESULT_CHARS) -> str:
    if isinstance(result, str):
        text = result
    else:
        try:
            text = json.dumps(result, ensure_ascii=False, default=str)
        except Exception:
            text = str(result)
    return text[:limit]


async def discover_mcp_tools(
    clients: list[MCPClient],
) -> dict[str, tuple[MCPClient, MCPToolSpec]]:
    """汇总各 MCP 客户端工具，以 OpenAI function 名为键；单个服务失败不影响其余工具。"""
    index: dict[str, tuple[MCPClient, MCPToolSpec]] = {}
    for client in clients:
        try:
            specs = await client.list_tools()
        except Exception as exc:
            logger.warning("MCP 列出工具失败（%s）: %s", getattr(client, "server_name", "mcp"), exc)
            continue
        server_name = getattr(client, "server_name", "") or "mcp"
        for spec in specs or []:
            if not isinstance(spec, MCPToolSpec) or not spec.name:
                continue
            if not spec.server:
                spec.server = server_name
            if not is_mcp_tool_allowed(server_name, spec.name):
                logger.info("MCP 只读白名单拒绝工具（%s/%s）", server_name, spec.name)
                continue
            key = spec.openai_name
            if key in index:
                logger.warning("MCP 工具名冲突，已忽略重复项: %s", key)
                continue
            index[key] = (client, spec)
    return index


async def call_registered_mcp_tool(
    tool_name: str,
    arguments: dict | None = None,
    *,
    audit: Any = None,
    scene: str = "forecast",
    operator: str = "",
) -> Any:
    """在已注册的启用 MCP 客户端中查找并调用只读工具（趋势预测第二通道）。

    工具名匹配：精确名、openai 名或归一化后等价（如 ``forecast.get`` /
    ``forecast_get`` / ``zabbix_forecast_get``）；Zabbix 服务端仍强制只读白名单。
    """
    requested = str(tool_name or "").strip()
    if not requested:
        raise RuntimeError("MCP 工具名为空")
    clients = get_mcp_clients()
    if not clients:
        raise RuntimeError("未配置已启用的 MCP 服务")
    norm_req = re.sub(r"[^a-z0-9]", "", requested.lower())
    errors: list[str] = []
    for client in clients:
        server_name = getattr(client, "server_name", "") or "mcp"
        try:
            specs = await client.list_tools()
        except Exception as exc:
            errors.append(f"{server_name}: {exc}")
            continue
        for spec in specs or []:
            if not isinstance(spec, MCPToolSpec) or not spec.name:
                continue
            candidates = {
                spec.name.lower(),
                spec.openai_name.lower(),
                re.sub(r"[^a-z0-9]", "", spec.name.lower()),
                re.sub(r"[^a-z0-9]", "", spec.openai_name.lower()),
            }
            if requested.lower() not in candidates and norm_req not in candidates:
                # 兼容 zabbix 前缀工具名，如 zabbix_forecast_get / zabbix_forecast_get
                if not any(c.endswith(norm_req) for c in candidates if c):
                    continue
            if not is_mcp_tool_allowed(server_name, spec.name):
                errors.append(f"{server_name}/{spec.name}: 非只读白名单工具")
                continue
            started = time.perf_counter()
            try:
                result = await client.call_tool(spec.name, arguments or {})
            except Exception as exc:
                if callable(audit):
                    try:
                        audit(server=server_name, tool=spec.name, scene=scene,
                              arguments=arguments or {}, success=False, error=str(exc),
                              duration_ms=int((time.perf_counter() - started) * 1000),
                              operator=operator)
                    except Exception:
                        logger.debug("MCP 审计回调失败", exc_info=True)
                raise
            if callable(audit):
                try:
                    audit(server=server_name, tool=spec.name, scene=scene,
                          arguments=arguments or {}, success=True, result=result,
                          duration_ms=int((time.perf_counter() - started) * 1000),
                          operator=operator)
                except Exception:
                    logger.debug("MCP 审计回调失败", exc_info=True)
            return result
    detail = "; ".join(errors)[:300]
    raise RuntimeError(f"未找到可用 MCP 工具 {requested}" + (f"（{detail}）" if detail else ""))
