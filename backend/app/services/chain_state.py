"""业务链状态统一口径：业务画布与业务链报告共用。

节点基础状态直接来自节点所选 Zabbix 触发器：
- 有 problem 取该触发器最严重 severity；触发器存在但未告警 = healthy；
- 多个触发器取最严重；未选触发器/所选触发器不存在 = unknown；
- 监控项级关联使用触发器关联监控项与节点所选监控项的交集判级。
- 报告快照使用业务巡检任务结果；画布实时使用触发器状态。
"""

from __future__ import annotations

import logging

from app.models.models import BizEdge, BizNode, InspectionResult, Severity
from app.services.biz_propagation import SEV_RANK, chain_status, propagate

logger = logging.getLogger(__name__)

# 状态 → 展示分兜底（与 health_scorer.SEVERITY_SCORE 同口径）
SEVERITY_SCORE_BY_STATUS = {"healthy": 100, "warning": 60, "error": 30, "critical": 0}

# Zabbix trigger severity → 本系统 severity（0未分类/1信息→healthy，2警告→warning，
# 3一般→error，4严重/5灾难→critical）
ZBX_SEV_MAP = {0: "healthy", 1: "healthy", 2: "warning", 3: "error", 4: "critical", 5: "critical"}


def sev_str(s) -> str:
    return s.value if isinstance(s, Severity) else str(s)


def _worst(values, default="unknown") -> str:
    known = [v for v in values if v in SEV_RANK]
    if not known:
        return default
    return max(known, key=lambda v: SEV_RANK[v])


def _trigger_itemids(trigger: dict) -> set[str]:
    raw = trigger.get("itemids") or []
    if isinstance(raw, str):
        raw = [raw]
    return {str(i).strip() for i in raw if str(i).strip()}


async def fetch_live_trigger_signals(
    client, nodes: list[BizNode],
) -> dict[int, dict[str, str]]:
    """节点所选触发器的 Zabbix 实时状态：{node_id: {triggerid: severity}}。

    同一主机可存在多个节点，按节点所选触发器集合分别返回，互不覆盖。
    """
    selected: dict[int, list[str]] = {}
    all_tids: set[str] = set()
    for n in nodes:
        tids = [str(t.get("triggerid") or "").strip() for t in (n.triggers or [])
                if isinstance(t, dict)]
        tids = [tid for tid in tids if tid]
        if tids:
            selected[n.id] = list(dict.fromkeys(tids))
            all_tids.update(tids)
    if not all_tids:
        return {}

    triggers = await client.call("trigger.get", {
        "output": ["triggerid", "priority", "value"],
        "triggerids": sorted(all_tids),
        "selectItems": ["itemid"],
    })
    by_tid = {
        str(t.get("triggerid", "")): t for t in (triggers or [])
        if str(t.get("triggerid", "")) in all_tids
    }
    problem_tids = [tid for tid, t in by_tid.items() if str(t.get("value")) == "1"]
    problem_sev: dict[str, int] = {}
    if problem_tids:
        problems = await client.call("problem.get", {
            "output": ["objectid", "severity"],
            "objectids": problem_tids,
            "recent": False,
            "limit": 1000,
        })
        for p in problems or []:
            tid = str(p.get("objectid", ""))
            if tid in all_tids:
                try:
                    sev = int(p.get("severity", 0))
                except (TypeError, ValueError):
                    sev = 0
                problem_sev[tid] = max(problem_sev.get(tid, 0), sev)

    sev_by_tid: dict[str, str] = {}
    for tid, t in by_tid.items():
        if str(t.get("value")) == "1":
            raw_sev = problem_sev.get(tid)
            if raw_sev is None:
                try:
                    raw_sev = int(t.get("priority", 0))
                except (TypeError, ValueError):
                    raw_sev = 0
            sev_by_tid[tid] = ZBX_SEV_MAP.get(raw_sev, "healthy")
        else:
            sev_by_tid[tid] = "healthy"

    return {
        nid: {tid: sev_by_tid[tid] for tid in tids if tid in sev_by_tid}
        for nid, tids in selected.items()
    }


