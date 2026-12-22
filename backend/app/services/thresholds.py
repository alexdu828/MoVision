"""健康分阈值与级别映射 — score→label 的唯一来源。

与 ``health_scorer.SEVERITY_SCORE``（severity→score）维度不同，二者并存不合并。
router 层（如 get_health_score）必须引用本模块，禁止再硬编码 80/60 之外的边界。

统一口径：全站（报告邮件 report_style、Dashboard、API level）一律
健康 ≥85 / 关注 ≥60 / 异常 <60。
"""

from typing import List, Tuple, Union

from app.config import settings

# (阈值下限, 级别标签)，按阈值从大到小排列（A3：默认 85/60，环境变量可配）
SCORE_LEVELS: List[Tuple[int, str]] = [
    (settings.SCORE_OK_THRESHOLD, "健康"),
    (settings.SCORE_WARN_THRESHOLD, "关注"),
]


def score_thresholds() -> Tuple[int, int]:
    """返回 (健康下限, 关注下限)。"""
    return settings.SCORE_OK_THRESHOLD, settings.SCORE_WARN_THRESHOLD


def format_result_threshold(warning: str | None, error: str | None,
                            unit: str | None = "", severity: str = "") -> str:
    """格式化检查结果的判定阈值（当前值对比口径）；缺失返回 '—'。"""
    sev = str(severity or "").lower()
    if sev == "warning":
        raw = warning or error
    else:
        raw = error or warning
    text = str(raw or "").strip()
    if not text:
        return "—"
    u = str(unit or "").strip()
    return f"{text}{u}" if u and not text.endswith(u) else text


def get_health_score_level(score: Union[int, float, None]) -> str:
    """根据综合健康分返回级别标签。

    - score >= 健康下限（默认 85）→ 健康
    - score >= 关注下限（默认 60）→ 关注
    - 其它（含 None / 负数）→ 异常

    对 None 或负数不做异常抛出，统一降级为 "异常"，保证调用方健壮。
    """
    if score is None or not isinstance(score, (int, float)) or score < 0:
        return "异常"
    ok, warn = score_thresholds()
    if score >= ok:
        return "健康"
    if score >= warn:
        return "关注"
    return "异常"
