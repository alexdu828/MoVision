"""任务报告明细 Excel：一份合并工作簿，供日报邮件附件与报告详情页按需导出复用。

工作簿 Sheet（主明细统一为设备行 × 指标列矩阵）：
- 摘要：任务/周期/生成时间/KPI + 各模板（或业务链节点）概览
- 全量明细（模板报告）：全部检查结果矩阵
- 评分明细 / 非评分明细（业务链报告）：按节点是否参与服务分拆分
- 异常明细：告警/错误/严重/未知项矩阵（业务链仅取参与评分节点）
- 覆盖与未知：模板/节点覆盖、检查项覆盖、未知/缺失监控项

明细从报告快照中的 task_id（业务链为 detail_task_id）回查 InspectionResult，
历史报告不依赖重新访问 Zabbix，保证与报告生成时数据一致。
"""

from __future__ import annotations

import io
import json
import re
from datetime import date, datetime
from typing import Any

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill

from app.models.models import (
    DigestReport, InspectionResult, InspectionTask, InspectionTemplate, ReportPlan,
)
from app.services.biz_propagation import aggregate_worst, node_participates_in_score
from app.services.digest_service import report_end_date
from app.services.product_info import (
    PRODUCT_DESCRIPTION, get_product_name, get_product_version,
)
from app.services.inspection_export_service import (
    CENTER, DATA_BORDER, LEFT, SEVERITY_FILL, SEVERITY_FONT, SEVERITY_LABELS,
    SEVERITY_RANK, _apply_header_style, _display_value, _natural_key,
    _resolve_base_instance, _safe_filename, _severity,
)

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SHEET_SUMMARY = "摘要"
SHEET_ANOMALY = "异常明细"
SHEET_DETAIL = "全量明细"
SHEET_SCORE_DETAIL = "评分明细"
SHEET_UNSCORED_DETAIL = "非评分明细"
SHEET_COVERAGE = "覆盖与未知"

_PERIOD_LABELS = {"daily": "日报", "weekly": "周报", "monthly": "月报"}
_STATUS_LABELS = {
    "healthy": "健康", "warning": "告警", "error": "错误",
    "critical": "严重", "unknown": "未知",
}
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_ILLEGAL_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class DetailExportUnavailable(Exception):
    """报告没有可导出的巡检结果数据（如旧报告/空报告）。"""


def _safe_cell_value(value: Any) -> Any:
    """防止文本被 Excel 解释为公式，并清理 XML 非法控制字符。"""
    if isinstance(value, str):
        value = _ILLEGAL_XML.sub("", value)
        if value.startswith(_FORMULA_PREFIXES):
            return "'" + value
    return value


def _set_cell(cell, value: Any, *, severity: str | None = None,
              align=CENTER, bold: bool = False) -> None:
    cell.value = _safe_cell_value(value)
    cell.border = DATA_BORDER
    cell.alignment = align
    if severity is not None:
        fill = SEVERITY_FILL.get(severity)
        if fill:
            cell.fill = PatternFill("solid", fgColor=fill)
        cell.font = Font(color=SEVERITY_FONT.get(severity, "161616"), bold=bold)
    elif bold:
        cell.font = Font(bold=True, color="161616")


def _write_header_row(ws, row_idx: int, headers: list[str]) -> None:
    for col, label in enumerate(headers, 1):
        cell = ws.cell(row_idx, col)
        cell.value = _safe_cell_value(label)
        _apply_header_style(cell)


def _set_widths(ws, widths: list[int]) -> None:
    from openpyxl.utils import get_column_letter
    for idx, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(idx)].width = width


def _fmt_dt(value: Any, pattern: str = "%Y-%m-%d %H:%M") -> str:
    if isinstance(value, (datetime, date)):
        return value.strftime(pattern)
    return str(value or "")


def _write_product_footer(ws, row_idx: int, end_col: int,
                          system_title: str | None = None) -> None:
    """摘要页底部产品信息：名称/版本/说明。"""
    name = (system_title or "").strip() or get_product_name()
    row_idx += 1
    ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=end_col)
    brand = ws.cell(row_idx, 1, f"{name}  v{get_product_version()}")
    brand.font = Font(bold=True, size=10, color="161616")
    brand.alignment = Alignment(horizontal="left", vertical="center")
    row_idx += 1
    ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=end_col)
    desc = ws.cell(row_idx, 1, PRODUCT_DESCRIPTION)
    desc.font = Font(size=9, color="525252")
    desc.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)


