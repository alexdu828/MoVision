"""产品元数据单一来源：产品名称、版本号与产品说明。

公开品牌接口与所有报告页脚（HTML/邮件/PDF/Excel）共用同一份配置，避免
前端、后端与导出物各写一份导致版本或文案漂移。
"""

from app.config import settings

PRODUCT_DESCRIPTION = (
    "面向 Zabbix 的日报与故障分析平台。"
    "把噪声收束成判断，让每一次异常都有清晰的落点。"
)


def get_product_version() -> str:
    """当前产品版本（不含前缀 v）。"""
    return settings.APP_VERSION.strip().lstrip("vV")


def get_product_name(db=None) -> str:
    """系统显示名称：优先读取系统设置 system_title，缺失时回落 APP_NAME。"""
    if db is not None:
        from app.models.models import SystemSetting
        row = (
            db.query(SystemSetting)
            .filter(SystemSetting.key == "system_title")
            .first()
        )
        if row is not None and row.value and row.value.strip():
            return row.value.strip()
    return settings.APP_NAME
