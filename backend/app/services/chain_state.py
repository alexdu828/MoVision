"""业务链状态统一口径：业务画布与业务链报告共用。

口径：
- 设备节点：优先使用该链最新 completed business 任务中该节点的结果（且该任务
  不早于该主机最新 completed 设备任务）；否则回退该主机最新 completed 设备任务
  结果，按 health_scorer 口径取均值判级。排除 app_item 结果，避免同主机应用节点
  结果污染设备节点。
- 应用节点（绑定主机 + app_items）：优先使用该链最新 business 任务中该节点的
  结果（仅报告/或显式传入时），否则使用最近设备巡检结果；再与 Zabbix 实时触发器
  状态逐监控项取最严重 severity。
- 传播/链状态/服务分兜底统一走 biz_propagation + SEVERITY_SCORE_BY_STATUS。
"""

from __future__ import annotations

import logging

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.models import (
    BizEdge, BizNode, InspectionResult, InspectionTask, Severity,
)
from app.services.biz_propagation import SEV_RANK, chain_status, propagate, score_to_severity
from app.services.health_scorer import SEVERITY_SCORE
from app.services.report_scope import (
    business_scope_conditions, device_task_conditions,
)

logger = logging.getLogger(__name__)

# 状态 → 展示分兜底（与 health_scorer.SEVERITY_SCORE 同口径）
SEVERITY_SCORE_BY_STATUS = {"healthy": 100, "warning": 60, "error": 30, "critical": 0}

# Zabbix trigger severity → 本系统 severity（0未分类/1信息→healthy，2警告→warning，
# 3一般→error，4严重/5灾难→critical）
ZBX_SEV_MAP = {0: "healthy", 1: "healthy", 2: "warning", 3: "error", 4: "critical", 5: "critical"}


def sev_str(s) -> str:
    return s.value if isinstance(s, Severity) else str(s)


def collect_host_ids(nodes: list[BizNode]) -> set[int]:
    return {n.host_id for n in nodes if n.host_id is not None}


def need_legacy_app_results(nodes: list[BizNode]) -> bool:
    return any(n.node_type == "application" and (n.host_id is None or not n.app_items)
               for n in nodes)


def latest_device_results_by_host(
    db: Session, host_ids: set[int],
) -> tuple[dict[int, list[InspectionResult]], dict[int, int]]:
    """返回 (每主机最近 completed 设备任务结果, {host_id: 最近设备任务 id})。"""
    if not host_ids:
        return {}, {}
    sub = (
        db.query(InspectionResult.host_id.label("host_id"),
                 func.max(InspectionTask.id).label("task_id"))
        .join(InspectionTask, InspectionResult.task_id == InspectionTask.id)
        .filter(*device_task_conditions(),
                InspectionResult.host_id.in_(host_ids))
        .group_by(InspectionResult.host_id)
        .subquery()
    )
    rows = (
        db.query(InspectionResult)
        .join(sub, (InspectionResult.task_id == sub.c.task_id)
                   & (InspectionResult.host_id == sub.c.host_id))
        .all()
    )
    out: dict[int, list[InspectionResult]] = {}
    task_ids: dict[int, int] = {}
    for r in rows:
        out.setdefault(r.host_id, []).append(r)
        task_ids[r.host_id] = r.task_id
    return out, task_ids


def latest_device_task_results(db: Session) -> list[InspectionResult]:
    """旧版兼容：全局最近 completed 设备任务结果。"""
    task = (
        db.query(InspectionTask)
        .filter(*device_task_conditions())
        .order_by(InspectionTask.id.desc())
        .first()
    )
    if not task:
        return []
    return db.query(InspectionResult).filter(InspectionResult.task_id == task.id).all()


def latest_business_tasks_by_chain(db: Session, chain_ids: set[int] | list[int]) -> dict[int, InspectionTask]:
    """每条链最新 completed business 任务（一次聚合，避免 N+1）。"""
    if not chain_ids:
        return {}
    sub = (
        db.query(InspectionTask.chain_id.label("chain_id"),
                 func.max(InspectionTask.id).label("task_id"))
        .filter(*business_scope_conditions(),
                InspectionTask.chain_id.in_(list(chain_ids)))
        .group_by(InspectionTask.chain_id)
        .subquery()
    )
    rows = (
        db.query(InspectionTask)
        .join(sub, InspectionTask.id == sub.c.task_id)
        .all()
    )
    return {t.chain_id: t for t in rows if t.chain_id is not None}


