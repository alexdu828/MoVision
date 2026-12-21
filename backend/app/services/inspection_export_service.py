"""巡检任务明细导出：设备行 × 检查项两级表头 Excel。

一级表头按模板检查项合并；检查项下有多个实例/指标时，二级表头逐列展开。
值缺失的实例单元格输出 "—"，并在「指标配置」与「异常明细」辅助 Sheet 中保留
阈值/状态信息，便于筛选与复核。
"""

from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

SEVERITY_RANK = {"healthy": 0, "unknown": 1, "warning": 2, "error": 3, "critical": 4}
SEVERITY_SCORE = {"healthy": 100, "warning": 60, "error": 30, "critical": 0, "unknown": 50}
SEVERITY_LABELS = {
    "healthy": "健康",
    "warning": "告警",
    "error": "错误",
    "critical": "严重",
    "unknown": "未知",
}
SEVERITY_FILL = {
    "healthy": None,
    "warning": "FDF6DD",
    "error": "FFF1F1",
    "critical": "FFF1F1",
    "unknown": "F4F4F4",
}
SEVERITY_FONT = {
    "healthy": "0E6027",
    "warning": "8E6A00",
    "error": "DA1E28",
    "critical": "DA1E28",
    "unknown": "6F6F6F",
}
OP_MAP = {"gt": ">", "lt": "<", "gte": "≥", "lte": "≤", "eq": "=", "ne": "≠"}

HEADER_FILL = PatternFill("solid", fgColor="E0E0E0")
HEADER_FONT = Font(bold=True, color="161616")
HEADER_BORDER = Border(
    left=Side(style="thin", color="8D8D8D"),
    right=Side(style="thin", color="8D8D8D"),
    top=Side(style="thin", color="8D8D8D"),
    bottom=Side(style="thin", color="8D8D8D"),
)
DATA_BORDER = Border(
    left=Side(style="thin", color="D0D0D0"),
    right=Side(style="thin", color="D0D0D0"),
    top=Side(style="thin", color="D0D0D0"),
    bottom=Side(style="thin", color="D0D0D0"),
)
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)


@dataclass
class _MetricDef:
    key: str
    label: str


@dataclass
class _GroupDef:
    name: str
    order: int
    config: dict | None = None
    metric_keys: dict[str, None] = field(default_factory=dict)
    metrics: list[_MetricDef] = field(default_factory=list)


@dataclass
class _HostDef:
    key: str
    name: str
    ip: str
    results: list[Any] = field(default_factory=list)
    cells: dict[tuple[str, str], list[Any]] = field(default_factory=dict)
    score: float = 0.0


def _natural_key(text: str) -> tuple:
    parts = re.split(r"(\d+)", (text or "").lower())
    return tuple((0, int(p)) if p.isdigit() else (1, p) for p in parts if p != "")


def _safe_filename(value: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n]+', "_", value or "巡检任务")
    s = s.strip().strip("_")
    return s[:80] or "巡检任务"


def _severity(result: Any) -> str:
    raw = getattr(result, "severity", None)
    raw = getattr(raw, "value", raw)
    sev = str(raw or "unknown").lower()
    return sev if sev in SEVERITY_RANK else "unknown"


def _worst_severity(results: list[Any]) -> str:
    if not results:
        return "healthy"
    return max((_severity(r) for r in results), key=lambda s: SEVERITY_RANK.get(s, 0))


def _display_value(result: Any) -> str:
    value = str(getattr(result, "current_value", "") or "").strip()
    unit = str(getattr(result, "unit", "") or "").strip()
    if not value:
        return "—"
    return f"{value}{unit}" if unit and not value.endswith(unit) else value


def _threshold_text(threshold: str | None, config: dict | None) -> str:
    if threshold:
        return str(threshold)
    if not isinstance(config, dict):
        return ""
    op = OP_MAP.get(str(config.get("operator", "")), str(config.get("operator", "")))
    val = config.get("value")
    return f"{op} {val}".strip() if op and val is not None and val != "" else ""


