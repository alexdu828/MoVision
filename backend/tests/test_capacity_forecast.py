"""容量预测单元测试（算法置信门槛 + 报告渲染段）。

纯函数直调，不触 DB/Zabbix。覆盖：
- 线性上升可预测 / 下降不报 / 波动大不报 / 样本少不报 / 超 horizon 不报 / 已满
- pfree 归一后语义（调用方已归一，本模块只处理使用率%）
- forecast_from_results 提取与排序
- capacity_section 渲染（有/无预测项）
"""

from datetime import datetime, timedelta
from types import SimpleNamespace

from app.services.capacity_forecast import (
    forecast_capacity, forecast_from_results, CapacityForecast,
)
from app.services import report_style as rst


def _points(daily_values: list[float], start: datetime | None = None) -> list[dict]:
    """构造 trend 小时点：每天 24 点，值=日均值（简化，日内无波动）。"""
    start = start or datetime(2026, 9, 1)
    pts = []
    for i, v in enumerate(daily_values):
        day = start + timedelta(days=i)
        for h in range(24):
            ts = int((day + timedelta(hours=h)).timestamp())
            pts.append({"clock": str(ts), "value_avg": str(v)})
    return pts


def test_rising_linear_predicts():
    # 每天 +1%，当前 80% → 20 天后满
    vals = [74 + i for i in range(7)]  # 74..80
    fc = forecast_capacity(_points(vals), current=80.0, now=datetime(2026, 9, 8))
    assert fc is not None
    assert fc.days_left == 20
    assert fc.slope_per_day == 1.0
    assert fc.r2 >= 0.99
    assert fc.level == "warning"  # 20 天 ≤30
    assert fc.exhaust_date == "2026-09-28"


def test_critical_within_7_days():
    vals = [90 + i for i in range(7)]  # 90..96
    fc = forecast_capacity(_points(vals), current=96.0, now=datetime(2026, 9, 8))
    assert fc is not None
    assert fc.days_left == 4
    assert fc.level == "critical"


def test_declining_not_reported():
    vals = [90 - i for i in range(7)]  # 下降
    assert forecast_capacity(_points(vals), current=84.0) is None


def test_flat_not_reported():
    vals = [80.0] * 7
    assert forecast_capacity(_points(vals), current=80.0) is None


def test_noisy_low_r2_not_reported():
    vals = [80, 95, 70, 98, 65, 99, 60]  # 剧烈波动
    fc = forecast_capacity(_points(vals), current=60.0)
    # 斜率可能正可能负，但 R² 极低 → 不报
    assert fc is None


def test_insufficient_days_not_reported():
    vals = [80, 81, 82]  # 仅 3 天 < MIN_DAYS=4
    assert forecast_capacity(_points(vals), current=82.0) is None


def test_beyond_horizon_not_reported():
    vals = [80 + i * 0.05 for i in range(7)]  # 极慢增速，>90 天
    assert forecast_capacity(_points(vals), current=80.35) is None


def test_already_full():
    vals = [95 + i for i in range(7)]
    fc = forecast_capacity(_points(vals), current=100.0, now=datetime(2026, 9, 8))
    assert fc is not None
    assert fc.days_left == 0
    assert fc.level == "critical"


def test_none_current_not_reported():
    assert forecast_capacity(_points([80, 81, 82, 83]), current=None) is None


def test_empty_points_not_reported():
    assert forecast_capacity([], current=80.0) is None


def test_forecast_from_results_extraction_and_sort():
    r1 = SimpleNamespace(check_type="disk_usage", host_name="db-01", check_name="磁盘",
                         instance="/data", detail={"capacity_forecast": {
                             "current": 90, "days_left": 5, "exhaust_date": "2026-09-13",
                             "slope_per_day": 2, "level": "critical"}})
    r2 = SimpleNamespace(check_type="memory_usage", host_name="app-01", check_name="内存",
                         instance=None, detail={"capacity_forecast": {
                             "current": 70, "days_left": 25, "exhaust_date": "2026-10-03",
                             "slope_per_day": 1.2, "level": "warning"}})
    r3 = SimpleNamespace(check_type="cpu_usage", host_name="web-01", check_name="CPU",
                         instance=None, detail={})  # 非容量类型，忽略
    r4 = SimpleNamespace(check_type="disk_usage", host_name="db-02", check_name="磁盘",
                         instance=None, detail=None)  # 无预测，忽略
    out = forecast_from_results([r2, r1, r3, r4])
    assert len(out) == 2
    assert out[0]["host"] == "db-01"  # days_left 5 排前
    assert out[1]["host"] == "app-01"
    assert out[0]["instance"] == "/data"


def test_forecast_from_results_keeps_latest_per_item():
    """周/月窗口内同一主机+检查项+实例只保留最近一次结果，避免重复行。"""
    from datetime import datetime
    old = SimpleNamespace(
        id=1, checked_at=datetime(2026, 9, 8, 9, 0), check_type="disk_usage",
        host_name="db-01", check_name="磁盘使用率", instance="/data",
        detail={"capacity_forecast": {
            "current": 88.0, "days_left": 12, "exhaust_date": "2026-09-20",
            "slope_per_day": 1.0, "level": "warning"}})
    new = SimpleNamespace(
        id=2, checked_at=datetime(2026, 9, 14, 9, 0), check_type="disk_usage",
        host_name="db-01", check_name="磁盘使用率", instance="/data",
        detail={"capacity_forecast": {
            "current": 91.0, "days_left": 5, "exhaust_date": "2026-09-19",
            "slope_per_day": 1.8, "level": "critical"}})
    out = forecast_from_results([new, old])
    assert len(out) == 1
    assert out[0]["current"] == 91.0 and out[0]["days_left"] == 5


def test_capacity_section_renders():
    forecasts = [{
        "host": "db-01", "check": "磁盘使用率", "instance": "/data",
        "current": 90, "days_left": 5, "exhaust_date": "2026-09-13",
        "slope": 2.0, "level": "critical",
    }]
    html = rst.capacity_section(forecasts)
    assert "容量风险预警" in html
    assert "db-01" in html and "/data" in html
    assert "5 天" in html and "2026-09-13" in html
    assert "紧急" in html
    assert rst.DANGER in html


def test_capacity_section_empty():
    assert rst.capacity_section([]) == ""


def test_capacity_section_does_not_repeat_instance_suffix():
    forecasts = [{
        "host": "db-01", "check": "磁盘使用率 · /data", "instance": "/data",
        "current": 91, "days_left": 5, "exhaust_date": "2026-09-13",
        "slope": 1.6, "level": "critical",
    }]
    html = rst.capacity_section(forecasts)
    assert "磁盘使用率 · /data</td>" in html
    assert "磁盘使用率 · /data · /data" not in html


def test_capacity_section_full_shows_zero():
    forecasts = [{"host": "h", "check": "c", "instance": "", "current": 100,
                  "days_left": 0, "exhaust_date": "2026-09-08", "slope": 1, "level": "critical"}]
    html = rst.capacity_section(forecasts)
    assert "已满" in html