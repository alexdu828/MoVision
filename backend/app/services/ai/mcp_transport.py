"""MCP 客户端传输实现（stdio / Streamable HTTP / 旧版 HTTP+SSE）。

不依赖官方 mcp SDK，基于标准库 asyncio 与已有 httpx 实现 MCP JSON-RPC 2.0
握手、tools/list（含分页）与 tools/call，满足设置页配置后动态接入追问链路。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections import deque
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator
from urllib.parse import urljoin

import httpx

from app.services.ai.mcp import MCPClient, MCPToolSpec

logger = logging.getLogger(__name__)

CLIENT_INFO = {"name": "sentinel-patrol", "version": "1.0"}
PROTOCOL_HTTP = "2025-03-26"
PROTOCOL_SSE = "2024-11-05"
MAX_TOOL_PAGES = 50
MAX_BODY_CHARS = 400


def _error_text(error: Any) -> str:
    if isinstance(error, dict):
        msg = str(error.get("message") or "未知错误")
        code = error.get("code")
        if code is not None:
            msg = f"{msg}（code {code}）"
        data = error.get("data")
        if data not in (None, ""):
            text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, default=str)
            msg += f": {text[:200]}"
        return msg[:400]
    return str(error)[:400]


def _unwrap_response(message: dict) -> Any:
    if "error" in message and message.get("error") is not None:
        raise RuntimeError(f"MCP 服务返回错误：{_error_text(message.get('error'))}")
    return message.get("result")


def _parse_json(text: str) -> Any:
    try:
        return json.loads(text)
    except Exception:
        return None


async def _iter_sse(response: httpx.Response) -> AsyncIterator[tuple[str, str]]:
    """解析 text/event-stream，产出 (event, data)。"""
    event = ""
    data_lines: list[str] = []
    async for line in response.aiter_lines():
        if line == "":
            if data_lines:
                yield event or "message", "\n".join(data_lines)
            event = ""
            data_lines = []
        elif line.startswith(":"):
            continue
        elif line.startswith("event:"):
            event = line[len("event:"):].strip()
        elif line.startswith("data:"):
            data_lines.append(line[len("data:"):].lstrip())
    if data_lines:
        yield event or "message", "\n".join(data_lines)


async def _read_body_limited(response: httpx.Response) -> str:
    try:
        raw = await response.aread()
    except Exception:
        return ""
    return raw.decode("utf-8", "replace").strip()[:MAX_BODY_CHARS]


def _find_response(message: Any, req_id: int) -> dict | None:
    items = message if isinstance(message, list) else [message]
    for item in items:
        if (isinstance(item, dict) and item.get("id") == req_id
                and ("result" in item or "error" in item)):
            return item
    return None


def _remaining(deadline: float) -> float:
    left = deadline - asyncio.get_running_loop().time()
    if left <= 0:
        raise asyncio.TimeoutError()
    return left


def _extract_text(content: Any) -> str | None:
    if not isinstance(content, list):
        return None
    parts: list[str] = []
    for item in content:
        if isinstance(item, dict) and item.get("type") == "text":
            parts.append(str(item.get("text", "")))
    return "\n".join(p for p in parts if p) if parts else None


def normalize_tool_result(result: Any) -> Any:
    """把 MCP tools/call 结果转换为便于模型消费的文本或结构化结果。"""
    if isinstance(result, dict):
        is_error = bool(result.get("isError") or result.get("is_error"))
        text = _extract_text(result.get("content"))
        if is_error:
            raise RuntimeError(text or "MCP 工具返回错误")
        if text is not None:
            return text
    return result


def _speclist(server_name: str, result: Any) -> tuple[list[MCPToolSpec], str | None]:
    if not isinstance(result, dict):
        raise RuntimeError("MCP tools/list 响应格式错误")
    specs: list[MCPToolSpec] = []
    for item in result.get("tools") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        schema = item.get("inputSchema")
        if not isinstance(schema, dict):
            schema = item.get("input_schema")
        specs.append(MCPToolSpec(
            server=server_name,
            name=name,
            description=str(item.get("description") or ""),
            input_schema=schema if isinstance(schema, dict) else {},
        ))
    cursor = result.get("nextCursor")
    return specs, str(cursor) if cursor else None


class _StdioSession:
    def __init__(self, proc: asyncio.subprocess.Process, timeout: float):
        self.proc = proc
        self.timeout = timeout
        self._id = 0
        self._stderr: deque[str] = deque(maxlen=40)
        self._drain_task = asyncio.create_task(self._drain_stderr())

    async def _drain_stderr(self) -> None:
        try:
            while True:
                chunk = await self.proc.stderr.read(4096)
                if not chunk:
                    break
                self._stderr.append(chunk.decode("utf-8", "replace"))
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    def stderr_text(self) -> str:
        return "".join(self._stderr).strip()[:400]

    async def _write(self, payload: dict) -> None:
        if not self.proc.stdin or self.proc.stdin.is_closing():
            raise RuntimeError("MCP 服务进程输入已关闭")
        self.proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        await self.proc.stdin.drain()

    async def request(self, method: str, params: dict | None = None, notification: bool = False) -> Any:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        req_id = None
        if not notification:
            self._id += 1
            req_id = self._id
            payload["id"] = req_id
        try:
            await self._write(payload)
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise RuntimeError(f"MCP 服务进程已退出：{self.stderr_text() or exc}") from exc
        if notification:
            return None

        deadline = asyncio.get_running_loop().time() + self.timeout
        while True:
            try:
                line = await asyncio.wait_for(self.proc.stdout.readline(), timeout=_remaining(deadline))
            except asyncio.TimeoutError:
                detail = self.stderr_text()
                raise RuntimeError(f"MCP stdio 响应超时（{self.timeout}s）" + (f"：{detail}" if detail else ""))
            except ValueError as exc:
                raise RuntimeError(f"MCP stdio 响应行过长：{exc}") from exc
            if not line:
                await asyncio.sleep(0)
                code = self.proc.returncode
                detail = self.stderr_text()
                msg = f"MCP 服务进程已退出" + (f"（code={code}）" if code is not None else "")
                raise RuntimeError(msg + (f"：{detail}" if detail else ""))
            text = line.decode("utf-8", "replace").strip()
            if not text:
                continue
            msg = _parse_json(text)
            if msg is None:
                continue
            found = _find_response(msg, req_id)
            if found is not None:
                return _unwrap_response(found)

    async def close(self) -> None:
        try:
            if self.proc.stdin and not self.proc.stdin.is_closing():
                self.proc.stdin.close()
        except Exception:
            pass
        if self.proc.returncode is None:
            try:
                await asyncio.wait_for(self.proc.wait(), timeout=1.0)
            except asyncio.TimeoutError:
                try:
                    self.proc.terminate()
                    await asyncio.wait_for(self.proc.wait(), timeout=1.0)
                except Exception:
                    try:
                        self.proc.kill()
                    except Exception:
                        pass
                    try:
                        await asyncio.wait_for(self.proc.wait(), timeout=1.0)
                    except Exception:
                        pass
        self._drain_task.cancel()
        try:
            await self._drain_task
        except Exception:
            pass


class StdioMCPClient:
    """stdio 传输：每次操作拉起配置命令，完成握手与调用后回收进程。"""

    def __init__(self, server_name: str, command: str, args: list[str] | None = None,
                 env: dict[str, str] | None = None, timeout: float = 30):
        self.server_name = server_name
        self.command = command
        self.args = list(args or [])
        self.env = {str(k): str(v) for k, v in (env or {}).items()}
        self.timeout = float(timeout or 30)

    @asynccontextmanager
    async def _session(self):
        if not self.command:
            raise RuntimeError("MCP stdio 启动命令为空")
        merged_env = os.environ.copy()
        merged_env.update(self.env)
        try:
            proc = await asyncio.create_subprocess_exec(
                self.command, *self.args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=merged_env,
                limit=4 * 1024 * 1024,
            )
        except FileNotFoundError as exc:
            raise RuntimeError(f"找不到 MCP 启动命令：{self.command}") from exc
        except Exception as exc:
            raise RuntimeError(f"启动 MCP 进程失败：{exc}") from exc
        session = _StdioSession(proc, self.timeout)
        try:
            result = await session.request("initialize", {
                "protocolVersion": PROTOCOL_HTTP,
                "capabilities": {},
                "clientInfo": CLIENT_INFO,
            })
            if isinstance(result, dict) and result.get("protocolVersion"):
                pass
            await session.request("notifications/initialized", None, notification=True)
            yield session
        finally:
            await session.close()

    async def list_tools(self) -> list[MCPToolSpec]:
        specs: list[MCPToolSpec] = []
        async with self._session() as session:
            cursor = None
            for _ in range(MAX_TOOL_PAGES):
                params = {"cursor": cursor} if cursor else {}
                result = await session.request("tools/list", params)
                page, cursor = _speclist(self.server_name, result)
                specs.extend(page)
                if not cursor:
                    break
        return specs

    async def call_tool(self, name: str, arguments: dict) -> Any:
        async with self._session() as session:
            result = await session.request("tools/call", {
                "name": name,
                "arguments": arguments if isinstance(arguments, dict) else {},
            })
            return normalize_tool_result(result)


class _HttpSession:
    def __init__(self, url: str, headers: dict[str, str], timeout: float):
        self.url = url
        self.base_headers = {str(k): str(v) for k, v in headers.items()}
        self.timeout = float(timeout or 30)
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout),
            headers=self.base_headers,
        )
        self._id = 0
        self._session_id = ""
        self._protocol_version = PROTOCOL_HTTP

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        if self._protocol_version:
            headers["MCP-Protocol-Version"] = self._protocol_version
        return headers

    async def request(self, method: str, params: dict | None = None, notification: bool = False) -> Any:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        req_id = None
        if not notification:
            self._id += 1
            req_id = self._id
            payload["id"] = req_id

        async with self._client.stream(
            "POST", self.url, json=payload, headers=self._headers(),
        ) as resp:
            sid = resp.headers.get("mcp-session-id")
            if sid:
                self._session_id = sid
            status = resp.status_code
            ctype = (resp.headers.get("content-type") or "").lower()
            if status >= 400:
                body = await _read_body_limited(resp)
                raise RuntimeError(f"MCP HTTP {status}" + (f"：{body}" if body else ""))
            if notification:
                return None
            if "text/event-stream" in ctype:
                async for event, data in _iter_sse(resp):
                    if event not in ("message", ""):
                        continue
                    parsed = _parse_json(data)
                    if parsed is None:
                        continue
                    found = _find_response(parsed, req_id)
                    if found is not None:
                        return _unwrap_response(found)
                raise RuntimeError("MCP 服务 SSE 响应流结束但未返回结果")
            if status in (202, 204):
                raise RuntimeError("MCP 服务返回空响应（HTTP 202/204）")
            raw = await resp.aread()
            if not raw.strip():
                raise RuntimeError("MCP 服务返回空响应")
            parsed = _parse_json(raw.decode("utf-8", "replace"))
            if parsed is None:
                raise RuntimeError(f"MCP 服务返回非 JSON 响应（HTTP {status}）")
            found = _find_response(parsed, req_id)
            if found is None:
                raise RuntimeError("MCP 响应缺少匹配的 JSON-RPC id")
            return _unwrap_response(found)

    async def initialize(self) -> None:
        async def _init(version: str) -> Any:
            self._protocol_version = version
            return await self.request("initialize", {
                "protocolVersion": version,
                "capabilities": {},
                "clientInfo": CLIENT_INFO,
            })

        try:
            result = await _init(PROTOCOL_HTTP)
        except RuntimeError as exc:
            text = str(exc).lower()
            if "protocol" in text or "version" in text:
                result = await _init(PROTOCOL_SSE)
            else:
                raise
        if isinstance(result, dict) and isinstance(result.get("protocolVersion"), str):
            self._protocol_version = result["protocolVersion"]
        await self.request("notifications/initialized", None, notification=True)

    async def close(self) -> None:
        if self._session_id:
            try:
                headers = {"Mcp-Session-Id": self._session_id}
                if self._protocol_version:
                    headers["MCP-Protocol-Version"] = self._protocol_version
                await self._client.delete(self.url, headers=headers, timeout=min(5.0, self.timeout))
            except Exception:
                pass
        try:
            await self._client.aclose()
        except Exception:
            pass


class StreamableHttpMCPClient:
    """Streamable HTTP 传输（MCP 2025-03-26；兼容 JSON 与 SSE 响应）。"""

    def __init__(self, server_name: str, url: str, headers: dict[str, str] | None = None,
                 timeout: float = 30):
        self.server_name = server_name
        self.url = url
        self.headers = {str(k): str(v) for k, v in (headers or {}).items()}
        self.timeout = float(timeout or 30)

    @asynccontextmanager
    async def _session(self):
        session = _HttpSession(self.url, self.headers, self.timeout)
        try:
            await asyncio.wait_for(session.initialize(), timeout=self.timeout + 2)
            yield session
        except asyncio.TimeoutError:
            raise RuntimeError(f"MCP HTTP 握手超时（{self.timeout}s）")
        finally:
            await session.close()

    async def list_tools(self) -> list[MCPToolSpec]:
        specs: list[MCPToolSpec] = []
        async with self._session() as session:
            cursor = None
            for _ in range(MAX_TOOL_PAGES):
                params = {"cursor": cursor} if cursor else {}
                result = await asyncio.wait_for(
                    session.request("tools/list", params), timeout=self.timeout + 2)
                page, cursor = _speclist(self.server_name, result)
                specs.extend(page)
                if not cursor:
                    break
        return specs

    async def call_tool(self, name: str, arguments: dict) -> Any:
        async with self._session() as session:
            try:
                result = await asyncio.wait_for(session.request("tools/call", {
                    "name": name,
                    "arguments": arguments if isinstance(arguments, dict) else {},
                }), timeout=self.timeout + 2)
            except asyncio.TimeoutError:
                raise RuntimeError(f"MCP 工具调用超时（{self.timeout}s）")
            return normalize_tool_result(result)


class _LegacySseSession:
    """旧版 HTTP+SSE 传输会话：GET 接收 endpoint/消息事件，POST 发送请求。"""

    def __init__(self, url: str, headers: dict[str, str], timeout: float):
        self.url = url
        self.base_headers = {str(k): str(v) for k, v in headers.items()}
        self.timeout = float(timeout or 30)
        self._client: httpx.AsyncClient | None = None
        self._stream_cm = None
        self._resp: httpx.Response | None = None
        self._reader: asyncio.Task | None = None
        self._queue: asyncio.Queue = asyncio.Queue()
        self._endpoint = ""
        self._id = 0

    async def open(self) -> None:
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=self.timeout, read=None, write=self.timeout, pool=self.timeout),
            headers=self.base_headers,
        )
        headers = {"Accept": "text/event-stream"}
        self._stream_cm = self._client.stream("GET", self.url, headers=headers)
        try:
            self._resp = await self._stream_cm.__aenter__()
        except Exception as exc:
            await self._client.aclose()
            raise RuntimeError(f"连接 MCP SSE 服务失败：{exc}") from exc
        if self._resp.status_code != 200:
            body = await _read_body_limited(self._resp)
            await self.close()
            raise RuntimeError(f"MCP SSE HTTP {self._resp.status_code}" + (f"：{body}" if body else ""))
        self._reader = asyncio.create_task(self._read_events())
        deadline = asyncio.get_running_loop().time() + self.timeout
        while not self._endpoint:
            try:
                kind, data = await asyncio.wait_for(self._queue.get(), timeout=_remaining(deadline))
            except asyncio.TimeoutError:
                await self.close()
                raise RuntimeError(f"MCP SSE 等待 endpoint 超时（{self.timeout}s）")
            if kind == "error":
                await self.close()
                raise RuntimeError(f"MCP SSE 连接错误：{data}")
            if kind == "eof":
                await self.close()
                raise RuntimeError("MCP SSE 连接在返回 endpoint 前已关闭")
            event, payload = data
            if event == "endpoint":
                raw = payload.strip()
                if raw.startswith('"'):
                    decoded = _parse_json(raw)
                    if isinstance(decoded, str):
                        raw = decoded
                self._endpoint = urljoin(str(self._resp.url), raw)

    async def _read_events(self) -> None:
        try:
            assert self._resp is not None
            async for event, data in _iter_sse(self._resp):
                await self._queue.put(("event", (event, data)))
            await self._queue.put(("eof", None))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self._queue.put(("error", exc))

    async def request(self, method: str, params: dict | None = None, notification: bool = False) -> Any:
        if not self._client or not self._endpoint:
            raise RuntimeError("MCP SSE 会话尚未建立")
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        req_id = None
        if not notification:
            self._id += 1
            req_id = self._id
            payload["id"] = req_id
        try:
            resp = await self._client.post(
                self._endpoint, json=payload,
                headers={"Content-Type": "application/json"},
                timeout=self.timeout,
            )
        except Exception as exc:
            raise RuntimeError(f"MCP SSE 发送请求失败：{exc}") from exc
        if resp.status_code >= 400:
            body = resp.text.strip()[:MAX_BODY_CHARS]
            raise RuntimeError(f"MCP SSE HTTP {resp.status_code}" + (f"：{body}" if body else ""))
        if notification:
            return None

        deadline = asyncio.get_running_loop().time() + self.timeout
        while True:
            try:
                kind, data = await asyncio.wait_for(self._queue.get(), timeout=_remaining(deadline))
            except asyncio.TimeoutError:
                raise RuntimeError(f"MCP SSE 响应超时（{self.timeout}s）")
            if kind == "error":
                raise RuntimeError(f"MCP SSE 连接错误：{data}")
            if kind == "eof":
                raise RuntimeError("MCP SSE 连接已关闭")
            event, raw = data
            if event == "endpoint":
                continue
            if event not in ("message", ""):
                continue
            parsed = _parse_json(raw)
            if parsed is None:
                continue
            found = _find_response(parsed, req_id)
            if found is not None:
                return _unwrap_response(found)

    async def initialize(self) -> None:
        result = await self.request("initialize", {
            "protocolVersion": PROTOCOL_SSE,
            "capabilities": {},
            "clientInfo": CLIENT_INFO,
        })
        # SSE 服务一般返回自己协商的协议版本；本地不强制修改后续请求
        _ = result
        await self.request("notifications/initialized", None, notification=True)

    async def close(self) -> None:
        if self._reader:
            self._reader.cancel()
            try:
                await self._reader
            except Exception:
                pass
            self._reader = None
        if self._stream_cm is not None:
            try:
                await self._stream_cm.__aexit__(None, None, None)
            except Exception:
                pass
            self._stream_cm = None
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                pass
            self._client = None


class LegacySseMCPClient:
    """旧版 HTTP+SSE 传输（MCP 2024-11-05）。"""

    def __init__(self, server_name: str, url: str, headers: dict[str, str] | None = None,
                 timeout: float = 30):
        self.server_name = server_name
        self.url = url
        self.headers = {str(k): str(v) for k, v in (headers or {}).items()}
        self.timeout = float(timeout or 30)

    @asynccontextmanager
    async def _session(self):
        session = _LegacySseSession(self.url, self.headers, self.timeout)
        await session.open()
        try:
            await asyncio.wait_for(session.initialize(), timeout=self.timeout + 2)
            yield session
        except asyncio.TimeoutError:
            raise RuntimeError(f"MCP SSE 握手超时（{self.timeout}s）")
        finally:
            await session.close()

    async def list_tools(self) -> list[MCPToolSpec]:
        specs: list[MCPToolSpec] = []
        async with self._session() as session:
            cursor = None
            for _ in range(MAX_TOOL_PAGES):
                params = {"cursor": cursor} if cursor else {}
                result = await session.request("tools/list", params)
                page, cursor = _speclist(self.server_name, result)
                specs.extend(page)
                if not cursor:
                    break
        return specs

    async def call_tool(self, name: str, arguments: dict) -> Any:
        async with self._session() as session:
            result = await session.request("tools/call", {
                "name": name,
                "arguments": arguments if isinstance(arguments, dict) else {},
            })
            return normalize_tool_result(result)


def build_mcp_client(config: dict) -> MCPClient:
    """根据数据库/表单配置构造对应传输的 MCP 客户端。"""
    name = str(config.get("name") or "").strip()
    transport = str(config.get("transport") or "stdio").strip().lower()
    timeout = float(config.get("timeout") or 30)
    if transport == "stdio":
        return StdioMCPClient(
            server_name=name,
            command=str(config.get("command") or "").strip(),
            args=[str(x) for x in (config.get("args") or [])],
            env=config.get("env") or {},
            timeout=timeout,
        )
    url = str(config.get("url") or "").strip()
    headers = config.get("headers") or {}
    if transport == "http":
        return StreamableHttpMCPClient(name, url, headers=headers, timeout=timeout)
    if transport == "sse":
        return LegacySseMCPClient(name, url, headers=headers, timeout=timeout)
    raise ValueError(f"不支持的 MCP 传输方式: {transport}")
