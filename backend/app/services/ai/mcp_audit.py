"""MCP 调用审计与敏感信息脱敏（P2）。"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from typing import Any

from app.models.models import MCPCallLog

logger = logging.getLogger(__name__)

SENSITIVE_KEY_RE = re.compile(
    r"(token|secret|password|passwd|pwd|authorization|auth|cookie|credential|"
    r"api[-_]?key|access[-_]?key|private[-_]?key|session)",
    re.IGNORECASE,
)
URL_SECRET_RE = re.compile(
    r"([?&][^=&#]*(?:token|secret|password|passwd|pwd|auth|cookie|credential|"
    r"api[-_]?key|access[-_]?key|private[-_]?key|session|signature)[^=&#]*=)([^&#\s'\"]*)",
    re.IGNORECASE,
)
BEARER_RE = re.compile(r"(Bearer\s+)([A-Za-z0-9._\-]+)", re.IGNORECASE)
SECRET_ASSIGN_RE = re.compile(
    r"((?:token|secret|password|passwd|pwd|api[_-]?key|access[_-]?key)\s*[=:]\s*)([^\s,;'\"}]+)",
    re.IGNORECASE,
)
MASK = "******"


def redact_text(text: str | None, limit: int | None = None) -> str:
    value = str(text or "")
    if not value:
        return ""
    value = URL_SECRET_RE.sub(lambda m: m.group(1) + MASK, value)
    value = BEARER_RE.sub(lambda m: m.group(1) + MASK, value)
    value = SECRET_ASSIGN_RE.sub(lambda m: m.group(1) + MASK, value)
    if limit is not None:
        value = value[:limit]
    return value


def redact_sensitive(value: Any, _depth: int = 0) -> Any:
    """递归脱敏 dict/list 中的敏感键与字符串中的凭据片段。"""
    if _depth > 8:
        return MASK
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            key = str(k)
            if SENSITIVE_KEY_RE.search(key):
                out[key] = MASK if v not in (None, "") else ""
            else:
                out[key] = redact_sensitive(v, _depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [redact_sensitive(v, _depth + 1) for v in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


def record_mcp_call(
    db,
    *,
    server: str = "",
    tool: str = "",
    scene: str = "followup",
    arguments: Any = None,
    success: bool = True,
    result: Any = None,
    error: str = "",
    duration_ms: int = 0,
    operator: str = "",
) -> None:
    """写入脱敏后的 MCP 调用日志；独立提交，失败不影响主流程。"""
    safe_args = redact_sensitive(arguments)
    safe_error = redact_text(error, 500)
    safe_result = ""
    if result not in (None, ""):
        try:
            text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
        except Exception:
            text = str(result)
        safe_result = redact_text(text, 500)
    nested = None
    try:
        if db.in_transaction():
            nested = db.begin_nested()
        db.add(MCPCallLog(
            server=str(server or "")[:100],
            tool=str(tool or "")[:200],
            scene=str(scene or "")[:50],
            arguments=safe_args,
            success=bool(success),
            error=(safe_error + (f" | result={safe_result}" if safe_result and not success else ""))[:1000] or None,
            duration_ms=max(0, int(duration_ms or 0)),
            operator=str(operator or "")[:100],
        ))
        db.flush()
        if nested is not None and nested.is_active:
            nested.commit()
    except Exception as exc:
        if nested is not None and nested.is_active:
            nested.rollback()
        else:
            db.rollback()
        logger.warning("MCP 调用审计写入失败: %s", exc)


def list_mcp_calls(db, days: int = 30, limit: int = 100) -> list[dict]:
    since = datetime.now() - timedelta(days=max(1, min(days, 365)))
    rows = (
        db.query(MCPCallLog)
        .filter(MCPCallLog.created_at >= since)
        .order_by(MCPCallLog.id.desc())
        .limit(max(1, min(limit, 500)))
        .all()
    )
    return [
        {
            "id": r.id,
            "server": r.server,
            "tool": r.tool,
            "scene": r.scene,
            "arguments": redact_sensitive(r.arguments),
            "success": bool(r.success),
            "error": redact_text(r.error),
            "duration_ms": r.duration_ms,
            "operator": r.operator,
            "created_at": r.created_at.isoformat(timespec="seconds") if r.created_at else "",
        }
        for r in rows
    ]
