"""五维健康评分、扣分规则与强制降级单元测试。"""

from types import SimpleNamespace

from app.models.models import Severity
from app.services.health_scorer import HealthScorer, dimension_for


def _r(check_type, severity=Severity.HEALTHY, host="h1", host_id=1):
    return SimpleNamespace(
        check_type=check_type, severity=severity, host_name=host, host_id=host_id,
        dimension=None, deduction=None,
    )


def _full_healthy():
    return [
        _r("ping_loss"),
        _r("cpu_usage"),
        _r("disk_usage"),
        _r("raid_status"),
        _r("alert_status"),
    ]


def test_default_weights_and_healthy_score():
    res = HealthScorer().calculate(_full_healthy())
    assert res["overall_score"] == 100.0
    assert res["level"] == "正常"
    assert res["coverage"]["covered_dimensions"] == 5
    assert set(res["dimension_scores"]) == {
        "availability", "performance", "capacity", "hardware", "alert",
    }


def test_deductions_and_weighting():
    res = HealthScorer().calculate([
        _r("ping_loss", Severity.WARNING),       # 可用性 -10 → 90 ×30
        _r("cpu_usage", Severity.ERROR),         # 性能 -25 → 75 ×20
        _r("disk_usage"),                         # 容量 100 ×20
        _r("raid_status"),                        # 硬件 100 ×20
        _r("alert_status"),                       # 告警 100 ×10
    ])
    # (90*30 + 75*20 + 100*20 + 100*20 + 100*10) / 100 = 92.0
    assert res["overall_score"] == 92.0
    assert res["dimension_scores"]["availability"]["deduction_total"] == 10
    assert res["dimension_scores"]["performance"]["deduction_total"] == 25


def test_missing_dimension_counts_zero_and_marks_uncovered():
    res = HealthScorer().calculate([_r("cpu_usage")])
    assert res["dimension_scores"]["performance"]["score"] == 100
    assert res["dimension_scores"]["availability"]["covered"] is False
    assert res["overall_score"] == 20.0
    assert res["coverage"]["covered_dimensions"] == 1


def test_custom_deductions():
    cfg = {"deductions": {"warning": 30}}
    res = HealthScorer(cfg).calculate(_full_healthy()[:-2] + [_r("raid_status", Severity.WARNING), _r("alert_status")])
    assert res["dimension_scores"]["hardware"]["deduction_total"] == 30


def test_forced_downgrade_rules():
    cases = [
        ("alert_status", Severity.CRITICAL, "一级告警未恢复"),
        ("raid_status", Severity.ERROR, "硬件异常"),
        ("replication_status", Severity.CRITICAL, "数据冗余丧失"),
        ("ping_loss", Severity.CRITICAL, "对象不可达"),
    ]
    for ctype, sev, reason in cases:
        res = HealthScorer().calculate([_r(ctype, sev)] + _full_healthy())
        assert res["forced_downgrade"] is True
        assert reason in res["forced_downgrade_reasons"]
        assert res["overall_score"] <= 59.0
        assert res["level"] == "严重"


def test_result_dimension_and_deduction_trace():
    items = [_r("raid_status", Severity.ERROR)]
    res = HealthScorer().calculate(items)
    assert res["dimension_scores"]["hardware"]["total_checks"] == 1
    assert items[0].dimension == "hardware"
    assert items[0].deduction == 25


def test_legacy_three_dimension_config_maps():
    cfg = {"dimensions": {
        "infra": {"weight": 40}, "service": {"weight": 40}, "capacity": {"weight": 20},
    }}
    res = HealthScorer(cfg).calculate([_r("ping_loss")])
    # 旧 service→availability(40)，其余缺失按 0 计 → 40 分
    assert res["dimension_scores"]["availability"]["weight"] == 40
    assert res["overall_score"] == 40.0


def test_unknown_check_type_maps_to_performance():
    assert dimension_for("new_custom_type") == "performance"
