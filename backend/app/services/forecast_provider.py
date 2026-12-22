"""趋势预测提供方：Zabbix 8.0 原生函数优先，本地算法自动兜底。

约定（报告/AI 输出必须带齐）：
- source: zabbix_native | local
- algorithm: forecast | timeleft | baselinewma | baselinedev | linear | moving_average | exponential_smoothing
- native_function: 命中的原生函数名（本地为 None）
- fallback_reason: 回退原因（原生成功为 None）
- confidence: 0~1

原生能力按函数级探测并缓存，不按 Zabbix 主版本硬编码。API 原生优先，
MCP 原生作为第二通道（由调用方注入），均不可用或结果非法时本地自动回退。
"""

from __future__ import annotations

import logging
import math
import statistics
from dataclasses import dataclass, asdict, field
from typing import Any, Callable, Awaitable

from app.zabbix.client import ZabbixAPIError

logger = logging.getLogger(__name__)

NATIVE_FUNCTIONS = ("forecast", "timeleft", "baselinewma", "baselinedev")
_PROBE_CACHE: dict[tuple[str, str], bool] = {}
NATIVE_METHOD_OVERRIDES: dict[str, str] = {}


def reset_probe_cache() -> None:
    _PROBE_CACHE.clear()


def _native_method(function: str) -> str:
    return NATIVE_METHOD_OVERRIDES.get(function, f"{function}.get")


async def probe_native_function(client, function: str, cache_key: str | None = None) -> bool:
    """函数级探测：调用一次只读查询，成功即视为支持；方法不存在/权限不足视为不支持。"""
    key = (cache_key or getattr(client, "url", "") or "default", function)
    if key in _PROBE_CACHE:
        return _PROBE_CACHE[key]
    method = _native_method(function)
    try:
        await client.call(method, {"output": ["itemid"], "limit": 1})
        _PROBE_CACHE[key] = True
    except ZabbixAPIError as e:
        logger.debug("Zabbix 原生函数 %s 不可用: %s", function, e)
        _PROBE_CACHE[key] = False
    except Exception as e:  # 网络异常同样视为本次不可用，但缓存短失败结果避免拖垮报告
        logger.debug("Zabbix 原生函数 %s 探测异常: %s", function, e)
        _PROBE_CACHE[key] = False
    return _PROBE_CACHE[key]


@dataclass
class ForecastOutcome:
    source: str = "local"
    algorithm: str = "linear"
    native_function: str | None = None
    fallback_reason: str | None = None
    value: float | None = None
    timeleft_days: float | None = None
    confidence: float = 0.0
    backtest_mape: float | None = None
    data_points: int = 0
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def _finite(x: Any) -> bool:
    try:
        return x is not None and math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def _clean_series(values: list[float | None]) -> list[float]:
    return [float(v) for v in values if _finite(v)]


def _linear_fit(ys: list[float]) -> tuple[float, float, float]:
    """最小二乘，返回 (slope, intercept, r2)。"""
    n = len(ys)
    if n < 2:
        return 0.0, ys[0] if ys else 0.0, 0.0
    mx = (n - 1) / 2
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in range(n))
    sxy = sum((x - mx) * (y - my) for x, y in enumerate(ys))
    slope = sxy / sxx if sxx else 0.0
    intercept = my - slope * mx
    ss_res = sum((y - (slope * x + intercept)) ** 2 for x, y in enumerate(ys))
    ss_tot = sum((y - my) ** 2 for y in ys)
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else (1.0 if ss_res == 0 else 0.0)
    return slope, intercept, r2


def _moving_average(ys: list[float], window: int = 3) -> float:
    tail = ys[-window:]
    return sum(tail) / len(tail) if tail else 0.0


def _exponential_smoothing(ys: list[float], alpha: float = 0.3) -> float:
    if not ys:
        return 0.0
    level = ys[0]
    for y in ys[1:]:
        level = alpha * y + (1 - alpha) * level
    return level


def _baselinewma(ys: list[float], window: int = 7) -> float:
    tail = ys[-window:]
    if not tail:
        return 0.0
    weights = list(range(1, len(tail) + 1))
    return sum(v * w for v, w in zip(tail, weights)) / sum(weights)


def _baselinedev(ys: list[float], window: int = 7) -> float:
    tail = ys[-window:]
    return statistics.pstdev(tail) if len(tail) > 1 else 0.0


