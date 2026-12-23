"""AI 配置读取（SystemSetting 唯一入口）。

供单次巡检报告 AI、问题建议批处理与按需分析复用，避免各调用方各自解析
开关、密钥与超时参数。AI 总开关关闭或三件套不完整时返回 None。
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from app.models.models import SystemSetting


def _num(value, default, cast):
    try:
        return cast(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        return default


def load_ai_config(db: Session) -> Optional[dict]:
    """读取 AI 配置；未启用或缺少 api_url/api_key/model 返回 None。

    返回值包含总开关之外的场景开关：
    - use_overview：单次报告 AI 概览（ai_use_overview，默认 true）
    - use_suggestions：问题 AI 建议（ai_use_suggestions，默认 false）
    """
    from app.services.secret_box import decrypt_setting

    rows = {
        r.key: decrypt_setting(r.key, r.value)
        for r in db.query(SystemSetting).all()
    }
    if (rows.get("ai_enabled") or "").strip().lower() != "true":
        return None
    api_url = (rows.get("ai_api_url") or "").strip()
    api_key = (rows.get("ai_api_key") or "").strip()
    model = (rows.get("ai_model") or "").strip()
    if not (api_url and api_key and model):
        return None

    return {
        "api_url": api_url,
        "api_key": api_key,
        "model": model,
        "timeout": max(1, _num(rows.get("ai_timeout"), 60, int)),
        "max_tokens": max(1, _num(rows.get("ai_max_tokens"), 1500, int)),
        "temperature": _num(rows.get("ai_temperature"), 0.3, float),
        "prompt_overview": (rows.get("ai_prompt_overview") or "").strip(),
        "use_overview": (rows.get("ai_use_overview") or "true").strip().lower() == "true",
        "use_suggestions": (rows.get("ai_use_suggestions") or "false").strip().lower() == "true",
    }
