"""业务链状态统一口径：业务画布与业务链报告共用。

节点基础状态直接来自节点所选 Zabbix 触发器：
- 单主机节点：按 triggerid 取实时状态；监控项级关联用触发器关联 itemid 与节点所选监控项交集判级。
- 主机群组节点：按群组展开每台主机，用触发器签名（description + 关联 item key）匹配；
  节点状态取组内全部主机、全部已选触发器的最严重状态；缺失主机/触发器映射记 unknown，
  不把缺数据当作健康。
- 报告快照使用业务巡检任务结果；画布实时使用触发器状态。
"""

from __future__ import annotations

import asyncio
import logging
import time

from app.models.models import BizEdge, BizNode, InspectionResult, Severity
from app.services.biz_group import (
    ABNORMAL_SEVERITIES,
    group_trigger_item_keys,
    group_trigger_token,
    group_worst,
    host_severity_summary,
    is_group_node,
    normalize_item_keys,
    trigger_signature_token,
)
from app.services.biz_propagation import SEV_RANK, chain_status, propagate

logger = logging.getLogger(__name__)

# 实时状态短 TTL 缓存：同一链/同一节点配置的列表、详情、轮询共享结果，降低 Zabbix 压力。
# 失败结果不缓存；保存/删除或手动刷新时通过 force/失效绕开。
LIVE_SIGNALS_CACHE_TTL_SECONDS = 8.0
_LIVE_CACHE: dict[tuple, tuple[float, dict]] = {}
_LIVE_INFLIGHT: dict[tuple, asyncio.Task] = {}
_LIVE_CACHE_GENERATION = 0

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


def _trigger_item_keys(trigger: dict) -> list[str]:
    """从 Zabbix trigger.get(selectItems) 或本地触发器配置取关联 item key。"""
    raw = trigger.get("item_keys")
    if raw is None:
        items = trigger.get("items") or []
        raw = [i.get("key_") for i in items if isinstance(i, dict)]
    return normalize_item_keys(raw)


def _trigger_severity_rows(triggers: list[dict], problem_sev: dict[str, int]) -> dict[str, str]:
    sev_by_tid: dict[str, str] = {}
    for t in triggers or []:
        tid = str(t.get("triggerid") or "")
        if not tid:
            continue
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
    return sev_by_tid


async def _problem_severities(client, triggers: list[dict]) -> dict[str, int]:
    problem_tids = [str(t.get("triggerid") or "") for t in triggers or []
                    if str(t.get("triggerid") or "") and str(t.get("value")) == "1"]
    problem_sev: dict[str, int] = {}
    if not problem_tids:
        return problem_sev
    problems = await client.call("problem.get", {
        "output": ["objectid", "severity"],
        "objectids": problem_tids,
        "recent": False,
        "limit": 1000,
    })
    for p in problems or []:
        tid = str(p.get("objectid", ""))
        if tid in problem_tids:
            try:
                sev = int(p.get("severity", 0))
            except (TypeError, ValueError):
                sev = 0
            problem_sev[tid] = max(problem_sev.get(tid, 0), sev)
    return problem_sev


