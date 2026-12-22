"""七类趋势分析与预测。

统一契约：
- 历史窗口 30 天，预测窗口 30 天（可由调用方覆盖）；
- 七类趋势：容量耗尽 / 性能劣化 / 可用性下降 / 错误增长 / 资源泄漏 /
  硬件劣化 / 告警升级；
- 预测优先 Zabbix 8.0 原生 forecast/timeleft/baselinewma/baselinedev
  （API 优先、MCP 第二通道），不可用/非法自动回退本地算法；
- 输出必须携带 source/algorithm/native_function/fallback_reason/confidence，
  并给出回测 MAPE、数据完整度与误报抑制（连续 3 周期确认）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Awaitable, Callable

from app.services.forecast_provider import (
    ForecastOutcome,
    local_forecast,
    mcp_native_forecast,
    native_forecast,
)

WINDOW_DAYS = 30
FORECAST_DAYS = 30
PERSIST_PERIODS = 3

TREND_TYPES = {
    "capacity_exhaustion": "容量耗尽",
    "performance_degradation": "性能劣化",
    "availability_decline": "可用性下降",
    "error_growth": "错误增长",
    "resource_leak": "资源泄漏",
    "hardware_degradation": "硬件劣化",
    "alert_escalation": "告警升级",
}

# 检查类型 → 趋势类型
CHECK_TREND_TYPE = {
    "disk_usage": "capacity_exhaustion",
    "memory_usage": "capacity_exhaustion",
    "memory_available": "capacity_exhaustion",
    "cpu_usage": "performance_degradation",
    "cpu_load": "performance_degradation",
    "disk_io": "performance_degradation",
    "network_in": "performance_degradation",
    "network_out": "performance_degradation",
    "ping_loss": "availability_decline",
    "ping_response": "availability_decline",
    "port_check": "availability_decline",
    "service_status": "availability_decline",
    "system_uptime": "availability_decline",
    "log_error_count": "error_growth",
    "alert_status": "alert_escalation",
    "temperature": "hardware_degradation",
    "fan_status": "hardware_degradation",
    "psu_status": "hardware_degradation",
    "raid_status": "hardware_degradation",
    "smart_status": "hardware_degradation",
    "hardware_health": "hardware_degradation",
    "bmc_health": "hardware_degradation",
}

# 趋势类型 → 首选原生函数与本地算法
TREND_METHOD = {
    "capacity_exhaustion": ("timeleft", "linear"),
    "performance_degradation": ("forecast", "linear"),
    "availability_decline": ("forecast", "moving_average"),
    "error_growth": ("forecast", "linear"),
    "resource_leak": ("timeleft", "linear"),
    "hardware_degradation": ("baselinewma", "exponential_smoothing"),
    "alert_escalation": ("baselinedev", "moving_average"),
}


def classify_trend_type(check_type: str) -> str:
    if check_type in CHECK_TREND_TYPE:
        return CHECK_TREND_TYPE[check_type]
    if "memory" in (check_type or "") and "avail" in (check_type or ""):
        return "resource_leak"
    return "performance_degradation"


def data_quality(values: list[float | None], window_days: int = WINDOW_DAYS) -> dict:
    """数据完整度与缺口检查。values 为等间隔日序列，None 表示缺失。"""
    total = max(len(values), window_days)
    present = sum(1 for v in values if isinstance(v, (int, float)) and v is not None)
    completeness = round(present / total, 3) if total else 0.0
    return {
        "window_days": window_days,
        "expected_points": window_days,
        "actual_points": present,
        "completeness": completeness,
        "sufficient": present >= max(4, int(window_days * 0.3)),
    }


def exceeds_threshold(value: float | None, threshold: float | None, operator: str = "gt") -> bool:
    """阈值方向判断：gt/gte/lt/lte/eq/ne，非法/缺失返回 False。"""
    if value is None or threshold is None or not isinstance(value, (int, float)):
        return False
    if operator == "lt":
        return value < threshold
    if operator == "lte":
        return value <= threshold
    if operator == "gte":
        return value >= threshold
    if operator == "eq":
        return value == threshold
    if operator == "ne":
        return value != threshold
    return value > threshold


def is_persistent_risk(values: list[float | None], threshold: float,
                       periods: int = PERSIST_PERIODS, operator: str = "gt") -> bool:
    """误报抑制：连续 periods 个周期越过阈值才确认（支持阈值方向）。"""
    count = 0
    for v in reversed(values):
        if exceeds_threshold(v, threshold, operator):
            count += 1
            if count >= periods:
                return True
        else:
            break
    return False


async def analyze_series(
    check_type: str,
    values: list[float | None],
    *,
    current: float | None = None,
    threshold: float | None = None,
    operator: str = "gt",
    horizon_days: int = FORECAST_DAYS,
    zabbix_client=None,
    item_id: int | str | None = None,
    mcp_caller: Callable[..., Awaitable[Any]] | None = None,
    cache_key: str | None = None,
) -> dict:
    """对单个指标序列执行趋势分析并返回完整溯源结果。"""
    trend_type = classify_trend_type(check_type)
    native_function, local_algorithm = TREND_METHOD[trend_type]
    quality = data_quality(values)
    outcome: ForecastOutcome | None = None
    fallback_reasons: list[str] = []

    if not quality["sufficient"]:
        fallback_reasons.append("数据点不足")

    # 1) Zabbix 原生 API（仅当有 client/item_id 且数据充分）
    if zabbix_client is not None and item_id is not None and quality["sufficient"]:
        try:
            outcome = await native_forecast(
                zabbix_client,
                function=native_function,
                item_id=item_id,
                params={"threshold": threshold, "time_period": horizon_days * 86400}
                if threshold is not None else {"time_period": horizon_days * 86400},
                cache_key=cache_key,
            )
        except Exception as e:
            fallback_reasons.append(str(e))

    # 2) MCP 原生第二通道
    if outcome is None and mcp_caller is not None and item_id is not None and quality["sufficient"]:
        try:
            outcome = await mcp_native_forecast(
                mcp_caller, function=native_function, item_id=item_id,
                params={"threshold": threshold, "time_period": horizon_days * 86400}
                if threshold is not None else {"time_period": horizon_days * 86400},
            )
        except Exception as e:
            fallback_reasons.append(str(e))

    # 3) 本地自动回退
    if outcome is None:
        outcome = local_forecast(
            values,
            algorithm=local_algorithm,
            threshold=threshold,
            horizon_days=horizon_days,
            fallback_reason="; ".join(fallback_reasons) if fallback_reasons else None,
            operator=operator,
        )

    # 误报抑制与风险判定（方向由 operator 决定；无阈值时仅输出预测不判定风险）
    exceeded = exceeds_threshold(current, threshold, operator)
    persistent = threshold is not None and is_persistent_risk(
        values, threshold, operator=operator)
    risk = bool(exceeded and persistent)

    return {
        "trend_type": trend_type,
        "trend_label": TREND_TYPES[trend_type],
        "check_type": check_type,
        "current": current,
        "threshold": threshold,
        "operator": operator,
        "risk": risk,
        "persistent": persistent,
        "source": outcome.source,
        "algorithm": outcome.algorithm,
        "native_function": outcome.native_function,
        "fallback_reason": outcome.fallback_reason,
        "confidence": outcome.confidence,
        "forecast_value": outcome.value,
        "timeleft_days": outcome.timeleft_days,
        "backtest_mape": outcome.backtest_mape,
        "data_points": outcome.data_points,
        "quality": quality,
        "window_days": WINDOW_DAYS,
        "horizon_days": horizon_days,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "details": outcome.details,
    }


def risk_level(result: dict) -> str:
    """风险分级：critical ≤7 天 / warning ≤30 天 / notice 其他风险。"""
    if not result.get("risk"):
        return "ok"
    days = result.get("timeleft_days")
    if days is not None:
        if days <= 7:
            return "critical"
        if days <= 30:
            return "warning"
    return "notice"
