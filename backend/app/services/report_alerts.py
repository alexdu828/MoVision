"""报告公共逻辑：告警聚合、MTTR 与风险标签（无 HTML/Session 依赖）。"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.models.models import Severity


def host_score_hex(score: float) -> str:
    from app.services.thresholds import score_thresholds
    ok, warn = score_thresholds()
    return "#24a148" if score >= ok else "#161616" if score >= warn else "#da1e28"


# AI 风险等级 → 中文（AI 独立业务风险判断，不复用巡检 severity 标签）
RISK_LEVEL_LABELS = {"low": "低", "medium": "中", "high": "高", "critical": "严重"}


@dataclass
class ReportAlertEntry:
    """报告告警条目（含持续时间 / 解决时间，报告生成时现算，不新增数据字段）"""
    host_name: str
    check_name: str
    severity: str
    current_value: str
    unit: str
    triggered_at: datetime | None
    resolved_at: datetime | None
    is_resolved: bool
    duration_hours: float
    result_id: int = 0  # 触发该告警的原始巡检结果 id（用于同源关联 AI 建议）


def compute_report_alerts(results: list, generation_time: datetime) -> tuple[list[ReportAlertEntry], Any]:
    """计算报告告警条目列表与 MTTR（报告生成时现算，不新增数据字段）。

    计算口径（已拍板）：
    - 按 (host_name, check_name) 分组，组内按 checked_at 升序；
    - 每组首个「非健康」(warning/error/critical) 结果的 checked_at 记为 triggered_at；
      其后首个「健康」(healthy) 结果的 checked_at 记为 resolved_at（窗末仍未健康则
      resolved_at=None）；
    - is_resolved = resolved_at is not None；
    - duration_hours = round(((resolved_at or generation_time) - triggered_at)/3600, 1)；
    - 仅输出出现过非健康的条目；
    - mttr = 已解决条目 duration_hours 的均值（保留 1 位小数），无已解决项则为 "—"。
    单次巡检报告场景下，每条即一个检查点，triggered_at=checked_at、resolved_at=None、
    MTTR="—"（仅展示当前非健康项，持续时间=generation_time−triggered_at）。
    """
    unhealthy = {"warning", "error", "critical"}
    groups: dict = defaultdict(list)
    for r in results:
        groups[(r.host_name, r.check_name)].append(r)

    entries: list = []
    durations: list = []
    for (_host, _check), items in groups.items():
        items.sort(key=lambda x: (x.checked_at or datetime.min))
        triggered_at = None
        trigger_sev = None
        trigger_val = ""
        trigger_unit = ""
        trigger_result_id = None
        resolved_at = None
        for r in items:
            # 归一化 severity：本环境 str(枚举) 返回 'Severity.WARNING' 而非 'warning'，
            # 故必须取 .value 才能命中 {"warning","error","critical"} 集合判断。
            sev = r.severity.value if isinstance(r.severity, Severity) else str(r.severity)
            if triggered_at is None:
                if sev in unhealthy:
                    triggered_at = r.checked_at
                    trigger_sev = sev
                    trigger_val = r.current_value or ""
                    trigger_unit = r.unit or ""
                    trigger_result_id = r.id
            elif resolved_at is None and sev == "healthy":
                resolved_at = r.checked_at
                break
        if triggered_at is None:
            continue  # 该组从未非健康，不计入告警列表
        is_resolved = resolved_at is not None
        end = resolved_at or generation_time
        duration_hours = round((end - triggered_at).total_seconds() / 3600, 1)
        if is_resolved:
            durations.append(duration_hours)
        entries.append(ReportAlertEntry(
            host_name=_host,
            check_name=_check,
            severity=trigger_sev or "unknown",
            current_value=trigger_val,
            unit=trigger_unit,
            triggered_at=triggered_at,
            resolved_at=resolved_at,
            is_resolved=is_resolved,
            duration_hours=duration_hours,
            result_id=trigger_result_id or 0,
        ))

    sev_rank = {"critical": 0, "error": 1, "warning": 2}
    entries.sort(key=lambda e: (sev_rank.get(e.severity, 3), e.host_name))

    mttr = round(sum(durations) / len(durations), 1) if durations else "—"
    return entries, mttr