def _resolve_base_instance(result: Any, configured_names: list[str]) -> tuple[str, str]:
    raw_name = (getattr(result, "check_name", "") or "").strip() or "未命名检查项"
    explicit = (getattr(result, "instance", "") or "").strip()
    for name in sorted(configured_names, key=len, reverse=True):
        if raw_name == name:
            return name, explicit
        prefix = f"{name} · "
        if raw_name.startswith(prefix):
            suffix = raw_name[len(prefix):].strip()
            return name, explicit or suffix
    if explicit and raw_name.endswith(f" · {explicit}"):
        base = raw_name[: -(len(explicit) + 3)].strip()
        return base or raw_name, explicit
    if " · " in raw_name:
        base, suffix = raw_name.split(" · ", 1)
        return base.strip() or raw_name, explicit or suffix.strip()
    return raw_name, explicit


def _build_groups_and_hosts(
    results: list[Any], template_checks: list[dict] | None
):
    checks = [
        c for c in (template_checks or [])
        if isinstance(c, dict)
        and c.get("enabled", True)
        and (c.get("name") or "").strip()
    ]
    configured_names: list[str] = []
    groups: dict[str, _GroupDef] = {}
    for idx, check in enumerate(checks):
        name = str(check.get("name") or "").strip()
        if name in groups:
            continue
        configured_names.append(name)
        groups[name] = _GroupDef(name=name, order=idx, config=check)

    hosts_map: dict[str, _HostDef] = {}
    for result in results:
        base, instance_key = _resolve_base_instance(result, configured_names)
        group = groups.get(base)
        if group is None:
            group = _GroupDef(name=base, order=len(checks) + len(groups))
            groups[base] = group
        group.metric_keys[instance_key] = None

        host_id = getattr(result, "host_id", None)
        host_key = str(host_id) if host_id is not None else (getattr(result, "host_name", None) or "未知设备")
        host = hosts_map.get(host_key)
        if host is None:
            host = _HostDef(
                key=host_key,
                name=getattr(result, "host_name", None) or "未知设备",
                ip=getattr(result, "host_ip", None) or "",
            )
            hosts_map[host_key] = host
        host.results.append(result)
        host.cells.setdefault((base, instance_key), []).append(result)
        if not host.ip and getattr(result, "host_ip", None):
            host.ip = result.host_ip

    ordered_groups: list[_GroupDef] = []
    for group in sorted(groups.values(), key=lambda g: (g.order, _natural_key(g.name))):
        keys = list(group.metric_keys.keys())
        if not keys:
            keys = [""]
        keys.sort(key=lambda k: (k == "", _natural_key(k)))
        multi = len(keys) > 1
        group.metrics = [
            _MetricDef(key=k, label=(k if k else ("未匹配" if multi else "")))
            for k in keys
        ]
        ordered_groups.append(group)

    hosts = sorted(hosts_map.values(), key=lambda h: (_natural_key(h.name), _natural_key(h.key), h.key))
    for host in hosts:
        total = len(host.results)
        if total:
            score_sum = sum(SEVERITY_SCORE[_severity(r)] for r in host.results)
            host.score = round(score_sum / total, 1)
        else:
            host.score = 0.0
    return ordered_groups, hosts


def _apply_header_style(cell) -> None:
    cell.fill = HEADER_FILL
    cell.font = HEADER_FONT
    cell.border = HEADER_BORDER
    cell.alignment = CENTER


def _style_data_cell(cell, severity: str | None, align=LEFT) -> None:
    cell.border = DATA_BORDER
    cell.alignment = align
    if severity is None:
        cell.font = Font(color="6F6F6F")
        return
    fill = SEVERITY_FILL.get(severity)
    if fill:
        cell.fill = PatternFill("solid", fgColor=fill)
    cell.font = Font(color=SEVERITY_FONT.get(severity, "161616"))


def _detail_comment(results: list[Any]) -> str:
    lines = []
    for r in results:
        instance = (getattr(r, "instance", "") or "").strip()
        name = getattr(r, "check_name", "") or ""
        if instance and not name.endswith(f" · {instance}"):
            name = f"{name} · {instance}" if name else instance
        lines.append(f"{name}: {_display_value(r)}（{SEVERITY_LABELS[_severity(r)]}）")
        warn = getattr(r, "warning_threshold", "") or ""
        err = getattr(r, "error_threshold", "") or ""
        if warn:
            lines.append(f"告警阈值: {warn}")
        if err:
            lines.append(f"严重阈值: {err}")
        if getattr(r, "has_anomaly", False):
            lines.append("趋势异常: 是")
        detail = getattr(r, "anomaly_detail", None)
        if detail:
            try:
                lines.append(f"异常详情: {json.dumps(detail, ensure_ascii=False)[:400]}")
            except (TypeError, ValueError):
                lines.append(f"异常详情: {str(detail)[:400]}")
    return "\n".join(lines)


