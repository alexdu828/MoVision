"""趋势分析七类、原生优先/本地兜底、质量校验与误报抑制测试。"""

import asyncio
import pytest

from app.services import forecast_provider
from app.services.forecast_provider import local_forecast
from app.services.trend_service import (
    TREND_TYPES, analyze_series, classify_trend_type, data_quality,
    is_persistent_risk, risk_level,
)
from app.zabbix.client import ZabbixAPIError


class FakeClient:
    def __init__(self, native=False):
        self.native = native
        self.calls = []
        self.url = "http://fake"

    async def call(self, method, params=None):
        self.calls.append((method, params))
        if not self.native:
            raise ZabbixAPIError(-32602, "Invalid params", "Method not found")
        if method.endswith(".get"):
            if method == "timeleft.get":
                return [{"value": 88.0, "timeleft": 12.5}]
            if method == "baselinedev.get":
                return [{"value": 2.5}]
            return [{"value": 91.0}]
        raise ZabbixAPIError(-32602, "Invalid params")


@pytest.fixture(autouse=True)
def _clear_cache():
    forecast_provider.reset_probe_cache()
    yield
    forecast_provider.reset_probe_cache()


def test_seven_trend_types_mapping():
    assert len(TREND_TYPES) == 7
    assert classify_trend_type("disk_usage") == "capacity_exhaustion"
    assert classify_trend_type("cpu_usage") == "performance_degradation"
    assert classify_trend_type("ping_loss") == "availability_decline"
    assert classify_trend_type("log_error_count") == "error_growth"
    assert classify_trend_type("memory_available") == "capacity_exhaustion"
    assert classify_trend_type("temperature") == "hardware_degradation"
    assert classify_trend_type("alert_status") == "alert_escalation"


def test_native_api_preferred_when_available():
    client = FakeClient(native=True)
    values = [50 + i for i in range(20)]
    out = asyncio.run(analyze_series(
        "disk_usage", values, current=69, threshold=90,
        zabbix_client=client, item_id=1001, cache_key="t1",
    ))
    assert out["source"] == "zabbix_native"
    assert out["native_function"] == "timeleft"
    assert out["algorithm"] == "timeleft"
    assert out["fallback_reason"] is None
    assert out["timeleft_days"] == 12.5


def test_fallback_to_local_with_reason():
    client = FakeClient(native=False)
    values = [50 + i for i in range(20)]
    out = asyncio.run(analyze_series(
        "cpu_usage", values, current=69, threshold=90,
        zabbix_client=client, item_id=1001, cache_key="t2",
    ))
    assert out["source"] == "local"
    assert out["algorithm"] == "linear"
    assert out["native_function"] is None
    assert out["fallback_reason"]
    assert out["confidence"] >= 0
    assert out["backtest_mape"] is not None


def test_mcp_second_channel_when_api_unavailable():
    client = FakeClient(native=False)

    async def mcp(tool, args):
        return [{"value": 77.7}]

    out = asyncio.run(analyze_series(
        "cpu_usage", [50 + i for i in range(20)], current=69, threshold=90,
        zabbix_client=client, item_id=1001, mcp_caller=mcp, cache_key="t3",
    ))
    assert out["source"] == "zabbix_native"
    assert out["details"]["channel"] == "mcp"


def test_insufficient_data_uses_local_and_reports_quality():
    out = asyncio.run(analyze_series("cpu_usage", [50, 51], current=51, threshold=90))
    assert out["source"] == "local"
    assert out["quality"]["sufficient"] is False
    assert out["quality"]["completeness"] < 1


def test_local_linear_timeleft_and_algorithms():
    values = [10, 20, 30, 40, 50, 60, 70]
    out = local_forecast(values, algorithm="linear", threshold=100, horizon_days=30)
    assert out.source == "local"
    assert out.details["slope"] == pytest.approx(10)
    assert out.timeleft_days == pytest.approx(3.0)
    assert out.backtest_mape is not None
    assert local_forecast(values, algorithm="moving_average").value is not None
    assert local_forecast(values, algorithm="exponential_smoothing").value is not None
    assert local_forecast(values, algorithm="baselinewma").value is not None
    assert local_forecast(values, algorithm="baselinedev").value > 0


def test_downward_operator_and_local_timeleft():
    # 可用内存/uptime 越低越差：下降序列触发风险，并外推向下穿越阈值天数
    values = [100, 90, 80, 70, 60, 40, 30, 20]
    out = asyncio.run(analyze_series(
        "memory_available", values, current=20, threshold=50, operator="lt",
    ))
    assert out["risk"] is True and out["operator"] == "lt"
    # 下降序列尚未穿越阈值时仅外推 timeleft（40 → 30，斜率 -10/周期）
    fc = asyncio.run(analyze_series(
        "memory_available", [100, 90, 80, 70, 60, 50, 40],
        current=40, threshold=30, operator="lt",
    ))
    assert fc["timeleft_days"] == pytest.approx(1.0)
    # 无阈值时仅预测，不判定风险
    no_th = asyncio.run(analyze_series("cpu_usage", values, current=20))
    assert no_th["risk"] is False and no_th["forecast_value"] is not None


def test_three_period_suppression_and_risk_level():
    assert is_persistent_risk([80, 85, 90, 95], 80) is True
    assert is_persistent_risk([95, 90, 80, 85], 80) is False
    assert risk_level({"risk": False}) == "ok"
    assert risk_level({"risk": True, "timeleft_days": 5}) == "critical"
    assert risk_level({"risk": True, "timeleft_days": 20}) == "warning"
    assert risk_level({"risk": True, "timeleft_days": None}) == "notice"


def test_data_quality_counts_missing():
    q = data_quality([1, 2, None, 4] + [None] * 26)
    assert q["actual_points"] == 3
    assert q["expected_points"] == 30
    assert q["sufficient"] is False


def test_probe_cache_reuses_result_per_function_and_endpoint():
    from app.services.forecast_provider import probe_native_function
    client = FakeClient(native=True)
    assert asyncio.run(probe_native_function(client, "timeleft", "k1")) is True
    assert asyncio.run(probe_native_function(client, "timeleft", "k1")) is True
    assert len(client.calls) == 1
    # 不同函数分别探测
    assert asyncio.run(probe_native_function(client, "forecast", "k1")) is True
    assert len(client.calls) == 2
    # 失败结果同样缓存，避免逐指标重复探测
    bad = FakeClient(native=False)
    assert asyncio.run(probe_native_function(bad, "forecast", "k2")) is False
    assert asyncio.run(probe_native_function(bad, "forecast", "k2")) is False
    assert len(bad.calls) == 1