def results_by_node_for_tasks(
    db: Session, task_ids: set[int] | list[int],
) -> dict[int, dict[int, list[InspectionResult]]]:
    """批量取任务结果并按 node_id 分组：{task_id: {node_id: [results]}}。"""
    ids = list(task_ids)
    if not ids:
        return {}
    rows = db.query(InspectionResult).filter(InspectionResult.task_id.in_(ids)).all()
    out: dict[int, dict[int, list[InspectionResult]]] = {tid: {} for tid in ids}
    for r in rows:
        if r.node_id is not None:
            out.setdefault(r.task_id, {}).setdefault(r.node_id, []).append(r)
    return out


async def fetch_live_app_signals(
    client, nodes: list[BizNode],
) -> dict[int, dict[str, str]]:
    """应用节点监控项的 Zabbix 实时触发器状态：{host_id: {item_key: severity}}。

    有活跃 problem 取最严重 severity；触发器存在但未告警 = healthy；
    无触发器覆盖的项不置位（保持 unknown，无监控≠正常）。
    调用异常由调用方包装降级（应用节点结果落 unknown，不阻断整链/页面）。
    """
    app_nodes = [n for n in nodes if n.node_type == "application" and n.host_id and n.app_items]
    if not app_nodes:
        return {}
    itemids: set[str] = set()
    key_by_itemid: dict[str, str] = {}
    host_by_itemid: dict[str, int] = {}
    for n in app_nodes:
        for it in n.app_items:
            iid = str(it.get("itemid", ""))
            key = it.get("key_", "")
            if iid and key:
                itemids.add(iid)
                key_by_itemid[iid] = key
                host_by_itemid[iid] = n.host_id
    if not itemids:
        return {}
    triggers = await client.call("trigger.get", {
        "output": ["triggerid", "priority", "value"],
        "itemids": sorted(itemids),
        "selectItems": ["itemid"],
        "active": True,
    })
    problem_tids = [t["triggerid"] for t in triggers if str(t.get("value")) == "1"]
    sev_by_tid: dict[str, int] = {}
    if problem_tids:
        problems = await client.call("problem.get", {
            "output": ["objectid", "severity"],
            "objectids": problem_tids,
            "recent": False,
            "limit": 1000,
        })
        for p in problems:
            tid = str(p.get("objectid", ""))
            sev = int(p.get("severity", 0))
            sev_by_tid[tid] = max(sev_by_tid.get(tid, 0), sev)
    out: dict[int, dict[str, str]] = {}
    for t in triggers:
        tid = str(t.get("triggerid", ""))
        sev = ZBX_SEV_MAP.get(sev_by_tid[tid], "healthy") if tid in sev_by_tid else "healthy"
        for it in t.get("items") or []:
            iid = str(it.get("itemid", ""))
            key = key_by_itemid.get(iid)
            hid = host_by_itemid.get(iid)
            if key and hid is not None:
                cur = out.setdefault(hid, {}).get(key)
                if cur is None or SEV_RANK.get(sev, -1) > SEV_RANK.get(cur, -1):
                    out[hid][key] = sev
    return out


async def live_signals_for_nodes(nodes: list[BizNode], get_client) -> dict[int, dict[str, str]]:
    """业务画布入口：解析凭据、进入客户端并采集实时应用信号；失败静默降级 {}。"""
    app_nodes = [n for n in nodes if n.node_type == "application" and n.host_id and n.app_items]
    if not app_nodes:
        return {}
    try:
        client = await get_client()
    except Exception as e:
        logger.warning(f"[biz] 应用节点实时信号凭据解析失败（已降级 unknown）: {e}")
        return {}
    try:
        if hasattr(client, "__aenter__"):
            async with client as entered:
                return await fetch_live_app_signals(entered, nodes)
        return await fetch_live_app_signals(client, nodes)
    except Exception as e:
        logger.warning(f"[biz] 应用节点实时信号采集失败（已降级 unknown）: {e}")
        return {}