def _write_detail_sheet(ws, groups: list[_GroupDef], hosts: list[_HostDef]) -> None:
    ws.title = "设备明细"

    fixed_headers = ["设备名称", "IP", "设备评分"]
    for col, label in enumerate(fixed_headers, 1):
        cell = ws.cell(1, col, label)
        _apply_header_style(cell)
        _apply_header_style(ws.cell(2, col))
        ws.merge_cells(start_row=1, start_column=col, end_row=2, end_column=col)

    col = 4
    group_starts: dict[str, int] = {}
    for group in groups:
        group_starts[group.name] = col
        width = len(group.metrics)
        single = width == 1
        if single:
            metric = group.metrics[0]
            label = group.name
            if metric.key:
                label = f"{group.name}\n{metric.label}"
            cell = ws.cell(1, col, label)
            _apply_header_style(cell)
            _apply_header_style(ws.cell(2, col))
            ws.merge_cells(start_row=1, start_column=col, end_row=2, end_column=col)
            ws.column_dimensions[get_column_letter(col)].width = max(13, min(26, len(label.split("\n")[0]) * 2 + 4))
        else:
            cell = ws.cell(1, col, group.name)
            _apply_header_style(cell)
            for offset in range(1, width):
                _apply_header_style(ws.cell(1, col + offset))
            ws.merge_cells(start_row=1, start_column=col, end_row=1, end_column=col + width - 1)
            for offset, metric in enumerate(group.metrics):
                sub_cell = ws.cell(2, col + offset, metric.label)
                _apply_header_style(sub_cell)
                ws.column_dimensions[get_column_letter(col + offset)].width = max(
                    12, min(26, len(metric.label) * 2 + 4)
                )
        col += width

    ws.row_dimensions[1].height = 26
    ws.row_dimensions[2].height = 24
    ws.column_dimensions["A"].width = 24
    ws.column_dimensions["B"].width = 16
    ws.column_dimensions["C"].width = 10
    ws.freeze_panes = "D3"

    for row_idx, host in enumerate(hosts, 3):
        host_cell = ws.cell(row_idx, 1, host.name)
        _style_data_cell(host_cell, None, LEFT)
        ip_cell = ws.cell(row_idx, 2, host.ip or "—")
        _style_data_cell(ip_cell, None, CENTER)
        score_sev = "healthy" if host.score >= 90 else "warning" if host.score >= 70 else "error"
        score_cell = ws.cell(row_idx, 3, host.score)
        _style_data_cell(score_cell, score_sev, CENTER)
        score_cell.font = Font(bold=True, color=SEVERITY_FONT[score_sev])

        for group in groups:
            start_col = group_starts[group.name]
            for offset, metric in enumerate(group.metrics):
                results = host.cells.get((group.name, metric.key), [])
                cell = ws.cell(row_idx, start_col + offset, None)
                if results:
                    severity = _worst_severity(results)
                    cell.value = "\n".join(_display_value(r) for r in results)
                    _style_data_cell(cell, severity, CENTER)
                    if severity != "healthy":
                        cell.comment = Comment(_detail_comment(results), "Patrol CI")
                else:
                    cell.value = "—"
                    _style_data_cell(cell, None, CENTER)