def _window_text(digest: DigestReport) -> str:
    if digest.date_start and digest.date_end:
        return (f"{_fmt_dt(digest.date_start)} ~ "
                f"{_fmt_dt(digest.date_end)}")
    return ""


def _is_chain_digest(digest: DigestReport, plan: ReportPlan | None,
                     rows: list[dict]) -> bool:
    if plan is not None and digest.plan_id:
        return (plan.target_type or "templates") == "chain"
    first = rows[0] if rows else None
    return bool(first and "node_id" in first and "template_name" not in first)


def _chain_task_id(db, digest: DigestReport) -> int | None:
    if digest.detail_task_id:
        return int(digest.detail_task_id)
    if not digest.plan_id:
        return None
    q = db.query(InspectionTask).filter(
        InspectionTask.plan_id == digest.plan_id,
        InspectionTask.scope == "business",
    )
    if digest.date_start and digest.date_end:
        window_task = (
            q.filter(InspectionTask.started_at >= digest.date_start,
                     InspectionTask.started_at < digest.date_end)
            .order_by(InspectionTask.id.desc())
            .first()
        )
        if window_task is not None:
            return int(window_task.id)
    # 兼容历史上未存 detail_task_id、或执行跨窗口边界的报告
    fallback = q.order_by(InspectionTask.id.desc()).first()
    return int(fallback.id) if fallback is not None else None


def _load_export_data(db, digest: DigestReport) -> dict:
    rows = [
        r for r in (digest.trend_json or [])
        if isinstance(r, dict)
    ] if isinstance(digest.trend_json, list) else []
    plan = (
        db.query(ReportPlan).filter(ReportPlan.id == digest.plan_id).first()
        if digest.plan_id else None
    )
    is_chain = _is_chain_digest(digest, plan, rows)

    task_ids: list[int] = []
    if is_chain:
        task_id = _chain_task_id(db, digest)
        if task_id is not None:
            task_ids = [task_id]
    else:
        seen: set[int] = set()
        for row in rows:
            raw = row.get("task_id")
            try:
                tid = int(raw)
            except (TypeError, ValueError):
                continue
            if tid not in seen:
                seen.add(tid)
                task_ids.append(tid)

    tasks = (
        db.query(InspectionTask)
        .filter(InspectionTask.id.in_(task_ids))
        .all()
        if task_ids else []
    )
    task_map = {int(t.id): t for t in tasks}
    results = (
        db.query(InspectionResult)
        .filter(InspectionResult.task_id.in_(task_ids))
        .order_by(InspectionResult.task_id.asc(), InspectionResult.id.asc())
        .all()
        if task_ids else []
    )

    missing: list[str] = []
    if not is_chain and plan is not None:
        covered = {
            int(r["template_id"]) for r in rows
            if r.get("template_id") is not None
        }
        missing_ids = [
            int(tid) for tid in (plan.template_ids or [])
            if isinstance(tid, int) and tid not in covered
        ]
        if missing_ids:
            names = {
                int(t.id): t.name for t in db.query(InspectionTemplate)
                .filter(InspectionTemplate.id.in_(missing_ids)).all()
            }
            missing = [names.get(tid, f"模板#{tid}") for tid in missing_ids]

    return {
        "rows": rows, "plan": plan, "is_chain": is_chain,
        "task_ids": task_ids, "task_map": task_map,
        "results": results, "missing": missing,
    }


def _object_name_for(result: Any, *, is_chain: bool, row_by_task: dict[int, dict],
                     node_names: dict[int, str], task_map: dict[int, Any]) -> str:
    tid = getattr(result, "task_id", None)
    if is_chain:
        node_id = getattr(result, "node_id", None)
        if node_id is not None:
            name = node_names.get(int(node_id))
            if name:
                return name
        task = task_map.get(int(tid)) if tid is not None else None
        return getattr(task, "template_name", "") or "业务链"
    row = row_by_task.get(int(tid)) if tid is not None else None
    if row and row.get("template_name"):
        return str(row["template_name"])
    task = task_map.get(int(tid)) if tid is not None else None
    return getattr(task, "template_name", "") or "未知模板"


