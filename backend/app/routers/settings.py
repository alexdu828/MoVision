"""系统设置路由 - 系统配置 + 登录日志"""

import json
import logging
import base64
import re


from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Query
from fastapi.responses import Response, RedirectResponse
from app.routers.auth import require_role
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import SystemSetting, LoginLog
from app.routers.auth import get_current_user, TokenPayload, get_zabbix_client
from app.models.models import MCPServer
from app.schemas.schemas import MCPServerIn, MCPServerTestIn
from app.config import settings
from app.services.product_info import PRODUCT_DESCRIPTION, get_product_version
from app.services.ai.digest import (
    DEFAULT_PROMPT_DIGEST_DAILY,
    DEFAULT_PROMPT_DIGEST_TREND,
    DEFAULT_PROMPT_PLAN_WEEKLY,
    DEFAULT_PROMPT_PLAN_MONTHLY,
    DEFAULT_PROMPT_GLOBAL_WEEKLY,
    DEFAULT_PROMPT_GLOBAL_MONTHLY,
)
logger = logging.getLogger(__name__)

router = APIRouter()


# ─── 系统设置 ───────────────────────────────────────────

DEFAULT_SETTINGS = {
    "zabbix_api_url": "https://zabbix74-web:8443/api_jsonrpc.php",
    "zabbix_api_timeout": "30",
    # M7 安全收紧：校验默认开启（此前 false，且前端保存会把 false 写入 DB 污染生效值）；
    # 自签证书配 PATROL_ZABBIX_CA_BUNDLE 或显式关闭，见 .env.example / README 升级注意
    "zabbix_verify_ssl": "true",
    # M7 最小权限：不再内置 Zabbix 出厂 Admin（密码默认本就为空、无法登录），
    # 引导配置专用只读账号或 API Token
    "zabbix_username": "",
    "zabbix_password": "",
    "zabbix_api_token": "",
    "system_title": "Sentinel",
    "logo_url": "",
    "dashboard_title": "系统巡检报告",
    "ai_enabled": "false",
    "ai_api_url": "https://api.deepseek.com",
    "ai_api_key": "",
    "ai_model": "deepseek-chat",
    # -- AI 高级参数（前端「AI 分析」tab 写入，DB 持久化）--
    "ai_provider_preset": "deepseek",
    "ai_temperature": "0.3",
    "ai_max_tokens": "1500",
    "ai_timeout": "60",
    "ai_prompt_overview": "你是一名资深的IT运维专家。根据巡检数据生成简洁、准确的分析报告和可操作的优化建议。使用中文回复，语言精炼，不用客套话。返回 Markdown 格式。",
    "ai_use_overview": "true",
    "ai_use_suggestions": "false",
    # -- 报告层 AI prompt（计划报告整体分析 / 全局周报月报趋势；全局日报 v1.9.0 下线）--
    "ai_prompt_digest_daily": DEFAULT_PROMPT_DIGEST_DAILY,
    "ai_prompt_digest_plan_weekly": DEFAULT_PROMPT_PLAN_WEEKLY,
    "ai_prompt_digest_plan_monthly": DEFAULT_PROMPT_PLAN_MONTHLY,
    "ai_prompt_digest_global_weekly": DEFAULT_PROMPT_GLOBAL_WEEKLY,
    "ai_prompt_digest_global_monthly": DEFAULT_PROMPT_GLOBAL_MONTHLY,
    # 兼容旧键：保留配置读取/默认值，避免已有部署引用报错
    "ai_prompt_digest_trend": DEFAULT_PROMPT_DIGEST_TREND,
    # -- 通知配置（前端 Settings 通知页写入，DB 持久化）--
    "smtp_host": "",
    "smtp_port": "587",
    "smtp_user": "",
    "smtp_password": "",
    "smtp_from": "",
    "smtp_test_email": "",
    "smtp_tls_mode": "required",   # required=强制 STARTTLS / off=允许明文（内网无 STARTTLS 网关）
    "wechat_webhook": "",
    "dingtalk_webhook": "",
    # -- Zabbix 当前问题面板的噪音规则（子串匹配白名单，JSON 数组，前端可配置）--
    "zabbix_noise_rules": '["虚拟机未运行","VMware Tools 未运行"]',
    # -- 首次配置向导标记：true 表示已完成向导（仅记录，配置本身由各 settings 接口保存）--
    "setup_wizard_done": "false",
    # -- 全局综合报告调度（v1.7.0 可配置；v1.9.0 全局日报下线仅周/月报；保存后自动重注册）--
    "digest_weekly_day": "0",
    "digest_weekly_time": "00:30",
    "digest_monthly_day": "1",
    "digest_monthly_time": "00:30",
    # -- 执行失败一行提醒开关（scheduler 读取；此前不在白名单导致文档宣称可配却永远写不进）--
    "exec_fail_notify": "true",
    # -- 全局综合报告补充收件人（管理层地址，逗号分隔；与启用计划 email 收件人并集去重）--
    "global_digest_recipients": "",
}

