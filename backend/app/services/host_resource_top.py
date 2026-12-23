"""周期/计划报告：主机资源使用率 Top 5 聚合。

同一主机同一资源类型可能因多模板、多分区/实例产生多条结果，先按
(check_type, host) 聚合，再按资源类型输出 Top 5。使用率/负载按峰值降序，
可用内存按最低值升序（越少越需要关注）。
"""
from __future__ import annotations

from collections import defaultdict
from typing import Iterable

# check_type -> (展示名, 排序方向, 兜底单位)
RESOURCE_TYPES: dict[str, tuple[str, str, str]] = {
    "cpu_usage": ("CPU 使用率", "desc", "%"),
    "cpu_load": ("CPU 负载", "desc", ""),
    "memory_usage": ("内存使用率", "desc", "%"),
    "memory_available": ("可用内存", "asc", ""),
    "disk_usage": ("磁盘使用率", "desc", "%"),
    "disk_io": ("磁盘 IO", "desc", ""),
    "network_in": ("网络入流量", "desc", ""),
    "network_out": ("网络出流量", "desc", ""),
}
_RESOURCE_ORDER = {key: idx for idx, key in enumerate(RESOURCE_TYPES)}


def _num(value) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _fmt(value: float, unit: str) -> str:
    text = f"{value:.1f}".rstrip("0").rstrip(".")
    return f"{text}{unit}"


def build_host_resource_top(results: Iterable[object], limit: int = 5) -> list[dict]:
    """按 check_type 输出主机资源 Top N。

    results 可为 InspectionResult 对象或 dict，需含 host_id/host_name/check_type/
    raw_value/unit/check_name/instance（缺失字段按空处理）。
    """
    buckets: dict[tuple[str, str], dict] = defaultdict(lambda: {
        "host_id": None, "host_name": "", "values": [], "unit": "",
        "check_names": set(), "instances": set(),
    })

    for r in results:
        if isinstance(r, dict):
            get = r.get
        else:
            get = lambda key, default=None, _r=r: getattr(_r, key, default)
        ctype = str(get("check_type") or "").strip()
        if ctype not in RESOURCE_TYPES:
            continue
        raw = _num(get("raw_value"))
        if raw is None:
            continue
        host_id = get("host_id")
        host_name = str(get("host_name") or f"主机 #{host_id}" if host_id is not None else "未知主机")
        key = (ctype, str(host_id) if host_id is not None else host_name)
        bucket = buckets[key]
        bucket["host_id"] = host_id
        bucket["host_name"] = host_name or bucket["host_name"]
        bucket["values"].append(raw)
        if get("unit"):
            bucket["unit"] = str(get("unit"))
        if get("check_name"):
            bucket["check_names"].add(str(get("check_name")))
        if get("instance"):
            bucket["instances"].add(str(get("instance")))

    grouped: dict[str, list[dict]] = defaultdict(list)
    for (ctype, _host_key), bucket in buckets.items():
        values = bucket["values"]
        if not values:
            continue
        label, direction, fallback_unit = RESOURCE_TYPES[ctype]
        unit = bucket["unit"] or fallback_unit
        peak = max(values)
        low = min(values)
        avg = round(sum(values) / len(values), 1)
        rank_value = low if direction == "asc" else peak
        grouped[ctype].append({
            "host_id": bucket["host_id"],
            "host_name": bucket["host_name"],
            "value": round(rank_value, 1),
            "display": _fmt(rank_value, unit),
            "avg": avg,
            "peak": round(peak, 1),
            "min": round(low, 1),
            "samples": len(values),
            "unit": unit,
            "check_name": "、".join(sorted(bucket["check_names"])[:3]),
            "instance": "、".join(sorted(bucket["instances"])[:3]),
        })

    out: list[dict] = []
    for ctype in sorted(grouped, key=lambda c: _RESOURCE_ORDER.get(c, 99)):
        items = grouped[ctype]
        label, direction, _ = RESOURCE_TYPES[ctype]
        items.sort(key=lambda x: (-x["value"] if direction == "desc" else x["value"],
                                  x["host_name"]))
        out.append({
            "check_type": ctype,
            "label": label,
            "direction": direction,
            "items": items[:max(1, limit)],
        })
    return out


def render_host_resource_top_html(top: list[dict]) -> str:
    """Top 5 表格片段（HTML 与 JSON 同源）。"""
    if not top:
        return '<div style="color:#8d8d8d;">本期无主机资源使用率数据。</div>'
    from html import escape
    from app.services import report_style as rst

    pieces: list[str] = []
    for group in top:
        rows_html = ""
        for idx, item in enumerate(group.get("items") or [], start=1):
            rows_html += "<tr>" + (
                rst.cell(str(idx), align="right", nowrap=True)
                + rst.cell(escape(item.get("host_name") or "—"), bold=True)
                + rst.cell(escape(item.get("check_name") or "—"), color=rst.MUTED)
                + rst.cell(escape(item.get("display") or "—"), mono=True,
                           align="right", nowrap=True)
                + rst.cell(str(item.get("samples") or 0), align="right", nowrap=True)
            ) + "</tr>"
        direction_note = "最低可用值" if group.get("direction") == "asc" else "峰值"
        pieces.append(
            f'<div style="margin-top:10px;font-weight:600;font-size:13px;">'
            f'{escape(group.get("label") or group.get("check_type") or "")}'
            f'<span style="font-weight:400;color:#8d8d8d;margin-left:6px;">'
            f'（按{direction_note}排序 Top {len(group.get("items") or [])}）</span></div>'
            + rst.data_table(["#", "主机", "检查项", "数值", "样本数"], rows_html)
        )
    return "".join(pieces)
