"""六类异常、跨类去重与 9 维 Top N 测试。"""

from types import SimpleNamespace

from app.models.models import Severity
from app.services.anomaly_service import (
    ANOMALY_CATEGORIES, TOP_N_DIMENSIONS, build_anomaly_summary,
    classify_anomaly, collect_anomalies, rank_top_n,
)


def _r(check_type, severity=Severity.WARNING, host="h1", item="k1", instance="",
       detail=None, business_group="", template_name="tpl"):
    return SimpleNamespace(
        host_id=1 if host == "h1" else 2, host_name=host, host_ip="10.0.0.1", check_type=check_type,
        check_name=check_type, item_key=item, instance=instance, severity=severity,
        current_value="x", raw_value=1.0, unit="", detail=detail or {},
        checked_at=None, template_name=template_name, business_group=business_group,
    )


def test_six_categories_cover_all_checks():
    assert len(ANOMALY_CATEGORIES) == 6
    assert classify_anomaly(_r("ping_loss", Severity.CRITICAL)) == "availability"
    assert classify_anomaly(_r("cpu_usage", Severity.WARNING)) == "performance"
    assert classify_anomaly(_r("disk_usage", Severity.ERROR)) == "capacity"
    assert classify_anomaly(_r("raid_status", Severity.ERROR)) == "hardware"
    assert classify_anomaly(_r("alert_status", Severity.CRITICAL)) == "alert"
    assert classify_anomaly(_r("cpu_usage", Severity.UNKNOWN)) == "data_quality"
    assert classify_anomaly(_r("cpu_usage", Severity.WARNING, detail={"freshness": {"reason": "stale"}})) == "data_quality"


def test_cross_category_dedup_keeps_highest_severity():
    results = [
        _r("cpu_usage", Severity.WARNING, item="system.cpu.util"),
        _r("cpu_usage", Severity.CRITICAL, item="system.cpu.util"),
        _r("cpu_usage", Severity.WARNING, item="system.cpu.util", instance="cpu0"),
    ]
    anomalies = collect_anomalies(results)
    assert len(anomalies) == 2
    main = [a for a in anomalies if a["instance"] == ""][0]
    assert main["severity"] == "critical"


def test_healthy_excluded_and_unknown_included():
    results = [_r("cpu_usage", Severity.HEALTHY), _r("cpu_usage", Severity.UNKNOWN, item="k2")]
    assert len(collect_anomalies(results)) == 1
    assert collect_anomalies(results, include_unknown=False) == []


def test_nine_top_n_dimensions():
    assert len(TOP_N_DIMENSIONS) == 9
    assert set(TOP_N_DIMENSIONS) == {
        "host", "business_group", "template", "check_type",
        "severity", "category", "instance", "metric", "duration",
    }
    results = [
        _r("cpu_usage", Severity.CRITICAL, host="h1", business_group="核心"),
        _r("cpu_usage", Severity.WARNING, host="h1", item="k2", business_group="核心"),
        _r("disk_usage", Severity.ERROR, host="h2", business_group="边缘"),
    ]
    anomalies = collect_anomalies(results)
    host_rank = rank_top_n(anomalies, "host", top_n=5)
    assert host_rank[0] == {
        "name": "h1", "count": 2, "severity": {"critical": 1, "warning": 1},
        "dimension": "host", "dimension_label": "主机",
    }
    summary = build_anomaly_summary(results)
    assert summary["total"] == 3
    assert {c["key"] for c in summary["categories"]} == set(ANOMALY_CATEGORIES)
    assert set(summary["rankings"]) == set(TOP_N_DIMENSIONS)
