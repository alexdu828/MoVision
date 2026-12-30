"""Zabbix API 客户端封装（底层 JSON-RPC）"""

import asyncio
import json
import logging
from datetime import datetime
from typing import Any

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

# P1 只读方法白名单：巡检系统只允许读取类 JSON-RPC 方法与登录换 token。
# 写方法（host.create/item.update/trigger.delete/...）在客户端入口即拒绝，
# 配合 Zabbix 专用只读账号（API Token 或 role=Read-only）形成双保险。
READ_ONLY_METHODS = frozenset({
    "user.login",
    "hostgroup.get",
    "host.get",
    "item.get",
    "history.get",
    "trend.get",
    "problem.get",
    "trigger.get",
    "event.get",
    # Zabbix 8.0 原生趋势函数探测/计算
    "forecast.get",
    "timeleft.get",
    "baselinewma.get",
    "baselinedev.get",
    # 版本探测（只读）
    "apiinfo.version",
})


class ZabbixAPIError(Exception):
    """Zabbix API 调用异常"""
    def __init__(self, code: int, message: str, data: Any = None):
        self.code = code
        self.message = message
        self.data = data
        super().__init__(f"[{code}] {message}")


def exception_summary(exc: Exception) -> str:
    """异常摘要：部分 httpx 断连异常 str() 为空，回退异常类名避免错误只剩空串。"""
    msg = str(exc).strip()
    return f"{type(exc).__name__}: {msg}" if msg else type(exc).__name__


def normalize_api_url(url: str | None) -> str:
    """归一化 Zabbix API 端点：兼容裸 base 与全路径两种存储约定，幂等。

    DB 系统设置与 env 默认值存全路径（…/api_jsonrpc.php），历史上部分调用方
    再拼一次后缀导致双后缀 404。所有消费方统一经此函数取执行 URL。
    """
    base = (url or "").rstrip("/")
    if not base:
        return ""
    if base.endswith("/api_jsonrpc.php"):
        return base
    return base + "/api_jsonrpc.php"


