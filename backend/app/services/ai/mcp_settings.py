"""MCP 服务配置持久化、脱敏与运行时注册表同步。"""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
import json
import logging
import re
from typing import Any

from app.models.models import MCPServer
from app.services.ai.mcp import replace_mcp_clients
from app.services.ai.mcp_transport import build_mcp_client
from app.services.secret_box import decrypt_text, encrypt_text

logger = logging.getLogger(__name__)

MASK = "******"
ZABBIX_MCP_PRESET_NAME = "zabbix-mcp"
SENSITIVE_KEY_RE = re.compile(
    r"(token|secret|password|passwd|pwd|authorization|auth|cookie|credential|"
    r"api[-_]?key|access[-_]?key|private[-_]?key|session)",
    re.IGNORECASE,
)
URL_SECRET_VALUE_RE = re.compile(
    r"([?&][^=&#]*(?:token|secret|password|passwd|pwd|auth|cookie|credential|"
    r"api[-_]?key|access[-_]?key|private[-_]?key|session|signature)[^=&#]*=)([^&#]*)",
    re.IGNORECASE,
)


def is_mask_value(value: Any) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    if text in (MASK, "••••••"):
        return True
    return len(text) >= 3 and set(text) <= {"*", "•"}


def is_sensitive_key(key: str) -> bool:
    return bool(SENSITIVE_KEY_RE.search(str(key or "")))


def encode_secret_map(values: dict[str, str] | None) -> str:
    """headers/env 整体加密为单段密文，避免明文凭据落库。"""
    clean = {str(k): str(v) for k, v in (values or {}).items() if str(k).strip()}
    if not clean:
        return ""
    return encrypt_text(json.dumps(clean, ensure_ascii=False))


def decode_secret_map(raw: str | None) -> dict[str, str]:
    if not raw:
        return {}
    plain = decrypt_text(raw)
    if not plain:
        return {}
    try:
        data = json.loads(plain)
    except Exception:
        logger.warning("MCP 配置密文解密后非合法 JSON，已忽略")
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items()}


def mask_url(url: str) -> str:
    """脱敏 URL 中敏感查询参数值（如 ?token=xxx），避免回显给前端。"""
    text = str(url or "")
    if not text:
        return text
    return URL_SECRET_VALUE_RE.sub(lambda m: m.group(1) + MASK, text)


def merge_url(incoming_url: str, existing_url: str) -> str:
    """更新/测试时把 URL 中掩码或空串的敏感查询参数还原为库中真实值。"""
    incoming = str(incoming_url or "").strip()
    if not incoming:
        return incoming
    parsed = urlparse(incoming)
    if not parsed.query:
        return incoming
    existing_query = dict(parse_qsl(urlparse(str(existing_url or "")).query, keep_blank_values=True))
    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    changed = False
    out: list[tuple[str, str]] = []
    for key, val in pairs:
        if is_sensitive_key(key) and (is_mask_value(val) or (val == "" and key in existing_query)):
            if key not in existing_query:
                raise ValueError(f"地址参数「{key}」为掩码占位值，请填写实际值")
            out.append((key, existing_query[key]))
            changed = True
        else:
            out.append((key, val))
    if not changed:
        return incoming
    return urlunparse(parsed._replace(query=urlencode(out)))


def mask_headers(headers: dict[str, str]) -> dict[str, str]:
    # 自定义请求头通常承载鉴权信息，统一不回显明文
    return {str(k): (MASK if str(v) else "") for k, v in headers.items()}


def mask_env(env: dict[str, str]) -> dict[str, str]:
    return {
        str(k): (MASK if (is_sensitive_key(str(k)) and str(v)) else str(v))
        for k, v in env.items()
    }


def merge_secret_map(incoming: dict[str, str] | None, existing: dict[str, str],
                     label: str = "配置") -> dict[str, str]:
    """更新时把掩码占位值还原为库中真实值；新建时出现掩码直接拒绝。"""
    out: dict[str, str] = {}
    for key, val in (incoming or {}).items():
        k = str(key).strip()
        if not k:
            continue
        v = str(val)
        if is_mask_value(v):
            if k not in existing:
                raise ValueError(f"{label}「{k}」为掩码占位值，请填写实际值")
            out[k] = existing[k]
        elif v == "" and k in existing:
            # 前端未回填敏感值时会提交空串：保留已保存值，避免误清空；删除键即可移除
            out[k] = existing[k]
        else:
            out[k] = v
    return out