async def _fetch_group_live(client, group_nodes: list[BizNode]) -> dict[int, dict]:
    """群组节点实时信号：展开每台主机，按触发器签名匹配各主机触发器。"""
    group_ids = sorted({int(n.host_group_id) for n in group_nodes
                        if getattr(n, "host_group_id", None) is not None})
    if not group_ids:
        return {}

    started = time.monotonic()
    async def _group_hosts(gid: int):
        return gid, await client.call("host.get", {
            "output": ["hostid", "host", "name", "status"],
            "groupids": [gid],
            "sortfield": "host",
        })

    # 多群组主机清单并发拉取，避免串行等待；单群组语义与原先一致。
    rows_by_group = await asyncio.gather(*[_group_hosts(gid) for gid in group_ids])
    hosts_by_group: dict[int, dict[int, str]] = {}
    host_ids: set[int] = set()
    for gid, rows in rows_by_group:
        hmap: dict[int, str] = {}
        for h in rows or []:
            try:
                hid = int(h.get("hostid"))
            except (TypeError, ValueError):
                continue
            hmap[hid] = str(h.get("name") or h.get("host") or hid)
            host_ids.add(hid)
        hosts_by_group[gid] = hmap

    if not host_ids:
        return {
            n.id: {"_group": True, "hosts": {}}
            for n in group_nodes
            if getattr(n, "host_group_id", None) is not None
        }

    triggers = await client.call("trigger.get", {
        "output": ["triggerid", "description", "priority", "value"],
        "hostids": sorted(host_ids),
        "selectItems": ["itemid", "key_"],
        "selectHosts": ["hostid"],
        "sortfield": "priority",
        "sortorder": "DESC",
    })
    problem_sev = await _problem_severities(client, triggers or [])
    sev_by_tid = _trigger_severity_rows(triggers or [], problem_sev)

    # host_id -> {signature_token: severity}，同签名多个触发器取最严重
    host_token_sev: dict[int, dict[str, str]] = {hid: {} for hid in host_ids}
    for t in triggers or []:
        tid = str(t.get("triggerid") or "")
        if not tid or tid not in sev_by_tid:
            continue
        token = trigger_signature_token(t.get("description"), _trigger_item_keys(t))
        raw_hosts = t.get("hosts") or []
        target_hids = []
        for h in raw_hosts:
            if isinstance(h, dict):
                try:
                    target_hids.append(int(h.get("hostid")))
                except (TypeError, ValueError):
                    pass
        if not target_hids and len(host_ids) == 1:
            target_hids = list(host_ids)
        for hid in target_hids:
            if hid not in host_token_sev:
                continue
            prev = host_token_sev[hid].get(token, "unknown")
            host_token_sev[hid][token] = _worst([prev, sev_by_tid[tid]])

    # 主机可属于多个群组：按群组分别构造 hosts 映射
    hid_to_gids: dict[int, list[int]] = {}
    for gid, hmap in hosts_by_group.items():
        for hid in hmap:
            hid_to_gids.setdefault(hid, []).append(gid)

    out: dict[int, dict] = {}
    for n in group_nodes:
        gid = getattr(n, "host_group_id", None)
        if gid is None:
            continue
        hmap = hosts_by_group.get(int(gid), {})
        hosts_payload: dict[str, dict] = {}
        for hid, hname in hmap.items():
            hosts_payload[str(hid)] = {
                "host_name": hname,
                "triggers": dict(host_token_sev.get(hid, {})),
            }
        out[n.id] = {"_group": True, "hosts": hosts_payload}
    elapsed_ms = (time.monotonic() - started) * 1000
    if elapsed_ms >= 1000:
        logger.warning("[biz] 群组实时信号采集耗时 %.0fms groups=%d hosts=%d",
                       elapsed_ms, len(group_ids), len(host_ids))
    else:
        logger.debug("[biz] 群组实时信号采集耗时 %.0fms groups=%d hosts=%d",
                     elapsed_ms, len(group_ids), len(host_ids))
    return out


async def fetch_live_trigger_signals(
    client, nodes: list[BizNode],
) -> dict[int, dict]:
    """节点所选触发器的 Zabbix 实时状态。

    - 单主机节点：{node_id: {triggerid: severity}}
    - 群组节点：{node_id: {"_group": True, "hosts": {host_id: {host_name, triggers:{token:sev}}}}}
    """
    host_nodes = [n for n in nodes if not is_group_node(n)]
    group_nodes = [n for n in nodes if is_group_node(n)]

    selected: dict[int, list[str]] = {}
    all_tids: set[str] = set()
    for n in host_nodes:
        tids = [str(t.get("triggerid") or "").strip() for t in (n.triggers or [])
                if isinstance(t, dict)]
        tids = [tid for tid in tids if tid]
        if tids:
            selected[n.id] = list(dict.fromkeys(tids))
            all_tids.update(tids)

    out: dict[int, dict] = {}
    if all_tids:
        triggers = await client.call("trigger.get", {
            "output": ["triggerid", "priority", "value"],
            "triggerids": sorted(all_tids),
            "selectItems": ["itemid"],
        })
        by_tid = {
            str(t.get("triggerid", "")): t for t in (triggers or [])
            if str(t.get("triggerid", "")) in all_tids
        }
        problem_sev = await _problem_severities(client, list(by_tid.values()))
        sev_by_tid = _trigger_severity_rows(list(by_tid.values()), problem_sev)
        for nid, tids in selected.items():
            out[nid] = {tid: sev_by_tid[tid] for tid in tids if tid in sev_by_tid}

    if group_nodes:
        try:
            out.update(await _fetch_group_live(client, group_nodes))
        except Exception as e:
            logger.warning(f"[biz] 群组节点触发器实时信号采集失败（已降级 unknown）: {e}")
    return out


