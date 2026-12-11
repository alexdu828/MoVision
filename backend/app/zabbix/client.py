"""Zabbix API 客户端封装（底层 JSON-RPC）"""

import json
import logging
from datetime import datetime, timedelta
from typing import Any

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


class ZabbixAPIError(Exception):
    """Zabbix API 调用异常"""
    def __init__(self, code: int, message: str, data: Any = None):
        self.code = code
        self.message = message
        self.data = data
        super().__init__(f"[{code}] {message}")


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
        await client.login("Admin", "zabbix")
        hosts = await client.host.get(...)
    """

    def __init__(self, url: str = None, timeout: int = None, verify: bool | None = None):
        self.url = normalize_api_url(url or settings.ZABBIX_API_URL)
        self.timeout = timeout or settings.ZABBIX_API_TIMEOUT
        # verify=None 回退 env；调用方（get_zabbix_client）传入 DB 系统设置值
        self.verify = settings.ZABBIX_VERIFY_SSL if verify is None else verify
        self._auth_token: str | None = None
        self._client: httpx.AsyncClient | None = None
        self._request_id = 0

    async def __aenter__(self):
        self._client = httpx.AsyncClient(timeout=self.timeout, verify=self.verify)
        return self

    async def __aexit__(self, *args):
        if self._client:
            await self._client.aclose()

    @property
    def _headers(self) -> dict:
        headers = {"Content-Type": "application/json-rpc"}
        if self._auth_token:
            headers["Authorization"] = f"Bearer {self._auth_token}"
        return headers

    async def call(self, method: str, params: dict = None) -> Any:
        """执行 JSON-RPC 调用"""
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

        try:
            resp = await self._client.post(self.url, json=payload, headers=self._headers)
            resp.raise_for_status()
            data = resp.json()
        except httpx.TimeoutException:
            raise ZabbixAPIError(0, f"Zabbix API 请求超时: {method}")
        except httpx.HTTPStatusError as e:
            raise ZabbixAPIError(e.response.status_code, f"HTTP 错误: {e}")
        except json.JSONDecodeError:
            raise ZabbixAPIError(0, f"响应 JSON 解析失败: {resp.text[:200]}")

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

    async def logout(self):
        """登出"""
        if self._auth_token:
            try:
                await self.call("user.logout")
            except Exception:
                pass
            self._auth_token = None

    async def check_connection(self) -> bool:
        """测试连接是否正常"""
        try:
            await self.call("apiinfo.version")
            return True
        except Exception:
            return False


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
            "output": ["itemid", "hostid", "name", "key_", "value_type", "units", "lastvalue", "prevvalue"],
            "hostids": [host_id],
        }
        if search:
            params["search"] = {"key_": search}
            params["searchByAny"] = True
        return await self._client.call("item.get", params)

    async def get_by_key(self, host_id: int, item_key: str) -> dict | None:
        """通过 key 获取监控项"""
        items = await self._client.call("item.get", {
            "output": ["itemid", "hostid", "name", "key_", "value_type", "units", "lastvalue", "prevvalue"],
            "hostids": [host_id],
            "filter": {"key_": item_key},
        })
        return items[0] if items else None

    async def get_by_keys(self, host_id: int, item_keys: list[str]) -> list[dict]:
        """批量获取监控项"""
        if not item_keys:
            return []
        items = await self._client.call("item.get", {
            "output": ["itemid", "hostid", "name", "key_", "value_type", "units", "lastvalue", "prevvalue"],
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


class HistoryService:
    """历史数据 API"""

    def __init__(self, client: ZabbixClient):
        self._client = client

    async def get_last(self, item_ids: list[int]) -> list[dict]:
        """获取最新值"""
        if not item_ids:
            return []
        return await self._client.call("history.get", {
            "output": "extend",
            "itemids": item_ids,
            "sortfield": "clock",
            "sortorder": "DESC",
            "limit": len(item_ids),
        })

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

    async def get_weekly_trend(
        self, item_ids: list[int], weeks: int = 4
    ) -> list[dict]:
        """获取周趋势数据"""
        time_from = datetime.now() - timedelta(weeks=weeks)
        return await self.get(item_ids, time_from=time_from)


class EventService:
    """事件相关 API"""

    def __init__(self, client: ZabbixClient):
        self._client = client

    async def get_recent(
        self,
        host_ids: list[int] = None,
        severity: int = None,
        limit: int = 50,
    ) -> list[dict]:
        """获取最近事件"""
        params = {
            "output": ["eventid", "source", "object", "objectid", "clock", "value", "severity", "name"],
            "sortfield": "clock",
            "sortorder": "DESC",
            "limit": limit,
        }
        if host_ids:
            params["hostids"] = host_ids
        if severity is not None:
            params["severities"] = [severity]
        return await self._client.call("event.get", params)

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