def row_runtime_config(row: MCPServer) -> dict[str, Any]:
    """解密并还原可供客户端构造的运行时配置（仅后端内部使用，不直接返回前端）。"""
    return {
        "name": row.name,
        "transport": row.transport,
        "command": row.command or "",
        "args": list(row.args or []),
        "url": row.url or "",
        "headers": decode_secret_map(row.headers_enc),
        "env": decode_secret_map(row.env_enc),
        "timeout": int(row.timeout or 30),
    }


def serialize_mcp_server(row: MCPServer) -> dict[str, Any]:
    """前端出参：headers 全量脱敏，env 仅敏感键脱敏。"""
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description or "",
        "enabled": bool(row.enabled),
        "transport": row.transport,
        "command": row.command or "",
        "args": list(row.args or []),
        "url": mask_url(row.url or ""),
        "headers": mask_headers(decode_secret_map(row.headers_enc)),
        "env": mask_env(decode_secret_map(row.env_enc)),
        "timeout": int(row.timeout or 30),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def payload_runtime_config(payload, row: MCPServer | None = None) -> dict[str, Any]:
    """表单/测试入参 → 运行时配置；携带已保存行时自动补齐掩码密钥。"""
    existing_headers = decode_secret_map(row.headers_enc) if row else {}
    existing_env = decode_secret_map(row.env_enc) if row else {}
    headers = merge_secret_map(payload.headers, existing_headers, "请求头")
    env = merge_secret_map(payload.env, existing_env, "环境变量")
    url = merge_url(payload.url, row.url if row else "")
    return {
        "name": payload.name,
        "transport": payload.transport,
        "command": payload.command,
        "args": list(payload.args or []),
        "url": url,
        "headers": headers,
        "env": env,
        "timeout": int(payload.timeout or 30),
    }


def apply_payload_to_row(row: MCPServer, payload, runtime_config: dict[str, Any]) -> None:
    row.name = payload.name
    row.description = payload.description or ""
    row.enabled = bool(payload.enabled)
    row.transport = payload.transport
    row.command = runtime_config.get("command") or ""
    row.args = list(runtime_config.get("args") or [])
    row.url = runtime_config.get("url") or ""
    row.headers_enc = encode_secret_map(runtime_config.get("headers") or {})
    row.env_enc = encode_secret_map(runtime_config.get("env") or {})
    row.timeout = int(runtime_config.get("timeout") or 30)


def build_runtime_client(runtime_config: dict[str, Any]):
    return build_mcp_client(runtime_config)


def load_enabled_mcp_clients(db) -> list:
    rows = db.query(MCPServer).filter(MCPServer.enabled.is_(True)).order_by(MCPServer.id).all()
    clients = []
    for row in rows:
        try:
            clients.append(build_mcp_client(row_runtime_config(row)))
        except Exception as exc:
            logger.error("加载 MCP 服务失败 id=%s name=%s: %s", row.id, row.name, exc)
    return clients


def sync_mcp_clients(db) -> list:
    """按数据库当前启用的配置整体刷新进程内 MCP 客户端注册表。"""
    clients = load_enabled_mcp_clients(db)
    replace_mcp_clients(clients)
    return clients


def derive_zabbix_mcp_url(api_url: str, override: str = "") -> str:
    """由 Zabbix API 地址推导同源 MCP 端点；显式配置优先。"""
    raw = str(override or "").strip()
    if raw:
        return raw
    api = str(api_url or "").strip()
    if not api:
        from app.config import settings
        api = settings.ZABBIX_API_URL
    parsed = urlparse(api)
    path = parsed.path or ""
    if path.endswith("/api_jsonrpc.php"):
        path = path[: -len("/api_jsonrpc.php")] + "/mcp"
    elif not path.endswith("/mcp"):
        path = path.rstrip("/") + "/mcp"
    return urlunparse(parsed._replace(path=path))


def zabbix_mcp_preset(db) -> dict[str, Any]:
    """生成 Zabbix 8.0 MCP 预置配置（使用当前 Zabbix API 地址与只读 Token）。"""
    from app.config import settings
    from app.services.secret_box import decrypt_setting
    from app.models.models import SystemSetting

    rows = {r.key: decrypt_setting(r.key, r.value) for r in db.query(SystemSetting).all()}
    api_url = (rows.get("zabbix_api_url") or "").strip() or settings.ZABBIX_API_URL
    token = (rows.get("zabbix_api_token") or "").strip()
    url = derive_zabbix_mcp_url(api_url, settings.ZABBIX_MCP_URL)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return {
        "name": ZABBIX_MCP_PRESET_NAME,
        "description": "Zabbix 8.0 原生 MCP（只读工具白名单；API 失败时作为第二通道）",
        "enabled": True,
        "transport": "http",
        "command": "",
        "args": [],
        "url": url,
        "headers": headers,
        "env": {},
        "timeout": 30,
    }
