"""健康分阈值与级别映射 — score→label 的唯一来源。

与 ``health_scorer.SEVERITY_SCORE``（severity→score）维度不同，二者并存不合并。
router 层（如 get_health_score）必须引用本模块，禁止再硬编码 90/70/60。
"""

from typing import List, Tuple, Union

# (阈值下限, 级别标签)，按阈值从大到小排列
SCORE_LEVELS: List[Tuple[int, str]] = [
    (90, "健康"),
    (70, "亚健康"),
    (60, "告警"),
]


def get_health_score_level(score: Union[int, float, None]) -> str:
    """根据综合健康分返回级别标签。

    - score >= 90 → 健康
    - score >= 70 → 亚健康
    - score >= 60 → 告警
    - 其它（含 None / 负数 / 0~59）→ 严重

    对 None 或负数不做异常抛出，统一降级为 "严重"，保证调用方健壮。
    """
    if score is None or not isinstance(score, (int, float)) or score < 0:
        return "严重"
    if score >= 90:
        return "健康"
    if score >= 70:
        return "亚健康"
    if score >= 60:
        return "告警"
    return "严重"