DIGEST_SCHEDULE_KEYS = ("digest_weekly_day", "digest_weekly_time",
                        "digest_monthly_day", "digest_monthly_time")

LOGO_MAX_BYTES = 200 * 1024
LOGO_ALLOWED_TYPES = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
    "image/svg+xml": "svg",
}
LOGO_PUBLIC_PREFIX = "/api/v1/settings/logo"


def _validate_logo_bytes(content_type: str, raw: bytes) -> None:
    """校验图片内容与声明的 MIME 一致；SVG 额外拦截脚本/实体，避免同源 XSS。"""
    if not raw:
        raise HTTPException(status_code=400, detail="图片内容为空")
    if content_type == "image/png":
        ok = raw.startswith(b"\x89PNG\r\n\x1a\n")
    elif content_type == "image/jpeg":
        ok = raw.startswith(b"\xff\xd8\xff")
    elif content_type == "image/gif":
        ok = raw.startswith((b"GIF87a", b"GIF89a"))
    elif content_type == "image/webp":
        ok = raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    elif content_type == "image/svg+xml":
        text = raw.decode("utf-8", errors="ignore").lower()
        ok = "<svg" in text and "<script" not in text and "<!entity" not in text \
            and "javascript:" not in text and re.search(r"\son[a-z]+\s*=", text) is None
    else:
        ok = False
    if not ok:
        raise HTTPException(status_code=400, detail="图片内容无效，请确认文件格式正确且未包含脚本")


def _normalize_logo_value(value) -> str | None:
    """规范化 logo_url；返回 None 表示前端回传了内部公开地址，应保持数据库原值不变。"""
    raw = "" if value is None else str(value).strip()
    if raw.startswith(LOGO_PUBLIC_PREFIX):
        return None
    if not raw:
        return ""
    if raw.startswith("data:"):
        header, sep, encoded = raw.partition(",")
        if not sep or ";base64" not in header:
            raise HTTPException(status_code=400, detail="Logo 数据格式无效")
        mime = header[5:].split(";", 1)[0].strip().lower()
        if mime not in LOGO_ALLOWED_TYPES:
            raise HTTPException(status_code=400, detail="不支持的图片格式，仅支持 PNG/JPG/GIF/WebP/SVG")
        try:
            decoded = base64.b64decode(encoded, validate=True)
        except Exception:
            raise HTTPException(status_code=400, detail="Logo 数据格式无效")
        if len(decoded) > LOGO_MAX_BYTES:
            raise HTTPException(status_code=400, detail="图片过大，请控制在 200KB 以内")
        _validate_logo_bytes(mime, decoded)
        return f"data:{mime};base64," + base64.b64encode(decoded).decode("ascii")
    if not raw.startswith(("http://", "https://", "/")):
        raise HTTPException(status_code=400, detail="Logo 地址格式无效，请上传图片或填写 http(s) 图片 URL")
    return raw


def _logo_public_url(row: SystemSetting | None) -> str:
    """将数据库中的 data URL 转为可缓存公开地址；外部 URL 原样返回。"""
    if not row or not row.value:
        return ""
    value = row.value.strip()
    if not value.startswith("data:"):
        return value
    rev = int(row.updated_at.timestamp() * 1000) if row.updated_at else 0
    return f"{LOGO_PUBLIC_PREFIX}?v={rev}"


def _validate_digest_schedule(settings: dict):
    """仅校验本次提交里出现的调度键，非法值直接 400（防止把调度写坏）。"""
    import re
    for k in ("digest_weekly_time", "digest_monthly_time"):
        if k in settings and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(settings[k])):
            raise HTTPException(status_code=400, detail=f"{k} 格式应为 HH:MM")
    if "digest_weekly_day" in settings and str(settings["digest_weekly_day"]) not in list("0123456"):
        raise HTTPException(status_code=400, detail="digest_weekly_day 应为 0~6（0=周一）")
    if "digest_monthly_day" in settings:
        try:
            d = int(settings["digest_monthly_day"])
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="digest_monthly_day 应为 1~28")
        if not 1 <= d <= 28:
            raise HTTPException(status_code=400, detail="digest_monthly_day 应为 1~28")


