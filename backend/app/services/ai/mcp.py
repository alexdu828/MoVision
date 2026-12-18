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
from dataclasses import dataclass, field
from typing import Any, Protocol

logger = logging.getLogger(__name__)

MCP_MAX_ROUNDS = 4
MCP_MAX_RESULT_CHARS = 6000
MCP_MAX_CALL_RECORDS = 12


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
        for spec in specs or []:
            if not isinstance(spec, MCPToolSpec) or not spec.name:
                continue
            if not spec.server:
                spec.server = getattr(client, "server_name", "") or "mcp"
            key = spec.openai_name
            if key in index:
                logger.warning("MCP 工具名冲突，已忽略重复项: %s", key)
                continue
            index[key] = (client, spec)
    return index
