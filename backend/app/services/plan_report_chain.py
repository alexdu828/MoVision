"""业务链计划报告：数据采集、渲染与补发摘要重建。"""

from datetime import datetime
from html import escape
from types import SimpleNamespace

from sqlalchemy.orm import Session

from app.models.models import DigestReport, InspectionResult, ReportPlan, Severity
from app.services import report_style as rst
from app.services.biz_propagation import aggregate_worst, node_participates_in_score
from app.services.chain_state import (
    build_signals, compute_states, node_signal_results, sev_str as _sev_str,
)
from app.services.plan_report_collect import SEV_ORDER as _SEV_ORDER
from app.services.product_info import get_product_name
from app.services.report_style import PERIOD_LABEL
from app.services.thresholds import format_result_threshold

_STATUS_LABEL = {"healthy": "正常", "warning": "告警", "error": "错误",
                 "critical": "严重", "unknown": "未知"}
# 状态文字色（warning 用正文色：黄字白底不可读；警示语义由判定条左竖条承载）
_STATUS_COLOR = {"healthy": rst.OK, "warning": rst.TEXT, "error": rst.DANGER,
                 "critical": rst.DANGER, "unknown": rst.FAINT}


def _chain_resend_data(plan: ReportPlan, digest: DigestReport) -> dict:
    """用已落库快照重建业务链补发摘要所需的展示数据。

    新报告优先使用 category_json 中落库的链状态/根因路径/影响面/快照时间，
    保证补发 IM 与正式报告发送时完全一致；旧报告没有快照时回退到节点行重建。
    """
    rows = digest.trend_json if isinstance(digest.trend_json, list) else []
    rows = [r for r in rows if isinstance(r, dict)]
    raw_snapshot = digest.category_json if isinstance(digest.category_json, dict) else {}
    snapshot = raw_snapshot.get("chain_snapshot")
    if not isinstance(snapshot, dict):
        snapshot = raw_snapshot
    snap_status = snapshot.get("status") if isinstance(snapshot.get("status"), dict) else None

    if snap_status is not None:
        st = str(snap_status.get("status") or "unknown")
        blame_path = [int(x) for x in (snap_status.get("blame_path") or [])
                      if isinstance(x, (int, str)) and str(x).lstrip("-").isdigit()]
        score = (digest.overall_avg_score if digest.overall_avg_score is not None
                 else snap_status.get("score"))
        node_count = snapshot.get("node_count")
        if not isinstance(node_count, int) or node_count < 0:
            node_count = len(rows)
        impact = snapshot.get("impact") if isinstance(snapshot.get("impact"), list) else []
        task = None
        snap_at = snapshot.get("snapshot_at")
        if isinstance(snap_at, str) and snap_at:
            try:
                task = SimpleNamespace(finished_at=datetime.fromisoformat(snap_at))
            except ValueError:
                task = None
        return {
            "chain": SimpleNamespace(name=digest.plan_name or plan.name),
            "status": {"status": st, "score": score,
                       "blame_node_id": snap_status.get("blame_node_id"),
                       "blame_path": blame_path},
            "totals": {
                "node_count": node_count,
                "total_hosts": digest.total_hosts or 0,
                "total_issues": digest.total_issues or 0,
            },
            "node_rows": rows,
            "impact": impact,
            "task": task,
        }

    # 兼容旧报告（无 category_json 快照）：从节点行重建，无法还原未落库的根节点集合。
    st = aggregate_worst([str(r.get("status") or "") for r in rows])
    candidates = [r for r in rows if str(r.get("status") or "") == st]
    worst = (
        min(
            candidates,
            key=lambda r: (
                r.get("score") if isinstance(r.get("score"), (int, float)) else 101
            ),
        )
        if candidates else None
    )
    blame_path = list(worst.get("blame_path") or []) if worst else []
    return {
        "chain": SimpleNamespace(name=digest.plan_name or plan.name),
        "status": {"status": st, "score": digest.overall_avg_score,
                   "blame_path": blame_path},
        "totals": {
            "node_count": len(rows),
            "total_hosts": digest.total_hosts or 0,
            "total_issues": digest.total_issues or 0,
        },
        "node_rows": rows,
        "impact": [],
        "task": None,
    }


