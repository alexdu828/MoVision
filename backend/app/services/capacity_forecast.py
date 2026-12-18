"""容量预测 — 磁盘/内存使用率按近期增速外推耗尽倒计时。

定位：核心设备巡检的前瞻预警（「db-01 磁盘预计 14 天后满」），
数据源为 Zabbix trend.get 小时聚合（value_avg），与趋势分析同取数通道。

算法与置信门槛（保守，宁可不报不误报）：
- 按自然日聚合日均值（小时聚合抹平日内波动），最近 N 天（默认 7）线性回归；
- 斜率 ≤ 0（下降/平稳）→ 不预测（容量在改善或稳定，无耗尽风险）；
- 拟合优度 R² < 0.6 → 不预测（波动大，线性外推不可信）；
- 数据点 < 4 天 → 不预测（样本不足）；
- 当前值已 ≥ 100 → days_left=0（已满）；
- 预测超过 horizon（默认 90 天）→ 不输出（远期外推误差大，无行动价值）。

pfree 类监控项（剩余%）在传入前已由 normalize_value 归一为使用率%，
本模块只处理「使用率%」语义（0-100，越高越危险）。
"""

from dataclasses import dataclass, asdict
from datetime import datetime, date
from typing import Optional


# 适用类型：使用率%语义的容量指标（memory_available 是绝对值，不适用）
CAPACITY_TYPES = {"disk_usage", "memory_usage"}

MIN_DAYS = 4          # 最少日均点数
MIN_R2 = 0.6          # 拟合优度门槛
HORIZON_DAYS = 90     # 预测上限（超过不输出）
FULL_THRESHOLD = 100.0


@dataclass
class CapacityForecast:
    """单项容量预测结果（落 InspectionResult.detail.capacity_forecast）。"""
    current: float            # 当前使用率%
    slope_per_day: float      # 日均增速（百分点/天）
    r2: float                 # 拟合优度
    days_left: Optional[int]  # 距 100% 天数（None=不可预测/超 horizon）
    exhaust_date: Optional[str]  # 预计耗尽日期 YYYY-MM-DD
    data_days: int            # 参与拟合的日均点数
    level: str                # critical ≤7天 / warning ≤30天 / notice ≤90天 / ok

    def to_dict(self) -> dict:
        return asdict(self)


def _daily_means(points: list[dict]) -> list[tuple[date, float]]:
    """trend 小时点 → 日均值序列（按自然日分组取均值，日期升序）。

    points: [{clock, value_avg, ...}]；value_avg 缺失/非法的点丢弃。
    """
    by_day: dict[date, list[float]] = {}
    for p in points or []:
        try:
            ts = int(float(p.get("clock", 0)))
            v = float(p.get("value_avg"))
        except (TypeError, ValueError):
            continue
        d = datetime.fromtimestamp(ts).date()
        by_day.setdefault(d, []).append(v)
    return [(d, sum(vs) / len(vs)) for d, vs in sorted(by_day.items())]


def _linear_fit(ys: list[float]) -> tuple[float, float]:
    """最小二乘线性回归（x=0..n-1 天序号），返回 (slope, r2)。"""
    n = len(ys)
    xs = list(range(n))
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    if sxx == 0:
        return 0.0, 0.0
    slope = sxy / sxx
    intercept = my - slope * mx
    ss_res = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys))
    ss_tot = sum((y - my) ** 2 for y in ys)
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else (1.0 if ss_res == 0 else 0.0)
    return slope, r2


def forecast_capacity(points: list[dict], current: Optional[float],
                      now: Optional[datetime] = None) -> Optional[CapacityForecast]:
    """对单个容量监控项做耗尽预测。不满足置信门槛返回 None（不报）。

    points: trend.get 原始小时点；current: 当前使用率%（已归一）。
    """
    if current is None:
        return None
    daily = _daily_means(points)
    if len(daily) < MIN_DAYS:
        return None
    # 取最近 N 天（BASELINE_DAYS 同窗口由调用方取数控制，这里全量拟合）
    ys = [v for _, v in daily]
    slope, r2 = _linear_fit(ys)
    if slope <= 0 or r2 < MIN_R2:
        return None

    now = now or datetime.now()
    if current >= FULL_THRESHOLD:
        return CapacityForecast(
            current=round(current, 1), slope_per_day=round(slope, 2),
            r2=round(r2, 3), days_left=0,
            exhaust_date=now.strftime("%Y-%m-%d"),
            data_days=len(daily), level="critical",
        )

    days = (FULL_THRESHOLD - current) / slope
    if days > HORIZON_DAYS:
        return None
    days_left = int(days)
    exhaust = datetime.fromtimestamp(now.timestamp() + days * 86400)
    level = "critical" if days_left <= 7 else "warning" if days_left <= 30 else "notice"
    return CapacityForecast(
        current=round(current, 1), slope_per_day=round(slope, 2),
        r2=round(r2, 3), days_left=days_left,
        exhaust_date=exhaust.strftime("%Y-%m-%d"),
        data_days=len(daily), level=level,
    )


def forecast_from_results(results: list) -> list[dict]:
    """从已落库的巡检结果提取容量预测（报告渲染用，不重新取数）。

    返回 [{host, check, instance, current, days_left, exhaust_date, slope, level}]，
    按 days_left 升序（最紧迫在前）；无预测项返回空。

    同一监控项（主机 + 检查项 + 实例）在周/月窗口内会有多条历史结果，
    只保留最近一次结果的预测，避免同一容量风险在报告和 AI 输入中重复出现。
    """
    latest: dict[tuple, tuple[tuple, dict]] = {}
    for r in results:
        ctype = getattr(r, "check_type", "")
        if ctype not in CAPACITY_TYPES:
            continue
        detail = getattr(r, "detail", None) or {}
        fc = detail.get("capacity_forecast") if isinstance(detail, dict) else None
        if not fc or fc.get("days_left") is None:
            continue
        host = getattr(r, "host_name", "") or ""
        check = getattr(r, "check_name", "") or ""
        instance = getattr(r, "instance", None) or ""
        checked_at = getattr(r, "checked_at", None)
        try:
            ts = checked_at.timestamp() if isinstance(checked_at, datetime) else -1.0
        except (TypeError, ValueError, OSError):
            ts = -1.0
        try:
            rid = int(getattr(r, "id", None) or 0)
        except (TypeError, ValueError):
            rid = 0
        rank = (ts, rid)
        key = (host, check, instance)
        prev = latest.get(key)
        if prev is not None and prev[0] > rank:
            continue
        latest[key] = (rank, {
            "host": host,
            "check": check,
            "instance": instance,
            "current": fc.get("current"),
            "days_left": fc.get("days_left"),
            "exhaust_date": fc.get("exhaust_date"),
            "slope": fc.get("slope_per_day"),
            "level": fc.get("level", "notice"),
        })
    out = [item for _rank, item in latest.values()]
    out.sort(key=lambda x: (x["days_left"], x["host"]))
    return out