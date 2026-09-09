"""健康分阈值与级别映射 — score→label 的唯一来源。

与 ``health_scorer.SEVERITY_SCORE``（severity→score）维度不同，二者并存不合并。
router 层（如 get_health_score）必须引用本模块，禁止再硬编码 80/60 之外的边界。

v1.9.1 统一口径：全站（报告邮件 report_style、Dashboard、API level）一律
正常 ≥80 / 告警 ≥60 / 严重 <60，删除历史遗留的 90/70/60「亚健康」双轨。
"""

from typing import List, Tuple, Union

# (阈值下限, 级别标签)，按阈值从大到小排列
SCORE_LEVELS: List[Tuple[int, str]] = [
    (80, "正常"),
    (60, "告警"),
]


def get_health_score_level(score: Union[int, float, None]) -> str:
    """根据综合健康分返回级别标签。

    - score >= 80 → 正常
    - score >= 60 → 告警
    - 其它（含 None / 负数 / 0~59）→ 严重

    对 None 或负数不做异常抛出，统一降级为 "严重"，保证调用方健壮。
    """
    if score is None or not isinstance(score, (int, float)) or score < 0:
        return "严重"
    if score >= 80:
        return "正常"
    if score >= 60:
        return "告警"
    return "严重"