@router.get("")
async def get_settings(
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """获取所有系统设置"""
    rows = db.query(SystemSetting).all()
    row_map = {r.key: r for r in rows}
    result = {r.key: r.value for r in rows}
    # 补充默认值
    for k, v in DEFAULT_SETTINGS.items():
        result.setdefault(k, v)
    # 已上传的 data URL 不随设置接口下发（避免每次加载几百 KB JSON），改为可缓存的公开地址
    logo_row = row_map.get("logo_url")
    if logo_row and isinstance(logo_row.value, str) and logo_row.value.startswith("data:"):
        result["logo_url"] = _logo_public_url(logo_row)
    # 脱敏密码/密钥类字段，避免明文外泄
    SENSITIVE_KEYS = {"zabbix_password", "smtp_password", "ai_api_key", "zabbix_api_token",
                       "wechat_webhook", "dingtalk_webhook"}  # webhook URL 查询串含 key，视同密钥脱敏
    for k in SENSITIVE_KEYS:
        if k in result and result[k]:
            result[k] = "******"
    return result


@router.get("/branding")
async def get_branding(db: Session = Depends(get_db)):
    """公开品牌信息（登录页/ favicon 未登录时也需要读取 Logo）。"""
    rows = {
        r.key: r for r in db.query(SystemSetting)
        .filter(SystemSetting.key.in_(["system_title", "logo_url"])).all()
    }
    title_row = rows.get("system_title")
    title = title_row.value if title_row and title_row.value else DEFAULT_SETTINGS["system_title"]
    return {
        "system_title": title,
        "logo_url": _logo_public_url(rows.get("logo_url")),
        "app_version": get_product_version(),
        "product_description": PRODUCT_DESCRIPTION,
    }


@router.get("/logo")
async def get_logo(db: Session = Depends(get_db)):
    """公开读取系统 Logo 图片；data URL 解码后直接返回，外部 URL 302 跳转。"""
    row = db.query(SystemSetting).filter(SystemSetting.key == "logo_url").first()
    if not row or not row.value:
        raise HTTPException(status_code=404, detail="未设置 Logo")
    value = row.value.strip()
    if value.startswith("data:"):
        header, sep, encoded = value.partition(",")
        mime = header[5:].split(";", 1)[0].strip().lower()
        if not sep or ";base64" not in header or mime not in LOGO_ALLOWED_TYPES:
            raise HTTPException(status_code=404, detail="Logo 数据无效")
        try:
            raw = base64.b64decode(encoded, validate=True)
        except Exception:
            raise HTTPException(status_code=404, detail="Logo 数据无效")
        return Response(
            content=raw,
            media_type=mime,
            headers={
                "Cache-Control": "public, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
            },
        )
    if value.startswith(("http://", "https://")):
        return RedirectResponse(value, status_code=302, headers={"Cache-Control": "no-cache"})
    raise HTTPException(status_code=404, detail="Logo 地址无效")


@router.post("/logo")
async def upload_logo(
    file: UploadFile = File(...),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """校验并转换 Logo 为 data URL；由「保存设置」统一落库，避免未保存即生效。"""
    content_type = (file.content_type or "").lower()
    if content_type not in LOGO_ALLOWED_TYPES:
        raise HTTPException(status_code=400, detail="不支持的图片格式，仅支持 PNG/JPG/GIF/WebP/SVG")
    raw = await file.read(LOGO_MAX_BYTES + 1)
    if len(raw) > LOGO_MAX_BYTES:
        raise HTTPException(status_code=400, detail="图片过大，请控制在 200KB 以内")
    _validate_logo_bytes(content_type, raw)
    data_url = f"data:{content_type};base64," + base64.b64encode(raw).decode("ascii")
    return {"message": "Logo 已上传", "logo_url": data_url}


@router.put("")
async def update_settings(
    settings: dict,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """批量更新系统设置（仅允许预定义键，防止越权写入任意 SystemSetting）"""
    ALLOWED = set(DEFAULT_SETTINGS.keys())
    _validate_digest_schedule(settings)
    SECRET_KEYS = {"zabbix_password", "smtp_password", "ai_api_key", "zabbix_api_token",
                    "wechat_webhook", "dingtalk_webhook"}
    for key, value in settings.items():
        if key not in ALLOWED:
            continue
        # 密钥类字段：传空串或脱敏占位符「******」时视为「不修改」，避免误清空已存密码
        if key in SECRET_KEYS and (value is None or value == "" or value == "******"):
            continue
        if key == "logo_url":
            normalized = _normalize_logo_value(value)
            if normalized is None:
                continue
            value = normalized
        from app.services.secret_box import encrypt_setting
        stored = encrypt_setting(key, str(value))
        row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
        if row:
            row.value = stored
        else:
            db.add(SystemSetting(key=key, value=stored))
    from app.services.audit_service import audit
    audit(db, "settings_update", user.sub, "system_settings", f"keys={','.join(sorted(k for k in settings if k in ALLOWED))}")
    db.commit()
    # 全局报告调度变更 → 立即重注册（replace_existing 幂等）
    if any(k in settings for k in DIGEST_SCHEDULE_KEYS):
        try:
            from app.services.scheduler_service import SchedulerService
            SchedulerService().add_digest_jobs()
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning("全局报告调度重注册失败（重启后仍按新配置生效）: %s", e)
    logo_row = db.query(SystemSetting).filter(SystemSetting.key == "logo_url").first()
    return {"message": "设置已保存", "logo_url": _logo_public_url(logo_row)}


@router.post("/setup-complete")
async def setup_complete(
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """标记首次配置向导已完成（仅记录标记；Zabbix/邮箱/AI 配置由各 settings 接口保存）"""
    row = db.query(SystemSetting).filter(SystemSetting.key == "setup_wizard_done").first()
    if row:
        row.value = "true"
    else:
        db.add(SystemSetting(key="setup_wizard_done", value="true"))
    db.commit()
    return {"ok": True, "setup_wizard_done": True}


# ─── 登录日志 ───────────────────────────────────────────

@router.get("/score-thresholds")
async def get_score_thresholds(
    _user: TokenPayload = Depends(get_current_user),
):
    """A3：评分阈值（正常下限/告警下限），前端评分着色统一读取。"""
    return {"ok": settings.SCORE_OK_THRESHOLD, "warn": settings.SCORE_WARN_THRESHOLD}


@router.get("/ai-usage")
async def get_ai_usage(
    days: int = 30,
    db: Session = Depends(get_db),
    _user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """AI Token 用量、月度额度与最近降级原因（P1 可观测性）。"""
    from app.services.ai_usage_service import usage_summary
    return usage_summary(db, days)


@router.get("/login-logs")
async def get_login_logs(
    limit: int = Query(50, le=200),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """获取最近的登录日志（仅 admin；含用户名/IP/UA 等敏感面）"""
    logs = db.query(LoginLog).order_by(LoginLog.id.desc()).limit(limit).all()
    return [
        {
            "id": log.id,
            "username": log.username,
            "login_time": log.login_time.isoformat() if log.login_time else None,
            "ip_address": log.ip_address,
            "status": log.status,
            "user_agent": log.user_agent,
            "fail_reason": log.fail_reason,
        }
        for log in logs
    ]

# ─── MCP 服务配置（设置页可视化维护）──────────────────────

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


@router.get("/zabbix-info")
async def get_zabbix_info(
    user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """获取 Zabbix 系统信息（仅返回真实数据：Zabbix 连通状态 + 数据库版本）"""
    import re
    from sqlalchemy import text

    info = {"server_status": "disconnected", "db_version": "—", "api_version": "—", "host_count": "—"}
    # 数据库版本：直接读取底层 PostgreSQL 真实版本
    try:
        row = db.execute(text("SELECT version()")).fetchone()
        if row:
            m = re.search(r"PostgreSQL\s+[\d.]+", row[0])
            info["db_version"] = m.group(0) if m else row[0].split(" ")[0]
    except Exception as e:
        logger.debug("获取数据库版本失败，保持占位: %s", e, exc_info=True)
    # Zabbix 连通状态：get_zabbix_client 内部已用 host.get 做健康校验，
    # 只要能拿到客户端即说明 Zabbix 已对接且凭据有效 → connected。
    try:
        client = await get_zabbix_client(user)  # 无可用凭据会抛 401
        info["server_status"] = "connected"
        # 版本号：apiinfo.version 为公开方法，不带鉴权裸调最稳（与 test-zabbix 一致）
        try:
            import httpx
            from app.zabbix.client import normalize_api_url
            url = normalize_api_url(client.url)
            if url:
                async with httpx.AsyncClient(timeout=client.timeout, verify=client.verify) as hc:
                    r = await hc.post(
                        url,
                        json={"jsonrpc": "2.0", "method": "apiinfo.version", "params": {}, "id": 1},
                        headers={"Content-Type": "application/json-rpc"},
                    )
                    d = r.json()
                    if "result" in d:
                        info["api_version"] = "Zabbix " + d["result"]
        except Exception as e:
            logger.debug("获取 Zabbix 版本失败，保持占位: %s", e, exc_info=True)
        # 主机数（需鉴权）
        try:
            async with client as c:
                cnt = await c.call("host.get", {"countOutput": True})
                info["host_count"] = str(cnt) + " 台"
        except Exception as e:
            logger.debug("获取主机数失败，保持占位: %s", e, exc_info=True)
    except HTTPException:
        # 无可用 Zabbix 凭据（API Token / 用户名密码均不可用或已失效）
        logger.info("Zabbix 未对接或凭据不可用，server_status=disconnected")
    except Exception as e:
        logger.warning("获取 Zabbix 信息失败，server_status=disconnected: %s", e, exc_info=True)
    return info


@router.post("/test-zabbix")
async def test_zabbix_connection(
    config: dict,
    user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """测试 Zabbix API 连接（仅 admin；可对内网目标发起探测）"""
    # 预初始化：异常处理分支需要引用 url/timeout（异常可能发生在赋值之前）
    url = ""
    timeout = 30
    try:
        api_url = config.get("api_url", ""); api_token = config.get("api_token", "")
        username = config.get("username", ""); password = config.get("password", "")
        # 掩码/空凭据回查库中已存真实值（与 test-ai 同规则）：
        # GET /settings 脱敏为 ******，未重新输入直接测试时不能拿掩码去鉴权
        def _stored(key: str) -> str:
            from app.services.secret_box import decrypt_setting
            row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
            return decrypt_setting(key, row.value) if row and row.value else ""
        if not api_token or (set(api_token) <= set("*•") and len(api_token) >= 3):
            api_token = _stored("zabbix_api_token")
        if not password or (set(password) <= set("*•") and len(password) >= 3):
            password = _stored("zabbix_password")
        if not api_url:
            api_url = _stored("zabbix_api_url") or settings.ZABBIX_API_URL
        if not username:
            username = _stored("zabbix_username")
        # verify_ssl 随表单提交（'true'/'false'）；未传时回查 DB，再回退 env
        _v = config.get("verify_ssl")
        if _v in (None, ""):
            _v = _stored("zabbix_verify_ssl")
        verify = (str(_v).strip().lower() == "true") if _v not in (None, "") else settings.ZABBIX_VERIFY_SSL
        # M7：校验开启且配置了 CA bundle（自签证书）时，httpx 直接支持证书路径
        verify = settings.ZABBIX_CA_BUNDLE if (verify and settings.ZABBIX_CA_BUNDLE) else verify
        # 超时优先取表单显式值（页面可能尚未保存），未传/非法再依次回查 DB/env。
        # 与真实业务客户端（get_zabbix_client）同口径，固定 10s 会在慢链路误报。
        def _timeout_or_none(v):
            try:
                n = int(v)
                return n if n > 0 else None
            except (TypeError, ValueError):
                return None
        raw_timeout = config.get("timeout")
        timeout = _timeout_or_none(raw_timeout) if raw_timeout not in (None, "") else None
        if timeout is None:
            timeout = _timeout_or_none(_stored("zabbix_api_timeout"))
        if timeout is None:
            timeout = _timeout_or_none(settings.ZABBIX_API_TIMEOUT) or 30
        import httpx
        from app.zabbix.client import normalize_api_url
        url = normalize_api_url(api_url)
        if not url: return {"success": False, "message": "API 地址为空"}
        h = {"Content-Type": "application/json-rpc"}
        async with httpx.AsyncClient(timeout=timeout, verify=verify) as client:
            r = await client.post(url, json={"jsonrpc":"2.0","method":"apiinfo.version","params":{},"id":1}, headers=h)
            if r.status_code != 200: return {"success": False, "message": f"HTTP {r.status_code}"}
            d = r.json()
            if "result" not in d: return {"success": False, "message": "非 Zabbix API"}
            ver = d["result"]
            authed = False
            if api_token:
                ah = {**h, "Authorization": f"Bearer {api_token}"}
                r2 = await client.post(url, json={"jsonrpc":"2.0","method":"hostgroup.get","params":{"output":["groupid"],"limit":1},"id":2}, headers=ah)
                if r2.status_code == 200 and "result" in r2.json(): authed = True
            if not authed and username and password:
                r3 = await client.post(url, json={"jsonrpc":"2.0","method":"user.login","params":{"username":username,"password":password},"id":1}, headers=h)
                if r3.status_code == 200 and "result" in r3.json():
                    ah = {**h, "Authorization": f"Bearer {r3.json()['result']}"}
                    r4 = await client.post(url, json={"jsonrpc":"2.0","method":"hostgroup.get","params":{"output":["groupid"],"limit":1},"id":2}, headers=ah)
                    if r4.status_code == 200 and "result" in r4.json(): authed = True
                    # 探测会话用完即注销，避免 Zabbix 侧积累会话；注销失败不影响测试结果
                    try:
                        await client.post(url, json={"jsonrpc":"2.0","method":"user.logout","params":{},"id":3}, headers=ah)
                    except Exception:
                        pass
            if authed: return {"success": True, "message": f"Zabbix {ver} 连接成功", "version": ver}
            return {"success": False, "message": f"认证失败。{ver} 可达但凭据无效", "version": ver}
    except Exception as e:
        logger.error("test zabbix err: %s: %s", type(e).__name__, e)
        # httpx 超时类异常 str() 可能为空，直接透出会让前端显示「未知错误」；
        # 按类型映射为可操作的中文提示，兜底带异常类型名
        detail = str(e).strip()
        try:
            import httpx as _hx
            if isinstance(e, _hx.ConnectTimeout):
                return {"success": False, "message": f"连接超时：{timeout}s 内无法建立到 {url} 的连接（请检查到目标主机的网络/防火墙）"}
            if isinstance(e, _hx.ReadTimeout):
                return {"success": False, "message": f"读取超时：{url} 在 {timeout}s 内未返回，可在系统设置调大「Zabbix 超时」"}
            if isinstance(e, _hx.TimeoutException):
                return {"success": False, "message": f"请求超时（{type(e).__name__}）：{detail or url}"}
            if isinstance(e, _hx.ConnectError):
                cause = (str(e.__cause__).strip() if e.__cause__ else "") or detail
                low = cause.lower()
                if "certificate" in low or "ssl" in low:
                    return {"success": False, "message": f"SSL 证书校验失败：{cause[:100]}（自签名证书请关闭「校验 SSL 证书」）"}
                return {"success": False, "message": f"无法连接 {url}：{cause[:100] or type(e).__name__}"}
        except Exception:
            pass
        name = type(e).__name__
        return {"success": False, "message": f"{name}: {detail[:110]}" if detail else name}


@router.post("/test-smtp")
async def test_smtp(
    config: dict,
    user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """发送测试邮件（仅 admin；SMTP 可被当作外发/探测通道）"""
    try:
        host = config.get("host", "")
        port = int(config.get("port", 587))
        raw_user = config.get("user", "")
        # 与真实发送口径一致：发件人留空时回退登录用户名
        from_addr = config.get("from_addr", "") or raw_user
        login_user = raw_user or from_addr
        password = config.get("password", "")
        to_addr = config.get("to_addr", "")
        # 掩码/空密码回查库中已存真实值（与 test-ai 同规则），否则已保存配置下测试必失败
        if not password or (set(password) <= set("*•") and len(password) >= 3):
            row = db.query(SystemSetting).filter(SystemSetting.key == "smtp_password").first()
            if row and row.value:
                from app.services.secret_box import decrypt_setting
                password = decrypt_setting("smtp_password", row.value)
        # 显式传入的 TLS 模式优先（含旧字段 smtp_tls_mode）；未传时才回查库里已保存配置。
        # 旧实现把"非 off"与"未传"混为一谈，页面切到 required 但未保存测试时会误用库里的 off。
        raw_tls = config.get("tls_mode")
        if raw_tls is None or str(raw_tls).strip() == "":
            raw_tls = config.get("smtp_tls_mode")
        tls_mode = str(raw_tls or "").strip().lower()
        if not tls_mode:
            row = db.query(SystemSetting).filter(SystemSetting.key == "smtp_tls_mode").first()
            tls_mode = (row.value or "").strip().lower() if row and row.value else ""
        tls_off = tls_mode == "off"
        if not host or not from_addr or not to_addr:
            return {"success": False, "message": "SMTP 服务器 / 发件人 / 收件地址 不能为空"}

        # 同步 SMTP 探测移入线程池：慢/黑洞 SMTP 不阻塞事件循环（页面其余请求）
        import asyncio
        from app.services import mailer

        await asyncio.to_thread(
            mailer.deliver_plain, "Zabbix 巡检系统 - 测试邮件",
            "这是一封来自 Zabbix 智能巡检系统的测试邮件。\n\n如果您收到此邮件，说明 SMTP 配置正确。",
            [to_addr], host, port, from_addr, login_user, password, tls_off, timeout=15,
        )
        return {"success": True, "message": "测试邮件已发送"}
    except Exception as e:
        return {"success": False, "message": str(e)[:200]}

@router.post("/test-ai")
async def test_ai_config(
    config: dict,
    user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """测试 AI 模型连接 + 试分析一次（仅 admin；触发上游计费与内网探测）"""
    try:
        api_url = config.get("api_url", "")
        api_key = config.get("api_key", "")
        model = config.get("model", "")
        # 前端加载设置时 API Key 会被后端脱敏为占位符（如 ****** / ●●●●●●），
        # 向导还会把占位符清空；未重新输入就点「测试连接」时须回查库中真实密钥，
        # 否则会用空值/占位符鉴权而必然失败（与 test-zabbix / ai-models 同规则）。
        if not api_key or (set(api_key) <= set("*•") and len(api_key) >= 3):
            row = db.query(SystemSetting).filter(SystemSetting.key == "ai_api_key").first()
            if row and row.value:
                from app.services.secret_box import decrypt_setting
                api_key = decrypt_setting("ai_api_key", row.value)
        if not api_key:
            return {"success": False, "message": "API Key 为空"}
        if not api_url:
            return {"success": False, "message": "API 地址为空"}
        if not model:
            return {"success": False, "message": "模型名称为空"}

        # 解析可选高级参数（带合理默认值，向后兼容旧调用方）
        def _num(val, default, cast):
            try:
                return cast(val) if val not in (None, "") else default
            except (TypeError, ValueError):
                return default

        temperature = _num(config.get("temperature", "0.3"), 0.3, float)
        max_tokens = _num(config.get("max_tokens", "1500"), 1500, int)
        timeout = _num(config.get("timeout", "60"), 60, int)
        prompt_overview = config.get("prompt_overview", "") or DEFAULT_SETTINGS["ai_prompt_overview"]

        from app.services.ai_analyzer import AIAnalyzer
        analyzer = AIAnalyzer(
            api_url=api_url,
            api_key=api_key,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout,
            prompt_overview=prompt_overview,
        )

        # 1) 连通性校验：经 OpenAICompatibleProvider.chat_completion_message 探针（对齐 provider，非裸 httpx）
        #    混合思考模型（Qwen3/Qwen4、DeepSeek-R1 等）可能把 token 预算全部用于推理链：
        #    content 为空但 reasoning_content 非空——模型存活且在生成，不能误判失败
        #    （message_has_output）；预算 64 保证普通模型也有足够回答空间。
        from app.services.ai.provider import OpenAICompatibleProvider, message_has_output
        provider = OpenAICompatibleProvider(api_url=api_url, api_key=api_key, model=model, timeout=15)
        try:
            probe = await provider.chat_completion_message(
                [{"role": "user", "content": "回复 OK"}],
                max_tokens=64, temperature=0.2,
            )
            if not message_has_output(probe):
                return {"success": False, "message": "模型未返回有效内容（连通性校验失败）"}
        except Exception as e:
            return {"success": False, "message": f"连通性校验失败: {str(e)[:150]}"}

        # 2) 试分析一次：用最小样例数据调一次 analyze，确认模型真能返回内容
        sample_summary = {
            "total_hosts": 1,
            "total_checks": 1,
            "healthy": 0,
            "warning": 1,
            "error": 0,
            "critical": 0,
            "overall_score": 80,
        }
        sample_alerts = [{
            "severity": "warning", "host_name": "web-01",
            "check_name": "CPU 使用率", "current_value": "85", "unit": "%",
        }]
        sample_metrics = [{"host_name": "web-01", "metrics_summary": "CPU 85%, 内存 70%"}]
        try:
            content = await analyzer.analyze(sample_summary, sample_alerts, sample_metrics)
        except Exception as e:
            return {"success": False, "message": f"试分析失败: {str(e)[:200]}"}

        # analyze 内部会吞掉 provider 异常并返回兜底文案，必须经 last_status 判成败，
        # 否则模型真实报错时连接测试会拿兜底 HTML「假成功」
        status = analyzer.last_status()
        if not status.get("ok"):
            return {"success": False, "message": f"试分析失败: {str(status.get('error') or '未知错误')[:200]}"}

        if not content or not content.strip():
            return {"success": False, "message": "模型返回为空，未生成分析内容"}

        return {
            "success": True,
            "message": f"连接成功！模型 {model} 试分析通过，返回 {len(content)} 字符",
        }
    except Exception as e:
        return {"success": False, "message": str(e)[:200]}


@router.post("/ai-models")
async def list_ai_models(
    config: dict,
    user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """探测网关可用模型列表（OpenAI 兼容 GET {base}/models，不计费；仅 admin）。

    掩码/空 Key 回查库中真实值（与 test-zabbix 同规则，兼容向导里已保存 Key 置空场景）；
    网关不支持该端点时返回 success=False，前端降级为手动输入。
    """
    try:
        api_url = config.get("api_url", "")
        api_key = config.get("api_key", "")

        def _stored(key: str) -> str:
            from app.services.secret_box import decrypt_setting
            row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
            return decrypt_setting(key, row.value) if row and row.value else ""

        if not api_key or (set(api_key) <= set("*•") and len(api_key) >= 3):
            api_key = _stored("ai_api_key")
        if not api_url:
            return {"success": False, "message": "API 地址为空"}
        if not api_key:
            return {"success": False, "message": "API Key 为空"}

        from app.services.ai.provider import OpenAICompatibleProvider
        provider = OpenAICompatibleProvider(api_url=api_url, api_key=api_key, model="", timeout=15)
        models = await provider.list_models()
        if not models:
            return {"success": False, "message": "网关返回空模型列表，请手动输入模型名称"}
        return {"success": True, "models": models}
    except Exception as e:
        return {"success": False, "message": f"获取模型列表失败: {str(e)[:150]}"}


@router.get("/ai-status")
async def get_ai_status(user: TokenPayload = Depends(get_current_user)):
    """AI 分析器状态查询（实例级；模块级全局态已移除，实时状态请用「测试连接」接口）"""
    return {
        "ok": None,
        "error": "",
        "elapsed": 0.0,
        "mode": "",
        "at": "",
        "note": "模块级全局态已移除；AI 实时连接状态请使用「测试连接」接口",
    }


# ─── Zabbix 当前问题面板：噪音规则（用户可配置）──
NOISE_RULES_DEFAULT = ["虚拟机未运行", "VMware Tools 未运行"]


@router.get("/noise-rules")
async def get_noise_rules(
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """获取 Zabbix 当前问题面板的噪音规则（子串匹配白名单，JSON 数组）"""
    rules = list(NOISE_RULES_DEFAULT)
    row = db.query(SystemSetting).filter(SystemSetting.key == "zabbix_noise_rules").first()
    if row and row.value:
        try:
            parsed = json.loads(row.value)
            if isinstance(parsed, list):
                rules = [str(x) for x in parsed]
        except Exception:
            logger.warning("解析 zabbix_noise_rules 失败，回退默认: %s", row.value)
    return {"rules": rules}


@router.put("/noise-rules")
async def update_noise_rules(
    payload: dict,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """更新噪音规则（仅 admin）。payload: {"rules": [...]}"""
    rules = payload.get("rules", [])
    if not isinstance(rules, list):
        raise HTTPException(status_code=400, detail="rules 必须是数组")
    # 规范化：去空、去重、转字符串、保序
    norm: list[str] = []
    seen: set[str] = set()
    for r in rules:
        s = str(r).strip()
        if s and s not in seen:
            seen.add(s)
            norm.append(s)
    val = json.dumps(norm, ensure_ascii=False)
    row = db.query(SystemSetting).filter(SystemSetting.key == "zabbix_noise_rules").first()
    if row:
        row.value = val
    else:
        db.add(SystemSetting(key="zabbix_noise_rules", value=val))
    db.commit()
    return {"message": "噪音规则已保存", "rules": norm}