class ZabbixClient:
    """Zabbix JSON-RPC 客户端

    用法:
        client = ZabbixClient()
        await client.login("patrol_ro", "<专用只读账号密码>")
        hosts = await client.host.get(...)
    """

    def __init__(self, url: str = None, timeout: int = None, verify: bool | None = None):
        self.url = normalize_api_url(url or settings.ZABBIX_API_URL)
        self.timeout = timeout or settings.ZABBIX_API_TIMEOUT
        # verify=None 回退 env；调用方（get_zabbix_client）传入 DB 系统设置值
        verify = settings.ZABBIX_VERIFY_SSL if verify is None else verify
        # M7：校验开启且配置 PATROL_ZABBIX_CA_BUNDLE（自签 CA）时以证书路径校验
        self.verify = settings.ZABBIX_CA_BUNDLE if (verify and settings.ZABBIX_CA_BUNDLE) else verify
        self._auth_token: str | None = None
        self._client: httpx.AsyncClient | None = None
        self._request_id = 0

    async def __aenter__(self):
        self._client = httpx.AsyncClient(timeout=self.timeout, verify=self.verify)
        return self

    async def __aexit__(self, *args):
        if self._client:
            await self._client.aclose()

    def _headers_for(self, method: str) -> dict:
        headers = {"Content-Type": "application/json-rpc"}
        # apiinfo.version 是公开方法；Zabbix 7.0 对带鉴权的该请求返回 -32602 Invalid params
        if self._auth_token and method != "apiinfo.version":
            headers["Authorization"] = f"Bearer {self._auth_token}"
        return headers

    async def call(self, method: str, params: dict = None) -> Any:
        """执行 JSON-RPC 调用；非白名单方法在发网前直接拒绝（只读契约）。

        对断连/超时/429/5xx 做有限次指数退避重试：Zabbix 只读方法幂等，
        且链路（SD-WAN/反代）在高并发巡检下会瞬时拒绝新连接。
        """
        if method not in READ_ONLY_METHODS:
            raise ZabbixAPIError(403, f"Zabbix API 只读白名单拒绝方法: {method}")
        if not self._client:
            self._client = httpx.AsyncClient(timeout=self.timeout, verify=self.verify)

        self._request_id += 1
        payload = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params or {},
            "id": self._request_id,
        }
        if params:
            payload["params"] = params
        # Zabbix 7.4 使用 HTTP Bearer Token 认证，不再使用 JSON body 中的 auth 字段

        attempts = max(1, int(settings.ZABBIX_RETRY_ATTEMPTS))
        backoff = max(0.0, float(settings.ZABBIX_RETRY_BACKOFF_SECONDS))
        resp = None
        for attempt in range(attempts):
            try:
                resp = await self._client.post(
                    self.url, json=payload, headers=self._headers_for(method),
                )
                status_code = getattr(resp, "status_code", 200)
                if status_code == 429 or 500 <= status_code < 600:
                    if attempt + 1 < attempts:
                        logger.warning(
                            "Zabbix API 返回 HTTP %s，重试（第 %d/%d 次）: %s",
                            status_code, attempt + 1, attempts, method,
                        )
                        await asyncio.sleep(backoff * (2 ** attempt))
                        continue
                resp.raise_for_status()
                data = resp.json()
                break
            except httpx.TimeoutException as e:
                if attempt + 1 >= attempts:
                    raise ZabbixAPIError(0, f"Zabbix API 请求超时: {method}") from e
                logger.warning(
                    "Zabbix API 请求超时，重试（第 %d/%d 次）: %s",
                    attempt + 1, attempts, method,
                )
            except httpx.HTTPStatusError as e:
                status_code = e.response.status_code
                if (status_code == 429 or 500 <= status_code < 600) and attempt + 1 < attempts:
                    logger.warning(
                        "Zabbix API 返回 HTTP %s，重试（第 %d/%d 次）: %s",
                        status_code, attempt + 1, attempts, method,
                    )
                else:
                    raise ZabbixAPIError(status_code, f"HTTP 错误: {e}") from e
            except httpx.TransportError as e:
                if attempt + 1 >= attempts:
                    raise ZabbixAPIError(
                        0, f"Zabbix API 连接失败: {method}（{exception_summary(e)}）"
                    ) from e
                logger.warning(
                    "Zabbix API 连接瞬时失败，重试（第 %d/%d 次）: %s: %s",
                    attempt + 1, attempts, method, exception_summary(e),
                )
            except json.JSONDecodeError:
                raise ZabbixAPIError(
                    0, f"响应 JSON 解析失败: {getattr(resp, 'text', '')[:200]}"
                )
            await asyncio.sleep(backoff * (2 ** attempt))
        else:
            raise ZabbixAPIError(0, f"Zabbix API 调用失败: {method}")

        if "error" in data:
            err = data["error"]
            raise ZabbixAPIError(
                code=err.get("code", -1),
                message=err.get("message", "未知错误"),
                data=err.get("data"),
            )

        return data.get("result")

    async def login(self, username: str, password: str) -> str:
        """登录并获取 auth token"""
        self._auth_token = await self.call("user.login", {
            "username": username,
            "password": password,
        })
        return self._auth_token


# ─── 服务层封装 ─────────────────────────────────────────

class HostService:
    """主机相关 API"""

    def __init__(self, client: ZabbixClient):
        self._client = client

    async def get_groups(self) -> list[dict]:
        """获取所有主机组"""
        return await self._client.call("hostgroup.get", {
            "output": ["groupid", "name"],
            "sortfield": "name",
        })

    async def get_hosts_by_group(self, group_ids: list[int], output: str = "extend") -> list[dict]:
        """获取指定主机组下的所有主机"""
        return await self._client.call("host.get", {
            "output": output,
            "groupids": group_ids,
            "selectGroups": ["groupid", "name"],
            "selectInterfaces": ["interfaceid", "ip", "dns", "port", "type"],
            "sortfield": "host",
        })

    async def get_hosts(self, host_ids: list[int] = None, group_ids: list[int] = None) -> list[dict]:
        """获取主机列表；hostids 与 groupids 同传时为 AND 语义（选中且在组内）。"""
        params = {
            "output": ["hostid", "host", "name", "status"],
            "selectGroups": ["groupid", "name"],
            "selectInterfaces": ["interfaceid", "ip", "dns", "port", "type"],
        }
        if host_ids:
            params["hostids"] = host_ids
        if group_ids:
            params["groupids"] = group_ids
        return await self._client.call("host.get", params)