def build_signals(
    nodes: list[BizNode],
    host_results: dict[int, list[InspectionResult]] | None = None,
    app_results: list[InspectionResult] | None = None,
    live_signals: dict[int, dict[str, str]] | None = None,
    node_results_by_node: dict[int, list[InspectionResult]] | None = None,
) -> dict[int, dict]:
    """节点 → 传播引擎信号 {severity, score, items}。

    node_results_by_node 存在该节点 key 时优先使用节点级结果（业务巡检快照）；
    否则回退 host_results / app_results（画布实时兜底）。
    """
    host_results = host_results or {}
    app_results = app_results or []
    node_results_by_node = node_results_by_node or {}
    app_index: dict[tuple[str, str], list[str]] = {}
    for r in app_results:
        app_index.setdefault((r.check_type, r.item_key or ""), []).append(sev_str(r.severity))
    signals: dict[int, dict] = {}
    for n in nodes:
        if n.node_type == "device":
            if n.id in node_results_by_node:
                rs = [r for r in (node_results_by_node.get(n.id) or [])
                      if r.check_type != "app_item"]
            else:
                rs = [r for r in (host_results.get(n.host_id) or [])
                      if r.check_type != "app_item"] if n.host_id is not None else []
            if rs:
                score = sum(SEVERITY_SCORE.get(r.severity, 50) for r in rs) / len(rs)
                signals[n.id] = {"severity": score_to_severity(score), "score": score,
                                 "items": {r.item_key: sev_str(r.severity)
                                           for r in rs if r.item_key}}
            else:
                signals[n.id] = {"severity": "unknown", "score": None, "items": {}}
        elif n.host_id is not None and n.app_items:
            if n.id in node_results_by_node:
                rs = node_results_by_node.get(n.id) or []
            else:
                rs = host_results.get(n.host_id) or []
            by_key: dict[str, list[str]] = {}
            for r in rs:
                if r.item_key:
                    by_key.setdefault(r.item_key, []).append(sev_str(r.severity))
            live = (live_signals or {}).get(n.host_id, {})
            items: dict[str, str] = {}
            for it in n.app_items:
                key = it.get("key_", "")
                if not key:
                    continue
                cands = list(by_key.get(key) or [])
                if key in live:
                    cands.append(live[key])
                if cands:
                    items[key] = max(cands, key=lambda s: SEV_RANK.get(s, -1))
            worst = max(items.values(), key=lambda s: SEV_RANK.get(s, -1), default="unknown")
            signals[n.id] = {"severity": worst, "score": None, "items": items}
        else:
            # 旧版兼容：无 host_id 或 app_items 空，回退 checks 全局 type+item_key 匹配
            if n.id in node_results_by_node:
                rs = node_results_by_node.get(n.id) or []
                by_ck: dict[tuple[str, str], list[str]] = {}
                for r in rs:
                    by_ck.setdefault((r.check_type, r.item_key or ""), []).append(sev_str(r.severity))
                worst = "unknown"
                items: dict[str, str] = {}
                checks = n.checks or []
                if checks:
                    for c in checks:
                        for sev in by_ck.get((c.get("type", ""), c.get("item_key", "")), []):
                            if SEV_RANK.get(sev, -1) > SEV_RANK.get(worst, -1):
                                worst = sev
                            if c.get("item_key"):
                                items[c["item_key"]] = max(
                                    items.get(c["item_key"], "unknown"),
                                    sev, key=lambda s: SEV_RANK.get(s, -1))
                else:
                    for r in rs:
                        sev = sev_str(r.severity)
                        if SEV_RANK.get(sev, -1) > SEV_RANK.get(worst, -1):
                            worst = sev
                        if r.item_key:
                            items[r.item_key] = sev
                signals[n.id] = {"severity": worst, "score": None, "items": items}
            else:
                worst = "unknown"
                for c in n.checks or []:
                    for sev in app_index.get((c.get("type", ""), c.get("item_key", "")), []):
                        if SEV_RANK.get(sev, -1) > SEV_RANK.get(worst, -1):
                            worst = sev
                signals[n.id] = {"severity": worst, "score": None, "items": {}}
    return signals


def compute_states(
    nodes: list[BizNode], edges: list[dict], signals: dict[int, dict],
    root_ids: list[int],
):
    """传播引擎 + 服务分兜底，返回 (status, states)。"""
    node_dicts = [{"id": n.id, "node_type": n.node_type} for n in nodes]
    states = propagate(node_dicts, edges, signals)
    status = chain_status(states, root_ids or [])
    if status.get("score") is None and status.get("status") in SEVERITY_SCORE_BY_STATUS:
        status = {**status, "score": SEVERITY_SCORE_BY_STATUS[status["status"]]}
    return status, states


def evaluate_chain(
    db: Session, chain, nodes: list[BizNode],
    host_results: dict[int, list[InspectionResult]],
    app_results: list[InspectionResult],
    live_signals: dict[int, dict[str, str]] | None = None,
    node_results_by_node: dict[int, list[InspectionResult]] | None = None,
) -> tuple[dict, dict[int, dict]]:
    """返回 (链状态, 每节点状态 dict)。"""
    signals = build_signals(nodes, host_results, app_results, live_signals,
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