def _backtest_mape(ys: list[float], predictor: Callable[[list[float]], float]) -> float | None:
    n = len(ys)
    holdout = min(3, max(1, n // 4))
    if n - holdout < 3:
        return None
    errors = []
    for i in range(n - holdout, n):
        actual = ys[i]
        pred = predictor(ys[:i])
        if abs(actual) < 1e-9:
            continue
        errors.append(abs((actual - pred) / actual))
    if not errors:
        return None
    return round(sum(errors) / len(errors) * 100, 2)


def _confidence(mape: float | None, points: int, r2: float | None = None) -> float:
    # 数据点充分度：30 天窗口为满分；样本越少置信度越低
    sample_factor = min(1.0, points / 30.0)
    if mape is None:
        acc_factor = 0.5
    else:
        acc_factor = max(0.0, 1.0 - mape / 100.0)
    fit_factor = 1.0 if r2 is None else max(0.0, min(1.0, r2))
    return round(max(0.0, min(1.0, sample_factor * acc_factor * fit_factor)), 3)


def local_forecast(
    values: list[float | None],
    *,
    algorithm: str = "linear",
    threshold: float | None = None,
    horizon_days: int = 30,
    fallback_reason: str | None = None,
    operator: str = "gt",
) -> ForecastOutcome:
    """本地兜底算法。algorithm: linear / moving_average / exponential_smoothing / baselinewma / baselinedev。"""
    ys = _clean_series(values)
    out = ForecastOutcome(
        source="local", algorithm=algorithm, fallback_reason=fallback_reason,
        data_points=len(ys),
    )
    if not ys:
        out.confidence = 0.0
        return out

    if algorithm == "moving_average":
        pred = _moving_average(ys, 3)
        out.value = round(pred, 4)
        out.backtest_mape = _backtest_mape(ys, lambda s: _moving_average(s, 3))
        out.confidence = _confidence(out.backtest_mape, len(ys))
        return out
    if algorithm == "exponential_smoothing":
        pred = _exponential_smoothing(ys, 0.3)
        out.value = round(pred, 4)
        out.backtest_mape = _backtest_mape(ys, lambda s: _exponential_smoothing(s, 0.3))
        out.confidence = _confidence(out.backtest_mape, len(ys))
        return out
    if algorithm == "baselinewma":
        pred = _baselinewma(ys, 7)
        out.value = round(pred, 4)
        out.backtest_mape = _backtest_mape(ys, lambda s: _baselinewma(s, 7))
        out.confidence = _confidence(out.backtest_mape, len(ys))
        return out
    if algorithm == "baselinedev":
        out.value = round(_baselinedev(ys, 7), 4)
        out.confidence = _confidence(0.0, len(ys))
        return out

    # 默认线性回归
    slope, intercept, r2 = _linear_fit(ys)
    pred = intercept + slope * len(ys)
    out.value = round(pred, 4)
    out.backtest_mape = _backtest_mape(ys, lambda s: _linear_fit(s)[1] + _linear_fit(s)[0] * len(s))
    out.confidence = _confidence(out.backtest_mape, len(ys), r2)
    out.details["slope"] = round(slope, 6)
    out.details["intercept"] = round(intercept, 6)
    out.details["r2"] = round(r2, 4)
    if threshold is not None:
        if operator in ("lt", "lte"):
            # 越低越差（如可用内存/uptime）：沿负斜率外推穿越阈值天数
            if slope < 0 and threshold < ys[-1]:
                days = (ys[-1] - threshold) / (-slope)
                if 0 <= days <= horizon_days:
                    out.timeleft_days = round(days, 1)
                else:
                    out.timeleft_days = None
            elif slope < 0 and threshold >= ys[-1]:
                out.timeleft_days = 0.0
        elif operator in ("gt", "gte"):
            if slope > 0 and threshold > ys[-1]:
                days = (threshold - ys[-1]) / slope
                if 0 <= days <= horizon_days:
                    out.timeleft_days = round(days, 1)
                else:
                    out.timeleft_days = None
            elif slope > 0 and threshold <= ys[-1]:
                out.timeleft_days = 0.0
    return out


async def native_forecast(
    client,
    *,
    function: str,
    item_id: int | str,
    params: dict | None = None,
    cache_key: str | None = None,
    fallback_reason: str | None = None,
    algorithm: str | None = None,
) -> ForecastOutcome:
    """尝试调用 Zabbix 原生函数；不可用或结果非法时抛 ValueError，由调用方回退。"""
    if function not in NATIVE_FUNCTIONS:
        raise ValueError(f"未知原生函数: {function}")
    if not await probe_native_function(client, function, cache_key):
        raise ValueError(f"Zabbix 原生函数 {function} 不可用")
    call_params = {"itemids": [item_id], "output": "extend"}
    if params:
        call_params.update(params)
    try:
        result = await client.call(_native_method(function), call_params)
    except ZabbixAPIError as e:
        raise ValueError(f"原生函数 {function} 调用失败: {e}") from e
    if not isinstance(result, list) or not result:
        raise ValueError(f"原生函数 {function} 返回空结果")
    row = result[0] if isinstance(result[0], dict) else {}
    value = row.get("value")
    if not _finite(value):
        # 兼容返回直接数值的封装
        value = result[0] if _finite(result[0]) else None
    if value is None:
        raise ValueError(f"原生函数 {function} 返回非法值")
    timeleft = row.get("timeleft")
    out = ForecastOutcome(
        source="zabbix_native",
        algorithm=algorithm or function,
        native_function=function,
        fallback_reason=fallback_reason,
        value=round(float(value), 4),
        timeleft_days=round(float(timeleft), 1) if _finite(timeleft) else None,
        confidence=0.9,
        details={"raw": row},
    )
    return out


async def mcp_native_forecast(
    caller: Callable[..., Awaitable[Any]],
    *,
    function: str,
    item_id: int | str,
    params: dict | None = None,
    algorithm: str | None = None,
) -> ForecastOutcome:
    """MCP 原生第二通道。caller(tool_name, arguments) 由 MCP 客户端注入。"""
    try:
        result = await caller(f"{function}.get", {"itemids": [item_id], **(params or {})})
    except Exception as e:
        raise ValueError(f"MCP 原生函数 {function} 不可用: {e}") from e
    row = result[0] if isinstance(result, list) and result else result
    value = row.get("value") if isinstance(row, dict) else row
    if not _finite(value):
        raise ValueError(f"MCP 原生函数 {function} 返回非法值")
    timeleft = row.get("timeleft") if isinstance(row, dict) else None
    return ForecastOutcome(
        source="zabbix_native",
        algorithm=algorithm or function,
        native_function=function,
        value=round(float(value), 4),
        timeleft_days=round(float(timeleft), 1) if _finite(timeleft) else None,
        confidence=0.85,
        details={"channel": "mcp"},
    )