def _chain_report_data(db: Session, chain, task, now: datetime) -> dict:
    """链信号 → 传播引擎现算：链状态 + 每节点状态 + 影响面（共享主机的其他链）。"""
    from app.models.models import BizChain, BizNode, BizEdge

    nodes = db.query(BizNode).filter(BizNode.chain_id == chain.id).order_by(BizNode.id).all()
    edges = db.query(BizEdge).filter(BizEdge.chain_id == chain.id).all()
    results = db.query(InspectionResult).filter(InspectionResult.task_id == task.id).all()
    by_node: dict[int, list] = {}
    for r in results:
        if r.node_id is not None:
            by_node.setdefault(r.node_id, []).append(r)

    from app.services.biz_group import (
        group_worst, is_group_node,
    )

    signals = build_signals(nodes, live_signals=None, node_results_by_node=by_node)
    edge_dicts = [{"source_id": e.source_id, "target_id": e.target_id, "strength": e.strength,
                   "item_links": e.item_links or []} for e in edges]
    status, states = compute_states(nodes, edge_dicts, signals, chain.root_node_ids or [])

    # 影响面：按群组展开实际主机后，绑定相同主机/相同群组的其他业务链
    expanded_host_ids: set[int] = set()
    expanded_host_names: dict[int, str] = {}
    group_host_map: dict[int, dict[int, str]] = {}
    group_ids: set[int] = set()
    for n in nodes:
        rs = by_node.get(n.id, [])
        if is_group_node(n):
            if n.host_group_id is not None:
                group_ids.add(int(n.host_group_id))
            gmap = group_host_map.setdefault(int(n.host_group_id), {}) if n.host_group_id is not None else {}
            for r in rs:
                if r.host_id is None:
                    continue
                expanded_host_ids.add(r.host_id)
                expanded_host_names.setdefault(r.host_id, r.host_name or f"主机 #{r.host_id}")
                gmap[r.host_id] = r.host_name or f"主机 #{r.host_id}"
        elif n.host_id is not None:
            expanded_host_ids.add(n.host_id)
            expanded_host_names.setdefault(n.host_id, n.host_name or f"主机 #{n.host_id}")

    impact = []
    other_nodes = []
    if expanded_host_ids:
        other_nodes.extend(
            db.query(BizNode)
            .filter(BizNode.host_id.in_(expanded_host_ids), BizNode.chain_id != chain.id,
                    (BizNode.target_type == "host") | (BizNode.target_type.is_(None)))
            .all()
        )
    if group_ids:
        other_nodes.extend(
            db.query(BizNode)
            .filter(BizNode.host_group_id.in_(group_ids), BizNode.chain_id != chain.id,
                    BizNode.target_type == "host_group")
            .all()
        )
    if other_nodes:
        chain_names = {c.id: c.name for c in db.query(BizChain).filter(
            BizChain.id.in_({n.chain_id for n in other_nodes})).all()}
        agg: dict[int, dict] = {}
        for n in other_nodes:
            bucket = agg.setdefault(n.chain_id, {"host_ids": set(), "host_names": set()})
            if is_group_node(n):
                gmap = group_host_map.get(int(n.host_group_id), {}) if n.host_group_id is not None else {}
                if gmap:
                    bucket["host_ids"].update(gmap.keys())
                    bucket["host_names"].update(gmap.values())
                elif n.host_group_name:
                    bucket["host_names"].add(n.host_group_name)
            elif n.host_id is not None:
                bucket["host_ids"].add(n.host_id)
                bucket["host_names"].add(n.host_name or expanded_host_names.get(n.host_id, ""))
        impact = [{
            "chain_id": cid,
            "chain_name": chain_names.get(cid, "已删除业务链"),
            "host_ids": sorted(bucket["host_ids"]),
            "host_names": sorted(x for x in bucket["host_names"] if x),
        } for cid, bucket in agg.items()]

    node_rows = []
    host_details = []
    score_results = []
    for n in nodes:
        st = states[n.id]
        rs = by_node.get(n.id, [])
        signal_rs = node_signal_results(rs, n)
        issues = sum(1 for r in rs if r.severity in
                     (Severity.WARNING, Severity.ERROR, Severity.CRITICAL))
        is_group = is_group_node(n)
        group_name = n.host_group_name or (f"主机群组 #{n.host_group_id}" if n.host_group_id else "主机群组")
        host_display = group_name if is_group else (n.host_name or "")
        host_count = st.group_host_count if is_group else (1 if n.host_id is not None else 0)
        abnormal_hosts = list(st.group_abnormal_hosts or []) if is_group else []
        unknown_hosts = list(st.group_unknown_hosts or []) if is_group else []
        row = {
            "node_id": n.id, "name": n.name,
            "target_type": n.target_type or "host",
            "host_id": n.host_id, "host_name": n.host_name or "",
            "host_group_id": n.host_group_id,
            "host_group_name": n.host_group_name or "",
            "host_display": host_display,
            "host_count": host_count,
            "abnormal_hosts": abnormal_hosts,
            "unknown_hosts": unknown_hosts,
            "status": st.final, "base": st.base, "score": st.score,
            "score_enabled": st.score_enabled,
            "propagate_enabled": st.propagate_enabled,
            "weight": st.weight,
            "checks": len(rs), "issues": issues,
            "score_checks": len(signal_rs),
            "score_issues": sum(1 for r in signal_rs if r.severity in
                                (Severity.WARNING, Severity.ERROR, Severity.CRITICAL)),
            "score_participates": st.score_enabled and st.propagate_enabled and st.weight > 0,
            "blame_path": list(st.blame_path),
        }
        node_rows.append(row)
        participates = node_participates_in_score(row)
        if participates:
            for r in signal_rs:
                score_results.append({
                    "node_id": n.id, "node_name": n.name,
                    "host_id": r.host_id, "host_name": r.host_name or f"主机 #{r.host_id}",
                    "check_type": r.check_type,
                    "check": r.check_name + (f"[{r.instance}]" if r.instance else ""),
                    "value": f"{r.current_value}{r.unit or ''}",
                    "threshold": format_result_threshold(
                        r.warning_threshold, r.error_threshold, r.unit, _sev_str(r.severity)),
                    "severity": _sev_str(r.severity),
                })
        if is_group and participates:
            by_host: dict[int, list] = {}
            for r in signal_rs:
                if r.host_id is None:
                    continue
                by_host.setdefault(r.host_id, []).append(r)
            for hid, host_rows in by_host.items():
                hname = host_rows[0].host_name or f"主机 #{hid}"
                hsev = group_worst([_sev_str(r.severity) for r in host_rows])
                host_details.append({
                    "node_id": n.id, "node_name": n.name,
                    "host_id": hid, "host_name": hname,
                    "status": hsev,
                    "checks": len(host_rows),
                    "issues": sum(1 for r in host_rows if r.severity in
                                  (Severity.WARNING, Severity.ERROR, Severity.CRITICAL)),
                })
    host_details.sort(key=lambda x: (x["node_id"], x["host_name"]))
    score_results.sort(key=lambda x: (
        {"critical": 0, "error": 1, "warning": 2, "unknown": 3, "healthy": 4}.get(
            x["severity"], 9),
        x["node_id"], x["host_name"], x["check"],
    ))
    from app.services.host_resource_top import build_host_resource_top
    host_resource_top = build_host_resource_top(results, limit=5)
    scored_ids = {r["node_id"] for r in node_rows if node_participates_in_score(r)}
    scored_result_rows = [r for r in results if r.node_id in scored_ids]
    unscored_result_rows = [r for r in results if r.node_id not in scored_ids]
    top_issues = []
    bad = [r for r in results if r.severity in
           (Severity.WARNING, Severity.ERROR, Severity.CRITICAL)]
    bad.sort(key=lambda r: (
        0 if r.node_id in scored_ids else 1,
        _SEV_ORDER.get(r.severity, 9),
    ))
    for r in bad[:15]:
        top_issues.append({
            "host": r.host_name,
            "node_name": next((x["name"] for x in node_rows
                               if x["node_id"] == r.node_id), ""),
            "check": r.check_name + (f"[{r.instance}]" if r.instance else ""),
            "value": f"{r.current_value}{r.unit or ''}",
            "threshold": format_result_threshold(
                r.warning_threshold, r.error_threshold, r.unit, _sev_str(r.severity)),
            "severity": _sev_str(r.severity),
            "score_participates": r.node_id in scored_ids,
        })
    return {
        "chain": chain, "task": task, "status": status, "states": states,
        "node_rows": node_rows, "impact": impact, "top_issues": top_issues,
        "host_details": host_details, "score_results": score_results,
        "host_resource_top": host_resource_top,
        "totals": {
            "node_count": len(nodes),
            "total_hosts": len({r.host_id for r in results}),
            "total_checks": len(results),
            "total_issues": len(bad),
            "score_nodes": len(scored_ids),
            "score_hosts": len({r.host_id for r in scored_result_rows
                                if r.host_id is not None}),
            "score_checks": len(score_results),
            "score_issues": sum(1 for r in scored_result_rows if r.severity in
                                (Severity.WARNING, Severity.ERROR, Severity.CRITICAL)),
            "unscored_nodes": len(node_rows) - len(scored_ids),
            "unscored_hosts": len({r.host_id for r in unscored_result_rows
                                   if r.host_id is not None}),
            "unscored_checks": len(unscored_result_rows),
            "warning": sum(1 for r in results if r.severity == Severity.WARNING),
            "error": sum(1 for r in results if r.severity == Severity.ERROR),
            "critical": sum(1 for r in results if r.severity == Severity.CRITICAL),
        },
    }