def _node_trigger_signal(node: BizNode, live_node: dict[str, str] | None) -> dict:
    triggers = [t for t in (node.triggers or []) if isinstance(t, dict)]
    metrics = [m for m in (node.metrics or []) if isinstance(m, dict)]
    if not triggers or not live_node:
        return {"severity": "unknown", "score": None, "items": {}}

    known: list[str] = []
    items: dict[str, str] = {}
    for t in triggers:
        tid = str(t.get("triggerid") or "").strip()
        sev = live_node.get(tid) if tid else None
        if sev not in SEV_RANK:
            continue
        known.append(sev)
        t_itemids = _trigger_itemids(t)
        if not t_itemids:
            continue
        for m in metrics:
            iid = str(m.get("itemid") or "").strip()
            key = str(m.get("key_") or "").strip()
            if iid and key and iid in t_itemids:
                items[key] = _worst([items.get(key, "unknown"), sev])

    worst = _worst(known)
    if worst == "unknown":
        return {"severity": "unknown", "score": None, "items": items}
    return {"severity": worst, "score": SEVERITY_SCORE_BY_STATUS.get(worst), "items": items}


def _node_result_signal(rows: list[InspectionResult]) -> dict:
    items: dict[str, str] = {}
    known: list[str] = []
    for r in rows:
        sev = sev_str(r.severity)
        if sev not in SEV_RANK:
            continue
        known.append(sev)
        if r.item_key:
            items[r.item_key] = _worst([items.get(r.item_key, "unknown"), sev])
    worst = _worst(known)
    if worst == "unknown":
        return {"severity": "unknown", "score": None, "items": items}
    return {"severity": worst, "score": SEVERITY_SCORE_BY_STATUS.get(worst), "items": items}


async def live_signals_for_nodes(nodes: list[BizNode], get_client) -> dict[int, dict[str, str]]:
    """业务画布入口：解析凭据、进入客户端并采集触发器实时信号；失败静默降级 {}。"""
    if not any(n.triggers for n in nodes):
        return {}
    try:
        client = await get_client()
    except Exception as e:
        logger.warning(f"[biz] 节点触发器实时信号凭据解析失败（已降级 unknown）: {e}")
        return {}
    try:
        if hasattr(client, "__aenter__"):
            async with client as entered:
                return await fetch_live_trigger_signals(entered, nodes)
        return await fetch_live_trigger_signals(client, nodes)
    except Exception as e:
        logger.warning(f"[biz] 节点触发器实时信号采集失败（已降级 unknown）: {e}")
        return {}


def build_signals(
    nodes: list[BizNode],
    live_signals: dict[int, dict[str, str]] | None = None,
    node_results_by_node: dict[int, list[InspectionResult]] | None = None,
) -> dict[int, dict]:
    """节点 → 传播引擎信号 {severity, score, items}。

    live_signals 非 None 时按节点所选触发器实时状态计算；
    live_signals 为 None 时使用业务巡检任务节点结果（报告快照口径）。
    """
    signals: dict[int, dict] = {}
    if live_signals is not None:
        for n in nodes:
            signals[n.id] = _node_trigger_signal(n, live_signals.get(n.id))
        return signals
    node_results_by_node = node_results_by_node or {}
    for n in nodes:
        signals[n.id] = _node_result_signal(node_results_by_node.get(n.id) or [])
    return signals


def compute_states(nodes: list[BizNode], edges: list[dict], signals: dict[int, dict],
                   root_ids: list[int]):
    """传播引擎 + 服务分兜底，返回 (status, states)。"""
    node_dicts = [{"id": n.id} for n in nodes]
    states = propagate(node_dicts, edges, signals)
    status = chain_status(states, root_ids or [])
    if status.get("score") is None and status.get("status") in SEVERITY_SCORE_BY_STATUS:
        status = {**status, "score": SEVERITY_SCORE_BY_STATUS[status["status"]]}
    return status, states


def evaluate_chain(
    db,
    chain,
    nodes: list[BizNode],
    live_signals: dict[int, dict[str, str]] | None = None,
    node_results_by_node: dict[int, list[InspectionResult]] | None = None,
) -> tuple[dict, dict[int, dict]]:
    """返回 (链状态, 每节点状态 dict)。"""
    signals = build_signals(nodes, live_signals=live_signals,
                            node_results_by_node=node_results_by_node)
    edge_dicts = [
        {"source_id": e.source_id, "target_id": e.target_id, "strength": e.strength,
         "item_links": e.item_links or []}
        for e in db.query(BizEdge).filter(BizEdge.chain_id == chain.id).all()
    ]
    status, states = compute_states(nodes, edge_dicts, signals, chain.root_node_ids or [])
    node_states = {
        nid: {"base": st.base, "final": st.final, "blame_path": st.blame_path, "score": st.score}
        for nid, st in states.items()
    }
    return status, node_states