def _write_config_sheet(ws, groups: list[_GroupDef], hosts: list[_HostDef]) -> None:
    ws.title = "指标配置"
    headers = ["检查项", "指标/实例", "检查类型", "监控项 Key", "单位", "告警阈值", "严重阈值"]
    for col, label in enumerate(headers, 1):
        cell = ws.cell(1, col, label)
        _apply_header_style(cell)

    samples: dict[tuple[str, str], Any] = {}
    for host in hosts:
        for key, values in host.cells.items():
            if values and key not in samples:
                samples[key] = values[0]

    row = 2
    for group in groups:
        for metric in group.metrics:
            sample = samples.get((group.name, metric.key))
            config = group.config or {}
            check_type = getattr(sample, "check_type", "") or config.get("type", "") or ""
            item_key = getattr(sample, "item_key", "") or config.get("item_key", "") or ""
            unit = getattr(sample, "unit", "") or config.get("unit", "") or ""
            warn = _threshold_text(getattr(sample, "warning_threshold", "") if sample else "", config.get("warning"))
            err = _threshold_text(getattr(sample, "error_threshold", "") if sample else "", config.get("error"))
            label = metric.label or "—"
            values = [group.name, label, check_type, item_key, unit, warn, err]
            for col, value in enumerate(values, 1):
                cell = ws.cell(row, col, value)
                cell.border = DATA_BORDER
                cell.alignment = LEFT if col in (1, 2, 4) else CENTER
            row += 1

    widths = [24, 18, 16, 44, 10, 14, 14]
    for idx, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(idx)].width = width
    ws.freeze_panes = "A2"
    if row > 2:
        ws.auto_filter.ref = f"A1:G{row - 1}"


def _write_anomaly_sheet(ws, groups: list[_GroupDef], hosts: list[_HostDef], results: list[Any]) -> None:
    ws.title = "异常明细"
    headers = [
        "设备名称", "IP", "检查项", "实例/指标", "当前值", "单位",
        "状态", "告警阈值", "严重阈值", "异常说明",
    ]
    for col, label in enumerate(headers, 1):
        cell = ws.cell(1, col, label)
        _apply_header_style(cell)

    group_order = {g.name: g.order for g in groups}
    configured_names = [g.name for g in groups]

    rows = []
    for r in results:
        sev = _severity(r)
        if sev == "healthy":
            continue
        base, instance_key = _resolve_base_instance(r, configured_names)
        detail = getattr(r, "anomaly_detail", None)
        detail_text = ""
        if detail:
            try:
                detail_text = json.dumps(detail, ensure_ascii=False)
            except (TypeError, ValueError):
                detail_text = str(detail)
        rows.append((
            -SEVERITY_RANK.get(sev, 0),
            _natural_key(getattr(r, "host_name", "") or ""),
            group_order.get(base, 999),
            _natural_key(instance_key),
            sev,
            getattr(r, "host_name", "") or "未知设备",
            getattr(r, "host_ip", "") or "",
            base,
            instance_key or "—",
            getattr(r, "current_value", "") or "",
            getattr(r, "unit", "") or "",
            SEVERITY_LABELS.get(sev, sev),
            getattr(r, "warning_threshold", "") or "",
            getattr(r, "error_threshold", "") or "",
            detail_text,
        ))
    rows.sort(key=lambda x: x[:4])

    for row_idx, item in enumerate(rows, 2):
        sev_key = item[4]
        values = list(item[5:])
        for col, value in enumerate(values, 1):
            cell = ws.cell(row_idx, col, value)
            _style_data_cell(cell, sev_key if col in (5, 6, 7) else None, LEFT if col in (3, 4, 10) else CENTER)

    widths = [24, 16, 18, 16, 16, 8, 10, 14, 14, 36]
    for idx, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(idx)].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:J{len(rows) + 1}"


def build_inspection_workbook(
    task: Any,
    results: list[Any],
    template_checks: list[dict] | None = None,
) -> bytes:
    """生成巡检明细 Excel：设备行 × 检查项（多实例二级表头）。"""
    groups, hosts = _build_groups_and_hosts(results, template_checks)

    wb = Workbook()
    ws_detail = wb.active
    _write_detail_sheet(ws_detail, groups, hosts)
    _write_config_sheet(wb.create_sheet(), groups, hosts)
    _write_anomaly_sheet(wb.create_sheet(), groups, hosts, results)

    wb.properties.title = f"巡检明细 - {getattr(task, 'template_name', '') or '巡检任务'}"
    wb.properties.creator = "Patrol CI"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def inspection_export_filename(task: Any) -> str:
    # 巡检预览任务沿用 trigger_type="test"，文件名按预览场景区分。
    prefix = "巡检预览明细" if (getattr(task, "trigger_type", None) or "") == "test" else "巡检明细"
    name = _safe_filename(getattr(task, "template_name", None) or "巡检任务")
    dt = (
        getattr(task, "started_at", None)
        or getattr(task, "finished_at", None)
        or getattr(task, "created_at", None)
        or datetime.now()
    )
    return f"{prefix}_{name}_{dt.strftime('%Y%m%d_%H%M%S')}.xlsx"