def _chain_status_banner(status: dict) -> str:
    """链状态判定条（结论先行）：Carbon 通知样式（3px 语义左竖条 + Gray 10 底）。"""
    st = status.get("status", "unknown")
    color = {"healthy": rst.OK, "warning": rst.WARN,
             "error": rst.DANGER, "critical": rst.DANGER}.get(st, rst.FAINT)
    score = status.get("score")
    note = f"服务分 {score}" if score is not None else "无可用服务分"
    return (
        '<tr><td class="rpt-pad" style="padding:14px 24px 12px;">'
        '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
        '<tr>'
        f'<td width="3" bgcolor="{color}" style="background:{color};font-size:0;'
        f'line-height:0;">&nbsp;</td>'
        '<td style="background:#f4f4f4;padding:14px 18px;">'
        f'<span style="font-size:14px;font-weight:600;color:#161616;">'
        f'链状态：{_STATUS_LABEL.get(st, st)}</span>'
        f'<span style="font-size:14px;color:#525252;margin-left:8px;">{escape(note)}</span>'
        '</td>'
        '</tr></table></td></tr>'
    )


def _render_chain_plan_html(plan: ReportPlan, digest: DigestReport, data: dict,
                            system_title: str | None = None) -> str:
    """业务链计划报告 HTML：突出参与评分节点，辅助数据折叠展示。"""
    chain = data["chain"]
    t = data["totals"]
    status = data["status"]
    label = PERIOD_LABEL.get(digest.period_type, "")
    win = (f"{digest.date_start.strftime('%Y-%m-%d %H:%M')} ~ "
           f"{digest.date_end.strftime('%Y-%m-%d %H:%M')}")
    title = f"{plan.name} · 业务链{label}"
    task = data.get("task")
    snap_at = (getattr(task, "finished_at", None) or getattr(task, "started_at", None)
               or getattr(task, "created_at", None))
    snap_txt = snap_at.strftime('%Y-%m-%d %H:%M') if snap_at else "—"
    meta = (f"业务链：{chain.name} · 统计窗口：{win} · "
            f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')} · "
            f"数据源：业务巡检（执行时间 {snap_txt}）")

    status_sort = {"critical": 0, "error": 1, "warning": 2, "unknown": 3, "healthy": 4}

    def node_sort_key(r):
        return (
            status_sort.get(str(r.get("status")), 5),
            -int(r.get("issues") or 0),
            str(r.get("name") or ""),
        )

    def host_label(item, compact=False):
        label = item.get("host_display") or item.get("host_name") or "—"
        if item.get("target_type") != "host_group":
            return label
        abnormal = item.get("abnormal_hosts") or []
        unknown_hosts = item.get("unknown_hosts") or []
        if compact:
            parts = []
            if item.get("host_count") is not None:
                parts.append(f'{item["host_count"]} 台主机')
            if abnormal:
                parts.append(f"异常 {len(abnormal)} 台")
            if unknown_hosts:
                parts.append(f"未知 {len(unknown_hosts)} 台")
            return f"{label}（{'；'.join(parts)}）" if parts else label
        extra = []
        if item.get("host_count") is not None:
            extra.append(f'{item["host_count"]} 台主机')
        if abnormal:
            extra.append("异常：" + "、".join(abnormal))
        if unknown_hosts:
            extra.append("未知：" + "、".join(unknown_hosts))
        return f"{label}（{'；'.join(extra)}）" if extra else label

    def td(text, color="", bold=False, mono=False, align="left", colspan=0, nowrap=False):
        return rst.cell(text, bold=bold, align=align, color=color, mono=mono,
                        colspan=colspan, nowrap=nowrap)

    node_rows = data.get("node_rows") or []
    scored_rows = sorted(
        [r for r in node_rows if node_participates_in_score(r)], key=node_sort_key)
    unscored_rows = sorted(
        [r for r in node_rows if not node_participates_in_score(r)], key=node_sort_key)
    scored_ids = {r["node_id"] for r in scored_rows}
    node_names = {r["node_id"]: r["name"] for r in node_rows}
    score_results = data.get("score_results") or []

    score_host_count = t.get("score_hosts")
    if score_host_count is None:
        score_host_count = len({
            x.get("host_id") for x in score_results
            if x.get("host_id") is not None
        })
    score_check_count = t.get("score_checks")
    if score_check_count is None:
        score_check_count = sum(int(r.get("score_checks") or 0) for r in scored_rows)
        if not any("score_checks" in r for r in scored_rows):
            score_check_count = len(score_results)

    kpis = [
        ("服务分", f"{status['score']}" if status.get("score") is not None else "—",
         rst.score_color(status.get("score"))),
        ("评分节点", f"{len(scored_rows)}/{t['node_count']}", rst.INK),
        ("评分主机", str(score_host_count), rst.INK),
        ("评分检查项", str(score_check_count), rst.INK),
        ("问题数", str(t["total_issues"]), rst.WARN if t["total_issues"] else rst.OK),
    ]

    # 参与评分节点明细（报告主表）
    rows_html = ""
    for r in scored_rows:
        clr = _STATUS_COLOR.get(r["status"], rst.FAINT)
        weight = r.get("weight")
        try:
            weight_txt = f"{float(weight):g}" if weight is not None else "—"
        except (TypeError, ValueError):
            weight_txt = str(weight)
        score_checks = r.get("score_checks")
        check_txt = (f"{score_checks}/{r['checks']}" if score_checks is not None
                     else str(r["checks"]))
        rows_html += "<tr>" + (
            td(escape(r["name"]), bold=True)
            + td(escape(host_label(r)), color=rst.MUTED)
            + td(f'<b style="color:{clr}">{_STATUS_LABEL.get(r["status"], r["status"])}</b>',
               nowrap=True)
            + td(f'{r["score"] if r["score"] is not None else "—"}',
                 color=rst.score_color(r["score"]), align="right", nowrap=True)
            + td(weight_txt, align="right", nowrap=True)
            + td(check_txt, align="right", nowrap=True)
            + td(str(r["issues"]), align="right",
                 color=rst.DANGER if r["issues"] else rst.OK, nowrap=True)
        ) + "</tr>"
    if not rows_html:
        rows_html = "<tr>" + td("本期无参与评分节点", color=rst.MUTED, colspan=7) + "</tr>"
    scored_node_table = rst.data_table(
        ["节点", "主机", "状态", "节点分", "权重", ("检查项", "评分/巡检"), "问题数"],
        rows_html)

    # 根因路径：仅故障态渲染（健康/未知链的 blame_path 为自身，无传导可言）
    path = status.get("blame_path") or []
    if path and status.get("status") in ("warning", "error", "critical"):
        names = " → ".join(escape(node_names.get(i, "未知节点")) for i in path)
        root_id = status.get("blame_node_id")
        root_name = escape(node_names.get(root_id, "未知节点"))
        blame_body = (
            f'<div style="font-size:13px;">根因节点：<b style="color:{rst.DANGER}">{root_name}</b></div>'
            f'<div style="margin-top:6px;font-size:12px;color:{rst.MUTED};">传导路径：{names}</div>'
        )
    else:
        blame_body = f'<div style="color:{rst.OK}">本期无故障传导，各节点状态正常 ✅</div>'

    # 评分节点检查结果：仅已关联所选触发器、真正进入服务分的检查项
    score_html = ""
    for r in score_results:
        sev_clr = rst.sev_color(r.get("severity", ""))
        score_html += "<tr>" + (
            td(escape(r["node_name"]), bold=True)
            + td(escape(r["host_name"]))
            + td(escape(r["check"]))
            + td(escape(r["value"]), mono=True, color=rst.MUTED, nowrap=True)
            + td(escape(str(r.get("threshold") or "—")), mono=True, color=rst.MUTED,
                 nowrap=True)
            + td(f'<b style="color:{sev_clr}">{escape(str(r.get("severity", "")).upper())}</b>',
                 nowrap=True)
        ) + "</tr>"
    if score_html:
        score_results_body = rst.data_table(
            ["节点", "主机", "检查项", "当前值", "阈值", "级别"], score_html)
    else:
        score_results_body = (
            '<div style="color:#8d8d8d;">参与评分节点暂无已关联触发器的检查结果。</div>'
        )

    # 群组主机汇总（仅参与评分的群组节点）
    host_details_html = ""
    for h in data.get("host_details") or []:
        if h.get("node_id") not in scored_ids:
            continue
        hclr = _STATUS_COLOR.get(h["status"], rst.FAINT)
        host_details_html += "<tr>" + (
            td(escape(h["node_name"]), bold=True)
            + td(escape(h["host_name"]), color=rst.MUTED)
            + td(f'<b style="color:{hclr}">{_STATUS_LABEL.get(h["status"], h["status"])}</b>',
                 nowrap=True)
            + td(str(h["checks"]), align="right", nowrap=True)
            + td(str(h["issues"]), align="right",
                 color=rst.DANGER if h["issues"] else rst.OK, nowrap=True)
        ) + "</tr>"

    # 影响面：共享主机的其他业务链
    impact_html = ""
    for c in data["impact"]:
        host_names = c.get("host_names") or []
        impact_html += "<tr>" + (
            td(escape(c["chain_name"]), bold=True)
            + td(escape("、".join(host_names) if host_names else "—"), color=rst.MUTED)
        ) + "</tr>"
    if not impact_html:
        impact_html = "<tr>" + td("无其他业务链共享本链主机", color=rst.OK, colspan=2) + "</tr>"

    # 异常明细
    issues_html = ""
    for i in data["top_issues"]:
        sev_clr = rst.sev_color(i.get("severity", ""))
        host_txt = escape(i["host"])
        if i.get("score_participates") is False:
            host_txt += (
                f'<span style="font-size:11px;color:#8d8d8d;">'
                f'（{escape(i.get("node_name") or "不参与评分")}·不参与评分）</span>'
            )
        issues_html += "<tr>" + (
            td(f'<b style="color:{sev_clr}">{escape(str(i.get("severity", "")).upper())}</b>',
               nowrap=True)
            + td(host_txt)
            + td(escape(i["check"]))
            + td(escape(i["value"]), mono=True, color=rst.MUTED, nowrap=True)
            + td(escape(str(i.get("threshold") or "—")), mono=True, color=rst.MUTED,
                 nowrap=True)
        ) + "</tr>"
    if not issues_html:
        issues_html = "<tr>" + td("本期无告警/错误/严重级别异常 ✅", color=rst.OK, colspan=5) + "</tr>"

    # 不参与评分节点：折叠汇总，不展开逐主机/逐项结果
    unscored_section = ""
    if unscored_rows:
        unscored_html = ""
        for r in unscored_rows:
            clr = _STATUS_COLOR.get(r["status"], rst.FAINT)
            reasons = []
            score_flag = r.get("score_enabled", True)
            if isinstance(score_flag, str):
                score_flag = score_flag.strip().lower() not in ("", "0", "false", "no", "off")
            if not score_flag:
                reasons.append("未启用评分")
            propagate_flag = r.get("propagate_enabled", True)
            if isinstance(propagate_flag, str):
                propagate_flag = propagate_flag.strip().lower() not in ("", "0", "false", "no", "off")
            if not propagate_flag:
                reasons.append("未启用传播")
            try:
                weight_val = float(r.get("weight", 1))
            except (TypeError, ValueError):
                weight_val = 0.0
            if weight_val <= 0:
                reasons.append("权重为 0")
            unscored_html += "<tr>" + (
                td(escape(r["name"]), bold=True)
                + td(escape(host_label(r, compact=True)), color=rst.MUTED)
                + td(f'<b style="color:{clr}">{_STATUS_LABEL.get(r["status"], r["status"])}</b>',
                     nowrap=True)
                + td(str(r["checks"]), align="right", nowrap=True)
                + td(str(r["issues"]), align="right",
                     color=rst.DANGER if r["issues"] else rst.OK, nowrap=True)
                + td(escape("、".join(reasons) or "不参与评分"), color=rst.MUTED)
            ) + "</tr>"
        unscored_table = rst.data_table(
            ["节点", "主机", "状态", "检查项", "问题数", "不参与原因"], unscored_html)
        unscored_details = (
            '<details style="border:1px solid #e0e0e0;background:#fafafa;padding:10px 12px;">'
            f'<summary style="cursor:pointer;font-size:13px;font-weight:600;color:#161616;">'
            f'展开查看 {len(unscored_rows)} 个不参与评分节点的汇总（默认折叠）</summary>'
            f'<div style="margin-top:8px;">{unscored_table}</div>'
            '</details>'
            '<div style="margin-top:8px;font-size:12px;color:#525252;">'
            '不参与评分节点不展开逐主机/逐项明细；完整结果见明细 Excel 的「非评分明细」。</div>'
        )
        unscored_section = rst.section(
            f"不参与评分节点（{len(unscored_rows)} 个）",
            unscored_details,
            note="不参与服务分计算，仅作参考",
        )

    ai_body = digest.ai_overview or (
        '<p style="margin:0;color:#8d8d8d;">本周期暂无可展示的 AI 分析（AI 未启用或生成失败）。</p>'
    )
    pieces = rst.brand_header(title, meta)
    pieces += _chain_status_banner(status)
    scope_parts = [
        f"服务分仅统计参与评分的 {len(scored_rows)} 个节点"
        f"（{score_host_count} 台主机、{score_check_count} 条评分检查项）。"
    ]
    if unscored_rows:
        extra = []
        if t.get("unscored_hosts") is not None:
            extra.append(f"{t['unscored_hosts']} 台主机")
        if t.get("unscored_checks") is not None:
            extra.append(f"{t['unscored_checks']} 条巡检结果")
        suffix = f"（{'、'.join(extra)}）" if extra else ""
        scope_parts.append(
            f"全链共 {t['node_count']} 个节点、{t['total_hosts']} 台主机、"
            f"{t['total_checks']} 条巡检结果，其余 {len(unscored_rows)} 个节点{suffix}"
            "不参与评分，仅作参考。"
        )
    else:
        scope_parts.append(f"全链 {t['node_count']} 个节点均参与评分。")
    snapshot_note = (
        '<div style="font-size:12px;line-height:1.7;color:#525252;">'
        f'<div><b>评分口径：</b>{escape("".join(scope_parts))}</div>'
        f'<div>本报告为 <b>{escape(snap_txt)}</b> 业务巡检快照；'
        '业务画布展示 Zabbix 实时触发器状态，'
        '可能随之后变化，不回写本报告。</div></div>'
    )
    pieces += rst.section("数据口径", snapshot_note)
    pieces += rst.section("AI 整体分析", ai_body)
    pieces += rst.kpi_row(kpis)
    from app.services.host_resource_top import render_host_resource_top_html
    pieces += rst.section(
        "主机资源使用率 Top 5",
        render_host_resource_top_html(data.get("host_resource_top") or []),
        note="按资源类型分别取主机峰值（可用内存取最低值）排序；同主机多实例合并统计",
    )
    pieces += rst.section(f"评分节点明细（{len(scored_rows)} 个）", scored_node_table,
                          note="服务分仅由这些节点计算；检查项列为「评分检查项/巡检检查项」")
    pieces += rst.section("根因路径", blame_body)
    pieces += rst.section(
        f"评分节点检查结果（{len(score_results)} 条）",
        score_results_body,
        note="仅展示参与节点评分、已关联所选触发器的检查结果",
    )
    if host_details_html:
        pieces += rst.section("群组主机明细", rst.data_table(
            ["节点", "主机", "状态", "检查项", "问题数"], host_details_html),
            note="仅参与评分的群组节点")
    pieces += rst.section("影响面（共享主机的其他业务链）", rst.data_table(
        ["业务链", "共享主机"], impact_html))
    pieces += rst.section("异常明细（Top" + (f" {len(data['top_issues'])}" if data["top_issues"] else " 无") + "）",
                          rst.data_table(["级别", "主机", "检查项", "当前值", "阈值"], issues_html),
                          note="评分节点异常优先展示；非评分节点异常会标注")
    if unscored_section:
        pieces += unscored_section

    footer_note = ("本报告由 Zabbix 智能巡检平台自动生成 · "
                   f"{escape(plan.name)} 业务链{label}（{escape(chain.name)}）。")
    head = rst.email_head(title)
    return head + rst.body_open() + pieces + rst.body_close(
        footer_note, system_title=system_title or get_product_name())