def _anomaly_text(result: Any) -> str:
    detail = getattr(result, "anomaly_detail", None)
    if not detail:
        return ""
    if isinstance(detail, str):
        return detail
    try:
        return json.dumps(detail, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(detail)


def _write_summary_sheet(ws, digest: DigestReport, data: dict,
                         system_title: str | None = None) -> None:
    ws.title = SHEET_SUMMARY
    plan = data["plan"]
    is_chain = data["is_chain"]
    rows = data["rows"]
    missing = data["missing"]
    results = data["results"]
    task_map = data["task_map"]
    label = _PERIOD_LABELS.get(digest.period_type, digest.period_type or "")

    task_name = (plan.name if plan is not None else (digest.plan_name or "任务报告"))
    if is_chain:
        chain_task = next(iter(task_map.values()), None)
        chain_name = getattr(chain_task, "template_name", "") or ""
        node_count = len(rows)
        if not rows:
            raw_snapshot = digest.category_json if isinstance(digest.category_json, dict) else {}
            snapshot = raw_snapshot.get("chain_snapshot")
            if not isinstance(snapshot, dict):
                snapshot = raw_snapshot
            snap_count = snapshot.get("node_count")
            if isinstance(snap_count, int) and snap_count >= 0:
                node_count = snap_count
            elif digest.total_reports:
                node_count = digest.total_reports
        prepared = data.get("_prepared") or []
        scored_prepared = [p for p in prepared if p.get("score_participates", True)]
        scored_nodes = [r for r in rows if node_participates_in_score(r)]
        score_check_count = sum(int(r.get("score_checks") or 0) for r in scored_nodes)
        if rows and not any("score_checks" in r for r in rows):
            score_check_count = len(scored_prepared)
        meta = [
            ("任务名称", task_name),
            ("巡检对象", f"业务链 · {chain_name}" if chain_name else "业务链"),
            ("报告类型", f"任务{label}"),
            ("统计窗口", _window_text(digest)),
            ("生成时间", _fmt_dt(digest.created_at)),
            ("服务分", digest.overall_avg_score),
            ("节点数", node_count),
            ("评分节点", f"{len(scored_nodes)} / {node_count}"),
            ("评分主机", len({
                p["host_id"] for p in scored_prepared
                if p.get("host_id") is not None
            })),
            ("评分检查项", score_check_count),
            ("主机数", digest.total_hosts or 0),
            ("问题总数", digest.total_issues or 0),
            ("检查结果条数", len(results)),
            ("评分节点结果条数", len(scored_prepared)),
            ("明细口径", "评分明细=参与评分节点（设备行×指标列）；"
                         "非评分明细=不参与评分节点（设备行×指标列）；"
                         "异常明细=评分节点告警/错误/严重/未知项（设备行×指标列）"),
        ]
    else:
        meta = [
            ("任务名称", task_name),
            ("巡检对象", "设备模板组"),
            ("报告类型", f"任务{label}"),
            ("统计窗口", _window_text(digest)),
            ("生成时间", _fmt_dt(digest.created_at)),
            ("平均得分", digest.overall_avg_score),
            ("覆盖模板", digest.total_reports or 0),
            ("主机数", digest.total_hosts or 0),
            ("问题总数", digest.total_issues or 0),
            ("缺失模板", "；".join(missing) if missing else "无"),
            ("检查结果条数", len(results)),
            ("明细口径", "全量明细=全部检查结果（设备行×指标列）；"
                         "异常明细=告警/错误/严重/未知项（设备行×指标列）"),
        ]

    row_idx = 1
    for key, value in meta:
        key_cell = ws.cell(row_idx, 1, key)
        key_cell.font = Font(bold=True, color="161616")
        key_cell.border = DATA_BORDER
        key_cell.alignment = LEFT
        val_cell = ws.cell(row_idx, 2)
        _set_cell(val_cell, value, align=LEFT)
        ws.merge_cells(start_row=row_idx, start_column=2, end_row=row_idx, end_column=6)
        row_idx += 1

    row_idx += 1  # 空行分隔
    if is_chain:
        _write_header_row(ws, row_idx, [
            "节点", "主机", "参与评分", "状态", "基础状态", "节点分", "检查项",
            "问题数", "根因路径", "节点ID",
        ])
        table_header_row = row_idx
        row_idx += 1
        sorted_rows = sorted(
            rows,
            key=lambda r: (
                0 if node_participates_in_score(r) else 1,
                _natural_key(str(r.get("name") or "")),
            ),
        )
        for item in sorted_rows:
            status = str(item.get("status") or "unknown")
            values = [
                item.get("name") or "",
                item.get("host_display") or item.get("host_name") or "",
                "是" if node_participates_in_score(item) else "否",
                _STATUS_LABELS.get(status, status),
                _STATUS_LABELS.get(str(item.get("base") or ""), item.get("base") or ""),
                item.get("score"),
                item.get("checks", 0),
                item.get("issues", 0),
                " → ".join(str(x) for x in (item.get("blame_path") or [])),
                item.get("node_id"),
            ]
            for col, value in enumerate(values, 1):
                cell = ws.cell(row_idx, col)
                sev = status if col == 4 and status in SEVERITY_RANK else None
                _set_cell(cell, value, severity=sev,
                          align=LEFT if col in (1, 2, 5, 9) else CENTER)
            row_idx += 1
        ws.freeze_panes = f"A{table_header_row + 1}"
        ws.auto_filter.ref = (
            f"A{table_header_row}:J{max(row_idx - 1, table_header_row)}"
        )
        _set_widths(ws, [24, 22, 10, 12, 12, 10, 10, 10, 32, 10])
        _write_product_footer(ws, row_idx, 10, system_title)
        return

    _write_header_row(ws, row_idx, [
        "模板", "最近执行", "得分", "环比", "执行次数", "执行主机", "配置主机",
        "跳过主机", "未知", "告警", "错误", "严重", "检查项(配置)", "检查项(结果)",
        "备注",
    ])
    table_header_row = row_idx
    row_idx += 1
    for r in sorted(rows, key=lambda x: _natural_key(str(x.get("template_name") or ""))):
        values = [
            r.get("template_name") or "",
            r.get("run_at") or "—",
            r.get("score"),
            r.get("delta"),
            r.get("runs", 1),
            r.get("executed_hosts", r.get("hosts", 0)),
            r.get("expected_hosts", r.get("hosts", 0)),
            r.get("skipped_host_count", 0),
            r.get("unknown", 0),
            r.get("warning", 0),
            r.get("error", 0),
            r.get("critical", 0),
            r.get("configured_checks", 0),
            r.get("total_checks", 0),
            "；".join(
                f"{s.get('check')} 疑似恒定值 {s.get('constant_value')}"
                for s in (r.get("check_stats") or [])
                if s.get("constant_value") is not None
            ),
        ]
        for col, value in enumerate(values, 1):
            cell = ws.cell(row_idx, col)
            _set_cell(cell, value, align=LEFT if col in (1, 15) else CENTER)
        row_idx += 1
    for name in sorted(missing, key=_natural_key):
        values = [name, "未执行", None, None, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                  "缺失：本期无已完成巡检"]
        for col, value in enumerate(values, 1):
            cell = ws.cell(row_idx, col)
            _set_cell(cell, value, severity="unknown" if col == 1 else None,
                      align=LEFT if col in (1, 15) else CENTER)
        row_idx += 1
    ws.freeze_panes = f"A{table_header_row + 1}"
    ws.auto_filter.ref = f"A{table_header_row}:O{max(row_idx - 1, table_header_row)}"
    _set_widths(ws, [24, 14, 9, 9, 10, 10, 10, 10, 8, 8, 8, 8, 13, 13, 40])
    _write_product_footer(ws, row_idx, 15, system_title)


def _prepare_result_rows(data: dict) -> tuple[list[dict], dict[int, str], dict[int, dict]]:
    rows = data["rows"]
    task_map = data["task_map"]
    node_names = {
        int(r["node_id"]): str(r.get("name") or "")
        for r in rows if r.get("node_id") is not None
    }
    node_participates = {
        int(r["node_id"]): node_participates_in_score(r)
        for r in rows if r.get("node_id") is not None
    }
    row_by_task = {
        int(r["task_id"]): r for r in rows
        if r.get("task_id") is not None
    }
    prepared = []
    for r in data["results"]:
        sev = _severity(r)
        base_check, embedded_instance = _resolve_base_instance(r, [])
        instance = (getattr(r, "instance", "") or "").strip() or embedded_instance
        object_name = _object_name_for(
            r, is_chain=data["is_chain"], row_by_task=row_by_task,
            node_names=node_names, task_map=task_map,
        )
        node_id = getattr(r, "node_id", None)
        participates = (
            node_participates.get(int(node_id), True)
            if data["is_chain"] and node_id is not None else True
        )
        prepared.append({
            "object": object_name,
            "node_id": node_id,
            "score_participates": participates,
            "host_id": getattr(r, "host_id", None),
            "host": getattr(r, "host_name", "") or "未知设备",
            "host_ip": getattr(r, "host_ip", "") or "",
            "check": base_check or (getattr(r, "check_name", "") or ""),
            "instance": instance or "—",
            "severity": sev,
            "severity_label": SEVERITY_LABELS.get(sev, sev),
            "value": getattr(r, "current_value", "") or "",
            "display_value": _display_value(r),
            "unit": getattr(r, "unit", "") or "",
            "warning": getattr(r, "warning_threshold", "") or "",
            "error": getattr(r, "error_threshold", "") or "",
            "anomaly": _anomaly_text(r),
            "checked_at": _fmt_dt(getattr(r, "checked_at", None), "%Y-%m-%d %H:%M:%S"),
        })
    return prepared, node_names, row_by_task


def _matrix_metric_parts(item: dict) -> tuple[str, str]:
    check = str(item.get("check") or "").strip() or "未命名检查项"
    instance = str(item.get("instance") or "").strip()
    if instance in ("", "—"):
        instance = ""
    return check, instance


def _matrix_metric_label(check: str, instance: str) -> str:
    return f"{check} · {instance}" if instance else check


def _detail_cell_comment(items: list[dict]) -> str:
    lines: list[str] = []
    for item in items:
        if lines:
            lines.append("")
        obj = str(item.get("object") or "").strip()
        if obj:
            lines.append(f"节点/模板: {obj}")
        lines.append(
            f"当前值: {item.get('display_value') or '—'}"
            f"（{item.get('severity_label') or '未知'}）"
        )
        if item.get("warning"):
            lines.append(f"告警阈值: {item['warning']}")
        if item.get("error"):
            lines.append(f"严重阈值: {item['error']}")
        if item.get("anomaly"):
            lines.append(f"异常说明: {str(item['anomaly'])[:400]}")
        if item.get("checked_at"):
            lines.append(f"检查时间: {item['checked_at']}")
    return _ILLEGAL_XML.sub("", "\n".join(lines))


def _write_matrix_sheet(ws, sheet_title: str, prepared: list[dict], *,
                        empty_note: str) -> None:
    """设备行 × 指标列矩阵，供全量/评分/非评分/异常明细共用。

    同一设备按稳定键（host_id，缺失时回退设备名）合并为一行；同设备同指标
    （检查项 + 实例）多结果按快照顺序换行展示，状态用 aggregate_worst 聚合，
    非健康单元格附阈值/异常说明批注，缺失单元格输出 "—"。
    """
    ws.title = sheet_title
    if not prepared:
        _write_header_row(ws, 1, ["设备名称", "IP"])
        cell = ws.cell(2, 1)
        _set_cell(cell, empty_note, align=LEFT)
        cell.font = Font(color=SEVERITY_FONT["healthy"])
        _set_widths(ws, [24, 16])
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = "A1:B1"
        return

    instances_by_check: dict[str, list[str]] = {}
    for item in prepared:
        check, instance = _matrix_metric_parts(item)
        bucket = instances_by_check.setdefault(check, [])
        if instance not in bucket:
            bucket.append(instance)
    metric_cols = [
        (check, instance)
        for check, instances in instances_by_check.items()
        for instance in instances
    ]
    headers = ["设备名称", "IP"] + [
        _matrix_metric_label(check, instance) for check, instance in metric_cols
    ]
    _write_header_row(ws, 1, headers)

    hosts: dict[tuple, dict] = {}
    for item in prepared:
        host_id = item.get("host_id")
        host_key = ("id", host_id) if host_id is not None else ("name", item["host"])
        host = hosts.get(host_key)
        if host is None:
            host = {
                "key": host_key,
                "name": item["host"] or "未知设备",
                "ip": item["host_ip"] or "",
                "cells": {},
            }
            hosts[host_key] = host
        elif not host["ip"] and item["host_ip"]:
            host["ip"] = item["host_ip"]
        if (item["host"] and item["host"] != "未知设备"
                and host["name"] == "未知设备"):
            host["name"] = item["host"]
        metric = _matrix_metric_parts(item)
        host["cells"].setdefault(metric, []).append(item)

    metric_col_index = {
        metric: idx for idx, metric in enumerate(metric_cols, start=3)
    }
    row_idx = 2
    for host in sorted(
        hosts.values(),
        key=lambda h: (_natural_key(h["name"]), _natural_key(str(h["key"]))),
    ):
        _set_cell(ws.cell(row_idx, 1), host["name"], align=LEFT)
        _set_cell(ws.cell(row_idx, 2), host["ip"] or "—", align=CENTER)
        for metric in metric_cols:
            cell = ws.cell(row_idx, metric_col_index[metric])
            cell_items = host["cells"].get(metric) or []
            if not cell_items:
                _set_cell(cell, "—", align=CENTER)
                cell.font = Font(color=SEVERITY_FONT["unknown"])
                continue
            severity = aggregate_worst([item["severity"] for item in cell_items])
            value = "\n".join(
                str(item.get("display_value") or "—") for item in cell_items
            )
            _set_cell(cell, value, severity=severity, align=CENTER)
            if severity != "healthy":
                cell.comment = Comment(_detail_cell_comment(cell_items), "Patrol CI")
        row_idx += 1

    widths = [24, 16]
    for check, instance in metric_cols:
        label = _matrix_metric_label(check, instance)
        widths.append(max(14, min(32, len(label) * 2 + 4)))
    _set_widths(ws, widths)
    ws.row_dimensions[1].height = 26
    ws.freeze_panes = "A2"
    last_col = ws.cell(1, len(headers)).column_letter
    ws.auto_filter.ref = f"A1:{last_col}{max(row_idx - 1, 1)}"


def _write_coverage_sheet(ws, digest: DigestReport, data: dict,
                          node_names: dict[int, str]) -> None:
    ws.title = SHEET_COVERAGE
    is_chain = data["is_chain"]
    rows = data["rows"]
    missing = data["missing"]
    row_idx = 1

    if is_chain:
        _write_header_row(ws, row_idx, [
            "节点", "主机", "参与评分", "状态", "基础状态", "检查项", "问题数",
            "根因路径", "节点ID",
        ])
        node_header = row_idx
        row_idx += 1
        sorted_rows = sorted(
            rows,
            key=lambda r: (
                0 if node_participates_in_score(r) else 1,
                _natural_key(str(r.get("name") or "")),
            ),
        )
        for item in sorted_rows:
            status = str(item.get("status") or "unknown")
            values = [
                item.get("name") or "",
                item.get("host_display") or item.get("host_name") or "",
                "是" if node_participates_in_score(item) else "否",
                _STATUS_LABELS.get(status, status),
                _STATUS_LABELS.get(str(item.get("base") or ""), item.get("base") or ""),
                item.get("checks", 0), item.get("issues", 0),
                " → ".join(str(x) for x in (item.get("blame_path") or [])),
                item.get("node_id"),
            ]
            for col, value in enumerate(values, 1):
                cell = ws.cell(row_idx, col)
                _set_cell(cell, value,
                          severity=status if col == 4 and status in SEVERITY_RANK else None,
                          align=LEFT if col in (1, 2, 5, 8) else CENTER)
            row_idx += 1
        ws.freeze_panes = f"A{node_header + 1}"
        ws.auto_filter.ref = f"A{node_header}:I{max(row_idx - 1, node_header)}"
        row_idx += 2

        all_unknown = [
            r for r in data["_prepared"]
            if r["severity"] == "unknown"
        ]
        unknown = [
            r for r in all_unknown
            if r.get("score_participates", True)
        ]
        excluded_unknown = len(all_unknown) - len(unknown)
        ws.cell(row_idx, 1, "未知明细（评分节点）").font = Font(bold=True, size=12)
        row_idx += 1
        _write_header_row(ws, row_idx, ["节点", "主机", "检查项", "实例/指标", "当前值/原因"])
        row_idx += 1
        for item in unknown:
            values = [item["object"], item["host"], item["check"],
                      item["instance"], item["value"]]
            for col, value in enumerate(values, 1):
                cell = ws.cell(row_idx, col)
                _set_cell(cell, value, severity="unknown" if col == 5 else None,
                          align=LEFT if col in (1, 2, 3, 4) else CENTER)
            row_idx += 1
        if not unknown:
            ws.cell(row_idx, 1, "本期无未知/缺失监控项").font = Font(color=SEVERITY_FONT["healthy"])
            row_idx += 1
        if excluded_unknown:
            ws.cell(
                row_idx, 1,
                f"非评分节点另有 {excluded_unknown} 项未知结果，见「{SHEET_UNSCORED_DETAIL}」",
            ).font = Font(color=SEVERITY_FONT["unknown"])
        _set_widths(ws, [24, 22, 10, 12, 12, 10, 10, 32, 10])
        return

    # 1) 模板覆盖
    ws.cell(row_idx, 1, "模板覆盖").font = Font(bold=True, size=12)
    row_idx += 1
    _write_header_row(ws, row_idx, [
        "模板", "最近执行", "执行主机", "配置主机", "跳过主机数", "跳过主机",
        "已配置检查项", "结果条数", "未知", "备注",
    ])
    row_idx += 1
    for r in sorted(rows, key=lambda x: _natural_key(str(x.get("template_name") or ""))):
        skipped = r.get("skipped_hosts") or []
        values = [
            r.get("template_name") or "", r.get("run_at") or "—",
            r.get("executed_hosts", r.get("hosts", 0)),
            r.get("expected_hosts", r.get("hosts", 0)),
            r.get("skipped_host_count", 0),
            "、".join(str(x) for x in skipped) or "无",
            r.get("configured_checks", 0), r.get("total_checks", 0),
            r.get("unknown", 0), "",
        ]
        for col, value in enumerate(values, 1):
            cell = ws.cell(row_idx, col)
            _set_cell(cell, value, align=LEFT if col in (1, 6, 10) else CENTER)
        row_idx += 1
    for name in sorted(missing, key=_natural_key):
        values = [name, "未执行", 0, 0, 0, "—", 0, 0, 0, "缺失：本期无已完成巡检"]
        for col, value in enumerate(values, 1):
            cell = ws.cell(row_idx, col)
            _set_cell(cell, value, severity="unknown" if col == 1 else None,
                      align=LEFT if col in (1, 6, 10) else CENTER)
        row_idx += 1

    # 2) 检查项覆盖
    row_idx += 2
    ws.cell(row_idx, 1, "检查项覆盖").font = Font(bold=True, size=12)
    row_idx += 1
    _write_header_row(ws, row_idx, [
        "模板", "检查项", "是否配置", "检查数", "健康", "未知", "告警", "错误",
        "严重", "数据质量提示",
    ])
    row_idx += 1
    has_check_stats = False
    for r in sorted(rows, key=lambda x: _natural_key(str(x.get("template_name") or ""))):
        for stat in sorted(r.get("check_stats") or [],
                           key=lambda s: _natural_key(str(s.get("check") or ""))):
            has_check_stats = True
            dq = (
                f"疑似数据质量：{stat.get('total', 0)} 台均为 {stat.get('constant_value')}"
                if stat.get("constant_value") is not None else ""
            )
            values = [
                r.get("template_name") or "", stat.get("check") or "",
                "否" if stat.get("configured") is False else "是",
                stat.get("total", 0), stat.get("healthy", 0),
                stat.get("unknown", 0), stat.get("warning", 0),
                stat.get("error", 0), stat.get("critical", 0), dq,
            ]
            for col, value in enumerate(values, 1):
                cell = ws.cell(row_idx, col)
                _set_cell(cell, value, align=LEFT if col in (1, 2, 10) else CENTER)
            row_idx += 1
    if not has_check_stats:
        ws.cell(row_idx, 1, "报告快照未含检查项覆盖明细").font = Font(color=SEVERITY_FONT["unknown"])
        row_idx += 1

    # 3) 未知/缺失监控项
    row_idx += 2
    ws.cell(row_idx, 1, "未知/缺失监控项").font = Font(bold=True, size=12)
    row_idx += 1
    _write_header_row(ws, row_idx, ["模板", "主机", "检查项", "当前值/原因"])
    row_idx += 1
    has_unknown = False
    for r in sorted(rows, key=lambda x: _natural_key(str(x.get("template_name") or ""))):
        for item in sorted(r.get("unknown_items") or [],
                           key=lambda u: (_natural_key(str(u.get("check") or "")),
                                          _natural_key(str(u.get("host") or "")))):
            has_unknown = True
            values = [
                r.get("template_name") or "", item.get("host") or "",
                item.get("check") or "", item.get("value") or "",
            ]
            for col, value in enumerate(values, 1):
                cell = ws.cell(row_idx, col)
                _set_cell(cell, value, align=LEFT if col in (1, 2, 3, 4) else CENTER)
            row_idx += 1
    if not has_unknown:
        ws.cell(row_idx, 1, "本期无未知/缺失监控项").font = Font(color=SEVERITY_FONT["healthy"])
    _set_widths(ws, [24, 20, 14, 14, 14, 26, 28, 16, 16, 9, 9, 9, 9, 9, 36])


def build_digest_detail_workbook(db, digest: DigestReport) -> bytes:
    """按报告快照生成任务报告明细工作簿（设备行 × 指标列矩阵）。"""
    data = _load_export_data(db, digest)
    if not data["results"]:
        raise DetailExportUnavailable("该报告没有对应的巡检明细数据")
    prepared, node_names, _ = _prepare_result_rows(data)
    data["_prepared"] = prepared

    wb = Workbook()
    ws_summary = wb.active
    _write_summary_sheet(ws_summary, digest, data, system_title=get_product_name(db))
    if data["is_chain"]:
        scored = [p for p in prepared if p.get("score_participates", True)]
        unscored = [p for p in prepared if not p.get("score_participates", True)]
        _write_matrix_sheet(
            wb.create_sheet(), SHEET_SCORE_DETAIL, scored,
            empty_note="本期无参与评分节点的检查结果",
        )
        if unscored:
            _write_matrix_sheet(
                wb.create_sheet(), SHEET_UNSCORED_DETAIL, unscored,
                empty_note="本期无不参与评分节点的检查结果",
            )
        anomaly_source = scored
    else:
        _write_matrix_sheet(
            wb.create_sheet(), SHEET_DETAIL, prepared,
            empty_note="本期无检查结果",
        )
        anomaly_source = prepared
    anomaly_rows = [p for p in anomaly_source if p["severity"] != "healthy"]
    _write_matrix_sheet(
        wb.create_sheet(), SHEET_ANOMALY, anomaly_rows,
        empty_note="本期无告警/错误/严重/未知项",
    )
    _write_coverage_sheet(wb.create_sheet(), digest, data, node_names)

    plan = data["plan"]
    plan_name = (plan.name if plan is not None else (digest.plan_name or "任务报告"))
    wb.properties.title = f"{plan_name} - 设备×指标明细"
    wb.properties.creator = "Patrol CI"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def digest_detail_filename(digest: DigestReport) -> str:
    name = _safe_filename(digest.plan_name or "任务报告")
    label = _PERIOD_LABELS.get(digest.period_type, digest.period_type or "报告")
    report_day = report_end_date(digest)
    day = report_day.strftime("%Y%m%d") if report_day else str(digest.id)
    return f"{name}_{label}明细_{day}.xlsx"
