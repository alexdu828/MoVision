"""thresholds.get_health_score_level 单元测试（统一 85/60 口径：健康/关注/异常）。"""

from app.services.thresholds import get_health_score_level, SCORE_LEVELS


def test_get_health_score_level_bands():
    assert get_health_score_level(95) == "健康"
    assert get_health_score_level(85) == "健康"
    assert get_health_score_level(84) == "关注"
    assert get_health_score_level(60) == "关注"
    assert get_health_score_level(59) == "异常"
    assert get_health_score_level(0) == "异常"


def test_get_health_score_level_robust_to_invalid():
    # None / 负数 / 非数值 均不抛异常，统一降级为 "异常"
    assert get_health_score_level(None) == "异常"
    assert get_health_score_level(-5) == "异常"
    assert get_health_score_level("bad") == "异常"
    assert get_health_score_level(None) != "健康"


def test_score_levels_constant():
    # 与 report_style / Dashboard 的全站口径一致：健康 ≥85 / 关注 ≥60 / 异常 <60
    assert SCORE_LEVELS == [(85, "健康"), (60, "关注")]