def _group_trigger_signal(node: BizNode, live_node: dict | None) -> dict:
    triggers = [t for t in (node.triggers or []) if isinstance(t, dict)]
    metrics = [m for m in (node.metrics or []) if isinstance(m, dict)]
    hosts = live_node.get("hosts") if isinstance(live_node, dict) else None
    if not isinstance(hosts, dict):
        return {"severity": "unknown", "score": None, "items": {}}

    tokens = [group_trigger_token(t) for t in triggers]
    summary = host_severity_summary(hosts, tokens)
    meta = {
        "group_host_count": summary["host_count"],
        "group_abnormal_hosts": summary["abnormal_hosts"],
        "group_unknown_hosts": summary["unknown_hosts"],
    }
    if not triggers:
        return {"severity": "unknown", "score": None, "items": {}, **meta}

    trigger_values: list[str] = []
    items: dict[str, str] = {}
    for t, token in zip(triggers, tokens):
        vals = [((info.get("triggers") or {}).get(token, "unknown"))
                for info in hosts.values() if isinstance(info, dict)]
        tsev = group_worst(vals)
        trigger_values.append(tsev)
        if tsev not in SEV_RANK:
            continue
        keys = group_trigger_item_keys(t)
        for m in metrics:
            key = str(m.get("key_") or "").strip()
            if key and key in keys:
                items[key] = _worst([items.get(key, "unknown"), tsev])

    worst = group_worst(trigger_values)
    if worst == "unknown":
        return {"severity": "unknown", "score": None, "items": items, **meta}
    return {
        "severity": worst,
        "score": SEVERITY_SCORE_BY_STATUS.get(worst),
        "items": items,
        **meta,
    }


def _node_trigger_signal(node: BizNode, live_node: dict | None) -> dict:
    if is_group_node(node):
        return _group_trigger_signal(node, live_node)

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


def _node_result_signal(rows: list[InspectionResult], node: BizNode | None = None) -> dict:
    items: dict[str, str] = {}
    known: list[str] = []
    all_sevs: list[str] = []
    for r in rows:
        sev = sev_str(r.severity)
        all_sevs.append(sev)
        if sev not in SEV_RANK:
            continue
        known.append(sev)
        if r.item_key:
            items[r.item_key] = _worst([items.get(r.item_key, "unknown"), sev])

    if node is not None and is_group_node(node):
        host_sevs: dict[str, dict] = {}
        for r in rows:
            if r.host_id is None:
                continue
            bucket = host_sevs.setdefault(
                str(r.host_id), {"host_name": r.host_name or str(r.host_id), "values": []})
            bucket["values"].append(sev_str(r.severity))
        abnormal: list[str] = []
        unknown: list[str] = []
        for bucket in host_sevs.values():
            hsev = group_worst(bucket["values"])
            if hsev in ABNORMAL_SEVERITIES:
                abnormal.append(bucket["host_name"])
            elif hsev not in SEV_RANK:
                unknown.append(bucket["host_name"])
        meta = {
            "group_host_count": len(host_sevs),
            "group_abnormal_hosts": sorted(abnormal),
            "group_unknown_hosts": sorted(unknown),
        }
        worst = group_worst(all_sevs)
        if worst == "unknown":
            return {"severity": "unknown", "score": None, "items": items, **meta}
        return {
            "severity": worst,
            "score": SEVERITY_SCORE_BY_STATUS.get(worst),
            "items": items,
            **meta,
        }

    worst = _worst(known)
    if worst == "unknown":
        return {"severity": "unknown", "score": None, "items": items}
    return {"severity": worst, "score": SEVERITY_SCORE_BY_STATUS.get(worst), "items": items}


def _live_cache_key(nodes: list[BizNode], get_client) -> tuple:
    """按节点配置归一化缓存键；包含客户端解析函数，避免测试/不同凭据间串缓存。"""
    node_keys = []
    for n in sorted(nodes, key=lambda x: x.id or 0):
        triggers = []
        for t in (n.triggers or []):
            if not isinstance(t, dict):
                continue
            triggers.append((
                str(t.get("triggerid") or "").strip(),
                str(t.get("description") or "").strip(),
                tuple(sorted(normalize_item_keys(t.get("item_keys")))),
                tuple(sorted(str(i) for i in (t.get("itemids") or []) if str(i).strip())),
            ))
        node_keys.append((
            n.id,
            getattr(n, "target_type", None),
            getattr(n, "host_id", None),
            getattr(n, "host_group_id", None),
            tuple(sorted(triggers)),
        ))
    return (get_client, tuple(node_keys))


def invalidate_live_signals_cache() -> None:
    """清空实时信号缓存并递增代际，防止旧的在途采集回填过期结果。"""
    global _LIVE_CACHE_GENERATION
    _LIVE_CACHE_GENERATION += 1
    _LIVE_CACHE.clear()
    _LIVE_INFLIGHT.clear()


async def _collect_live_signals(nodes: list[BizNode], get_client) -> dict[int, dict]:
    """实际解析凭据并采集实时信号；失败上抛，由调用方决定是否缓存。"""
    try:
        client = await get_client()
    except Exception as e:
        logger.warning(f"[biz] 节点触发器实时信号凭据解析失败（已降级 unknown）: {e}")
        raise
    try:
        if hasattr(client, "__aenter__"):
            async with client as entered:
                return await fetch_live_trigger_signals(entered, nodes)
        return await fetch_live_trigger_signals(client, nodes)
    except Exception as e:
        logger.warning(f"[biz] 节点触发器实时信号采集失败（已降级 unknown）: {e}")
        raise


