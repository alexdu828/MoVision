"""thresholds.get_health_score_level 单元测试。"""

from app.services.thresholds import get_health_score_level, SCORE_LEVELS


def test_get_health_score_level_bands():
    assert get_health_score_level(95) == "健康"
    assert get_health_score_level(90) == "健康"
    assert get_health_score_level(89) == "亚健康"
    assert get_health_score_level(70) == "亚健康"
    assert get_health_score_level(69) == "告警"
    assert get_health_score_level(60) == "告警"
    assert get_health_score_level(59) == "严重"
    assert get_health_score_level(0) == "严重"


def test_get_health_score_level_robust_to_invalid():
    # None / 负数 / 非数值 均不抛异常，统一降级为 "严重"
    assert get_health_score_level(None) == "严重"
    assert get_health_score_level(-5) == "严重"
    assert get_health_score_level("bad") == "严重"
    assert get_health_score_level(None) != "健康"


def test_score_levels_constant():
    assert SCORE_LEVELS == [(90, "健康"), (70, "亚健康"), (60, "告警")]