def _chain_fallback_overview(data: dict, reason: str = "") -> str:
    """AI 不可用时的静态降级：链状态 + 节点概览 + 根因 + 影响面。"""
    t = data["totals"]
    status = data["status"]
    st = status.get("status", "unknown")
    score = status.get("score")
    reason_txt = f"（原因：{escape(reason)}）" if reason else ""
    parts = [
        f"<p><strong>AI 分析暂不可用{reason_txt}，以下为静态汇总。</strong></p>",
        f"<p>业务链「{escape(data['chain'].name)}」当前状态：{_STATUS_LABEL.get(st, st)}，"
        f"服务分 {score if score is not None else '—'}；"
        f"节点 {t['node_count']} 个（评分节点 {t.get('score_nodes', t['node_count'])} 个），"
        f"主机 {t['total_hosts']} 台，"
        f"检查 {t['total_checks']} 项，问题 {t['total_issues']} 个。</p>",
    ]
    path = status.get("blame_path") or []
    if path and st in ("warning", "error", "critical"):
        names = {r["node_id"]: r["name"] for r in data["node_rows"]}
        parts.append("<p>根因路径：" + escape(" → ".join(names.get(i, "未知节点") for i in path)) + "</p>")
    if data["impact"]:
        parts.append("<p>影响面：" + escape("、".join(c["chain_name"] for c in data["impact"]))
                     + "（共享主机，需同步关注）</p>")
    return "".join(parts)