class ItemService:
    """监控项相关 API"""

    def __init__(self, client: ZabbixClient):
        self._client = client

    async def get_by_host(self, host_id: int, search: str = None) -> list[dict]:
        """获取主机的监控项"""
        params = {
            # lastclock/state/delay/type：评审 C1——新鲜度判定（末次上报时间）、支持状态、采集间隔、项类型
            "output": ["itemid", "hostid", "name", "key_", "value_type", "units", "lastvalue", "prevvalue",
                       "lastclock", "state", "delay", "type"],
            "hostids": [host_id],
        }
        if search:
            params["search"] = {"key_": search}
            params["searchByAny"] = True
        return await self._client.call("item.get", params)

    async def get_by_keys(self, host_id: int, item_keys: list[str]) -> list[dict]:
        """批量获取监控项"""
        if not item_keys:
            return []
        items = await self._client.call("item.get", {
            # 字段同 get_by_host（评审 C1：lastclock/state/delay 供新鲜度判定）
            "output": ["itemid", "hostid", "name", "key_", "value_type", "units", "lastvalue", "prevvalue",
                       "lastclock", "state", "delay", "type"],
            "hostids": [host_id],
            "filter": {"key_": item_keys},
        })
        return items

    async def search_by_key(self, host_ids: list[int], pattern: str) -> list[dict]:
        """跨主机搜索监控项（用于 Key 自动推导）

        Args:
            host_ids: 主机 ID 列表
            pattern: 搜索关键词（在 key_ 中模糊匹配）

        Returns:
            匹配的监控项列表
        """
        if not host_ids or not pattern:
            return []
        return await self._client.call("item.get", {
            "output": ["itemid", "hostid", "name", "key_", "value_type", "units"],
            "hostids": host_ids,
            "search": {"key_": pattern, "name": pattern},
            "searchByAny": True,
            "sortfield": "key_",
            "limit": 500,
        })


class TriggerService:
    """触发器相关 API"""

    def __init__(self, client: ZabbixClient):
        self._client = client

    async def get_by_host(self, host_id: int) -> list[dict]:
        """获取主机触发器及其关联监控项（用于节点健康状态选择器）。"""
        return await self._client.call("trigger.get", {
            "output": ["triggerid", "description", "priority", "value"],
            "hostids": [host_id],
            "selectItems": ["itemid", "key_"],
            "sortfield": "priority",
            "sortorder": "DESC",
        })


class HistoryService:
    """历史数据 API"""

    def __init__(self, client: ZabbixClient):
        self._client = client

    async def get_history(
        self,
        item_ids: list[int],
        time_from: datetime = None,
        time_till: datetime = None,
        limit: int = 1000,
    ) -> list[dict]:
        """获取历史数据"""
        params = {
            "output": "extend",
            "itemids": item_ids,
            "sortfield": "clock",
            "sortorder": "ASC",
            "limit": limit,
        }
        if time_from:
            params["time_from"] = int(time_from.timestamp())
        if time_till:
            params["time_till"] = int(time_till.timestamp())
        return await self._client.call("history.get", params)


class TrendService:
    """趋势数据 API"""

    def __init__(self, client: ZabbixClient):
        self._client = client

    async def get(
        self,
        item_ids: list[int],
        time_from: datetime = None,
        time_till: datetime = None,
    ) -> list[dict]:
        """获取趋势数据（聚合后的每小时数据）"""
        params = {
            "output": ["itemid", "clock", "value_avg", "value_min", "value_max", "num"],
            "itemids": item_ids,
        }
        if time_from:
            params["time_from"] = int(time_from.timestamp())
        if time_till:
            params["time_till"] = int(time_till.timestamp())
        return await self._client.call("trend.get", params)


class EventService:
    """事件相关 API"""

    def __init__(self, client: ZabbixClient):
        self._client = client

    async def get_problems(
        self, host_ids: list[int] = None, limit: int = 100
    ) -> list[dict]:
        """获取当前问题"""
        params = {
            "output": ["eventid", "source", "object", "objectid", "clock", "name", "severity", "acknowledged"],
            "sortfield": "eventid",
            "sortorder": "DESC",
            "limit": limit,
        }
        if host_ids:
            params["hostids"] = host_ids
        return await self._client.call("problem.get", params)
