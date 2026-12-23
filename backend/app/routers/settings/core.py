"""系统设置核心路由 - 系统配置、品牌、登录日志与噪音规则"""

import base64
import json
import logging
import re

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.models import LoginLog, SystemSetting
from app.routers.auth import TokenPayload, get_current_user, require_role
from app.services.ai.digest import (
    DEFAULT_PROMPT_DIGEST_DAILY,
    DEFAULT_PROMPT_DIGEST_TREND,
    DEFAULT_PROMPT_GLOBAL_MONTHLY,
    DEFAULT_PROMPT_GLOBAL_WEEKLY,
    DEFAULT_PROMPT_PLAN_MONTHLY,
    DEFAULT_PROMPT_PLAN_WEEKLY,
)
from app.services.product_info import PRODUCT_DESCRIPTION, get_product_version

logger = logging.getLogger(__name__)
router = APIRouter()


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
    # P2 独立场景开关：AI 总开关之外可分别停用报告分析与故障追问，不影响对方
    "ai_digest_enabled": "true",
    "ai_followup_enabled": "true",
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
    "digest_weekly_time": "08:00",
    "digest_monthly_day": "1",
    "digest_monthly_time": "08:00",
    # -- 每日巡检采集时刻（采集与报告发送解耦；默认 23:00）--
    "collect_time": "23:00",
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


@router.get("/prompt-defaults")
async def get_prompt_defaults(_user=Depends(get_current_user)):
    """返回报告分析提示词的出厂默认值，供前端逐项恢复默认（不读库内覆盖值）。"""
    keys = [
        "ai_prompt_overview",
        "ai_prompt_digest_daily",
        "ai_prompt_digest_plan_weekly",
        "ai_prompt_digest_plan_monthly",
        "ai_prompt_digest_global_weekly",
        "ai_prompt_digest_global_monthly",
    ]
    return {k: DEFAULT_SETTINGS.get(k, "") for k in keys}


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
    if any(str(k).startswith("zabbix_") for k in settings):
        from app.routers.auth import invalidate_zabbix_client_cache
        from app.services import chain_state as cs
        invalidate_zabbix_client_cache()
        cs.invalidate_live_signals_cache()
    # 全局报告调度变更 → 立即重注册（replace_existing 幂等）
    if "collect_time" in settings:
        try:
            from app.services.scheduler_service import SchedulerService
            SchedulerService().add_collection_job()
        except Exception as e:
            logger.warning("采集调度重注册失败（重启后仍按新配置生效）: %s", e)
    if any(k in settings for k in DIGEST_SCHEDULE_KEYS):
        try:
            from app.services.scheduler_service import SchedulerService
            SchedulerService().add_digest_jobs()
        except Exception as e:
            logger.warning("全局报告调度重注册失败（重启后仍按新配置生效）: %s", e)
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
    """A3：评分阈值（正常下限/告警下限）与级别标签，前端评分着色统一读取。"""
    from app.services.thresholds import score_level_labels
    labels = score_level_labels()
    return {
        "ok": settings.SCORE_OK_THRESHOLD,
        "warn": settings.SCORE_WARN_THRESHOLD,
        "labels": {"ok": labels[0], "warn": labels[1], "err": labels[2]},
    }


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


@router.get("/availability")
async def get_availability(
    days: int = 7,
    db: Session = Depends(get_db),
    _user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """可用率自监控：探针可用率与巡检/采集/报告任务成功率。"""
    from app.services.availability_service import summarize_availability
    return summarize_availability(db, days)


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
