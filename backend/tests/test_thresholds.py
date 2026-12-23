"""thresholds.get_health_score_level 单元测试（统一 80/60 口径：正常/告警/严重）。"""

from app.services.thresholds import get_health_score_level, SCORE_LEVELS


def test_get_health_score_level_bands():
    assert get_health_score_level(95) == "正常"
    assert get_health_score_level(80) == "正常"
    assert get_health_score_level(79.9) == "告警"
    assert get_health_score_level(60) == "告警"
    assert get_health_score_level(59.9) == "严重"
    assert get_health_score_level(0) == "严重"


def test_get_health_score_level_robust_to_invalid():
    # None / 负数 / 非数值 均不抛异常，统一降级为 "严重"
    assert get_health_score_level(None) == "严重"
    assert get_health_score_level(-5) == "严重"
    assert get_health_score_level("bad") == "严重"
    assert get_health_score_level(None) != "正常"


def test_score_levels_constant():
    # 与 report_style / Dashboard 的全站口径一致：正常 ≥80 / 告警 ≥60 / 严重 <60
    assert SCORE_LEVELS == [(80, "正常"), (60, "告警")]