async def _fetch_live_and_cache(nodes: list[BizNode], get_client, cache_key: tuple,
                                generation: int, inflight_key: tuple) -> dict[int, dict]:
    started = time.monotonic()
    try:
        try:
            result = await _collect_live_signals(nodes, get_client)
        except Exception:
            # 失败不缓存，避免 Zabbix 短暂故障后长时间显示 unknown。
            return {}
        if generation == _LIVE_CACHE_GENERATION:
            _LIVE_CACHE[cache_key] = (
                time.monotonic() + LIVE_SIGNALS_CACHE_TTL_SECONDS, result)
        elapsed_ms = (time.monotonic() - started) * 1000
        if elapsed_ms >= 1000:
            logger.warning("[biz] 实时信号采集耗时 %.0fms nodes=%d", elapsed_ms, len(nodes))
        else:
            logger.debug("[biz] 实时信号采集耗时 %.0fms nodes=%d", elapsed_ms, len(nodes))
        return result
    finally:
        if _LIVE_INFLIGHT.get(inflight_key) is asyncio.current_task():
            _LIVE_INFLIGHT.pop(inflight_key, None)


async def live_signals_for_nodes(nodes: list[BizNode], get_client,
                                 *, force: bool = False) -> dict[int, dict]:
    """业务画布入口：短 TTL 缓存 + 并发去重；失败静默降级 {} 且不缓存。

    force=True 跳过缓存读取（手动刷新/保存后），但复用当前在途采集。
    """
    if not any(n.triggers for n in nodes):
        return {}
    cache_key = _live_cache_key(nodes, get_client)
    if not force:
        hit = _LIVE_CACHE.get(cache_key)
        if hit is not None:
            if hit[0] > time.monotonic():
                return hit[1]
            _LIVE_CACHE.pop(cache_key, None)
    generation = _LIVE_CACHE_GENERATION
    inflight_key = (cache_key, generation)
    task = _LIVE_INFLIGHT.get(inflight_key)
    if task is None:
        task = asyncio.create_task(_fetch_live_and_cache(
            nodes, get_client, cache_key, generation, inflight_key))
        _LIVE_INFLIGHT[inflight_key] = task
    return await asyncio.shield(task)


def build_signals(
    nodes: list[BizNode],
    live_signals: dict[int, dict] | None = None,
    node_results_by_node: dict[int, list[InspectionResult]] | None = None,
) -> dict[int, dict]:
    """节点 → 传播引擎信号 {severity, score, items, 群组元数据?}。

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
        signals[n.id] = _node_result_signal(node_results_by_node.get(n.id) or [], n)
    return signals


def compute_states(nodes: list[BizNode], edges: list[dict], signals: dict[int, dict],
                   root_ids: list[int]):
    """传播引擎 + 服务分兜底，返回 (status, states)。"""
    node_dicts = [{"id": n.id} for n in nodes]
    states = propagate(node_dicts, edges, signals)
    for nid, st in states.items():
        sig = signals.get(nid) or {}
        st.group_host_count = sig.get("group_host_count")
        st.group_abnormal_hosts = list(sig.get("group_abnormal_hosts") or [])
        st.group_unknown_hosts = list(sig.get("group_unknown_hosts") or [])
    status = chain_status(states, root_ids or [])
    if status.get("score") is None and status.get("status") in SEVERITY_SCORE_BY_STATUS:
        status = {**status, "score": SEVERITY_SCORE_BY_STATUS[status["status"]]}
    return status, states


def evaluate_chain(
    db,
    chain,
    nodes: list[BizNode],
    live_signals: dict[int, dict] | None = None,
    node_results_by_node: dict[int, list[InspectionResult]] | None = None,
    edges: list[BizEdge] | None = None,
) -> tuple[dict, dict[int, dict]]:
    """返回 (链状态, 每节点状态 dict)。edges 可传入批量查询结果，避免逐链 N+1。"""
    signals = build_signals(nodes, live_signals=live_signals,
                            node_results_by_node=node_results_by_node)
    if edges is None:
        edges = db.query(BizEdge).filter(BizEdge.chain_id == chain.id).all()
    edge_dicts = [
        {"source_id": e.source_id, "target_id": e.target_id, "strength": e.strength,
         "item_links": e.item_links or []}
        for e in edges
    ]
    status, states = compute_states(nodes, edge_dicts, signals, chain.root_node_ids or [])
    node_states = {
        nid: {
            "base": st.base, "final": st.final, "blame_path": st.blame_path,
            "score": st.score,
            "group_host_count": st.group_host_count,
            "group_abnormal_hosts": st.group_abnormal_hosts,
            "group_unknown_hosts": st.group_unknown_hosts,
        }
        for nid, st in states.items()
    }
    return status, node_states
