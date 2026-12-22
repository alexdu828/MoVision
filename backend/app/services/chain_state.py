"""业务链状态统一口径：业务画布与业务链报告共用。

节点基础状态直接来自节点所选 Zabbix 触发器，节点分纳入所选监控项：
- 单主机节点：按 triggerid 取实时状态；监控项级关联用触发器关联 itemid/item key 与节点所选监控项匹配。
- 主机群组节点：按群组展开每台主机，用触发器签名（description + 关联 item key）匹配；
  节点状态取组内全部主机、全部已选触发器的最严重状态；缺失主机/触发器映射记 unknown，
  不把缺数据当作健康。
- 节点分 = 关联监控项（同 key 取最重）与未覆盖触发器的有效严重度平均；unknown 跳过。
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
from app.services.biz_propagation import (
    SEV_RANK,
    aggregate_worst,
    chain_status,
    propagate,
)

logger = logging.getLogger(__name__)

# 实时状态短 TTL 缓存：同一链/同一节点配置的列表、详情、轮询共享结果，降低 Zabbix 压力。
# 失败结果不缓存；保存/删除或手动刷新时通过 force/失效绕开。
LIVE_SIGNALS_CACHE_TTL_SECONDS = 8.0
_LIVE_CACHE: dict[tuple, tuple[float, dict]] = {}
_LIVE_INFLIGHT: dict[tuple, asyncio.Task] = {}
_LIVE_CACHE_GENERATION = 0
# 每缓存键的代际：force 刷新会递增，防止更早启动的普通采集回填旧结果。
_LIVE_CACHE_EPOCH: dict[tuple, int] = {}

# 状态 → 节点分（与 health_scorer.SEVERITY_SCORE 同口径）
SEVERITY_SCORE_BY_STATUS = {"healthy": 100, "warning": 60, "error": 30, "critical": 0}

# Zabbix trigger severity → 本系统 severity（0未分类/1信息→healthy，2警告→warning，
# 3一般→error，4严重/5灾难→critical）
ZBX_SEV_MAP = {0: "healthy", 1: "healthy", 2: "warning", 3: "error", 4: "critical", 5: "critical"}


def sev_str(s) -> str:
    return s.value if isinstance(s, Severity) else str(s)


def _worst(values, default="unknown") -> str:
    return aggregate_worst(values, default=default)


def _merge_severity(prev, sev) -> str:
    """同键多触发器/多监控项聚合；无历史值时不注入 unknown 哨兵。"""
    return aggregate_worst([prev, sev]) if prev is not None else str(sev or "unknown")


def _average_numbers(values) -> float | None:
    vals = [float(v) for v in values if v is not None]
    if not vals:
        return None
    return round(sum(vals) / len(vals), 1)


def _metric_maps(metrics: list[dict]) -> tuple[dict[str, str], dict[str, dict]]:
    """节点监控项索引：itemid→key、key→metric。"""
    by_itemid: dict[str, str] = {}
    by_key: dict[str, dict] = {}
    for m in metrics:
        if not isinstance(m, dict):
            continue
        key = str(m.get("key_") or "").strip()
        iid = str(m.get("itemid") or "").strip()
        if key:
            by_key[key] = m
        if iid and key:
            by_itemid[iid] = key
    return by_itemid, by_key


def _linked_metric_keys(trigger: dict, by_itemid: dict[str, str],
                        by_key: dict[str, dict], *, group: bool = False) -> set[str]:
    """触发器实际关联到的节点监控项 key；兼容 itemids 与 item_keys。"""
    raw_keys = (group_trigger_item_keys(trigger) if group
                else _trigger_item_keys(trigger))
    keys = {k for k in normalize_item_keys(raw_keys) if k in by_key}
    for iid in _trigger_itemids(trigger):
        key = by_itemid.get(iid)
        if key:
            keys.add(key)
    return keys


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
        val = str(t.get("value"))
        if val == "1":
            raw_sev = problem_sev.get(tid)
            if raw_sev is None:
                # Zabbix 已报告当前故障但没有对应 problem 记录：严重度未知，不能
                # 回退配置 priority 冒充当前严重度，更不能当作健康。
                sev_by_tid[tid] = "unknown"
            else:
                sev_by_tid[tid] = ZBX_SEV_MAP.get(raw_sev, "unknown")
        elif val == "0":
            sev_by_tid[tid] = "healthy"
        else:
            sev_by_tid[tid] = "unknown"
    return sev_by_tid


PROBLEM_QUERY_BATCH_SIZE = 500


async def _problem_severities(client, triggers: list[dict]) -> dict[str, int]:
    """按 trigger 分批查询当前问题严重度，避免 problem.get 固定 1000 截断。"""
    problem_tids = [str(t.get("triggerid") or "") for t in triggers or []
                    if str(t.get("triggerid") or "") and str(t.get("value")) == "1"]
    if not problem_tids:
        return {}
    problem_sev: dict[str, int] = {}
    unique_tids = list(dict.fromkeys(problem_tids))
    for start in range(0, len(unique_tids), PROBLEM_QUERY_BATCH_SIZE):
        batch = unique_tids[start:start + PROBLEM_QUERY_BATCH_SIZE]
        problems = await client.call("problem.get", {
            "output": ["objectid", "severity"],
            "objectids": batch,
            "recent": False,
            "limit": len(batch),
        })
        for p in problems or []:
            tid = str(p.get("objectid", ""))
            if tid not in batch:
                continue
            try:
                sev = int(p.get("severity", 0))
            except (TypeError, ValueError):
                sev = 0
            problem_sev[tid] = max(problem_sev.get(tid, -1), sev)
    return problem_sev


async def _fetch_group_live(
    client, group_nodes: list[BizNode],
) -> tuple[dict[int, dict], list[str]]:
    """群组节点实时信号：展开每台启用主机，按触发器签名匹配各主机触发器。

    返回 (信号, 错误列表)。禁用主机（Zabbix status=1）不参与巡检与状态计算；
    任一主机群组/触发器查询失败时保留可确定部分并返回明确错误。
    """
    group_ids = sorted({int(n.host_group_id) for n in group_nodes
                        if getattr(n, "host_group_id", None) is not None})
    if not group_ids:
        return {}, []

    started = time.monotonic()
    errors: list[str] = []

    async def _group_hosts(gid: int):
        return gid, await client.call("host.get", {
            "output": ["hostid", "host", "name", "status"],
            "groupids": [gid],
            "sortfield": "host",
        })

    # 多群组主机清单并发拉取；单群组失败不阻断其他群组。
    rows = await asyncio.gather(*[_group_hosts(gid) for gid in group_ids],
                                return_exceptions=True)
    hosts_by_group: dict[int, dict[int, str]] = {gid: {} for gid in group_ids}
    host_ids: set[int] = set()
    failed_groups: set[int] = set()
    for gid, item in zip(group_ids, rows):
        if isinstance(item, Exception):
            failed_groups.add(gid)
            errors.append(f"主机群组 #{gid} 主机清单采集失败: {item}")
            continue
        _, host_rows = item
        hmap: dict[int, str] = {}
        for h in host_rows or []:
            if str(h.get("status")) == "1":
                continue
            try:
                hid = int(h.get("hostid"))
            except (TypeError, ValueError):
                continue
            hmap[hid] = str(h.get("name") or h.get("host") or hid)
            host_ids.add(hid)
        hosts_by_group[gid] = hmap

    def _empty_payload() -> dict[int, dict]:
        return {
            n.id: {"_group": True, "hosts": {}}
            for n in group_nodes
            if getattr(n, "host_group_id", None) is not None
        }

    if not host_ids:
        return _empty_payload(), errors

    try:
        triggers = await client.call("trigger.get", {
            "output": ["triggerid", "description", "priority", "value"],
            "hostids": sorted(host_ids),
            "selectItems": ["itemid", "key_"],
            "selectHosts": ["hostid"],
            "sortfield": "priority",
            "sortorder": "DESC",
        })
    except Exception as e:
        errors.append(f"群组节点实时触发器采集失败: {e}")
        return _empty_payload(), errors
    try:
        problem_sev = await _problem_severities(client, triggers or [])
    except Exception as e:
        # 保留 value=0 的健康判断；活动触发器无 problem 严重度将落 unknown。
        errors.append(f"群组节点问题严重度采集失败: {e}")
        problem_sev = {}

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
            prev = host_token_sev[hid].get(token)
            host_token_sev[hid][token] = _merge_severity(prev, sev_by_tid[tid])

    out: dict[int, dict] = _empty_payload()
    for n in group_nodes:
        gid = getattr(n, "host_group_id", None)
        if gid is None or int(gid) in failed_groups:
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
    return out, errors


async def fetch_live_trigger_signals_detailed(
    client, nodes: list[BizNode],
) -> tuple[dict[int, dict], list[str]]:
    """节点所选触发器的 Zabbix 实时状态，并返回采集错误列表。

    - 单主机节点：{node_id: {triggerid: severity}}；缺失的所选触发器保留 unknown。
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
    errors: list[str] = []
    if all_tids:
        try:
            triggers = await client.call("trigger.get", {
                "output": ["triggerid", "priority", "value"],
                "triggerids": sorted(all_tids),
                "selectItems": ["itemid"],
            })
        except Exception as e:
            errors.append(f"单主机节点实时触发器采集失败: {e}")
            for nid, tids in selected.items():
                out[nid] = {tid: "unknown" for tid in tids}
        else:
            by_tid = {
                str(t.get("triggerid", "")): t for t in (triggers or [])
                if str(t.get("triggerid", "")) in all_tids
            }
            try:
                problem_sev = await _problem_severities(client, list(by_tid.values()))
            except Exception as e:
                # 保留 value=0 的健康判断；活动触发器无 problem 严重度将落 unknown。
                errors.append(f"单主机节点问题严重度采集失败: {e}")
                problem_sev = {}
            sev_by_tid = _trigger_severity_rows(list(by_tid.values()), problem_sev)
            for nid, tids in selected.items():
                out[nid] = {tid: sev_by_tid.get(tid, "unknown") for tid in tids}

    if group_nodes:
        group_out, group_errors = await _fetch_group_live(client, group_nodes)
        out.update(group_out)
        errors.extend(group_errors)

    if errors:
        logger.warning("[biz] 触发器实时信号采集存在错误: %s", "；".join(errors))
    return out, errors


async def fetch_live_trigger_signals(
    client, nodes: list[BizNode],
) -> dict[int, dict]:
    """兼容入口：返回实时信号（错误已由 detailed 版本记录日志）。"""
    out, _ = await fetch_live_trigger_signals_detailed(client, nodes)
    return out


def _group_node_score(triggers: list[dict], tokens: list[str],
                      metrics: list[dict], hosts: dict) -> float | None:
    """群组节点评分：逐主机计算「关联监控项 + 未覆盖触发器」平均分，再对主机取平均。"""
    by_itemid, by_key = _metric_maps(metrics)
    trigger_meta = [
        (token, _linked_metric_keys(t, by_itemid, by_key, group=True))
        for t, token in zip(triggers, tokens)
    ]
    host_scores: list[float] = []
    for info in hosts.values():
        if not isinstance(info, dict):
            continue
        tmap = info.get("triggers") or {}
        linked: dict[str, list[str]] = {}
        uncovered: list[str] = []
        for token, keys in trigger_meta:
            sev = tmap.get(token, "unknown")
            if sev not in SEV_RANK:
                sev = "unknown"
            if keys:
                for key in keys:
                    linked.setdefault(key, []).append(sev)
            else:
                uncovered.append(sev)
        units: list[float] = []
        for sevs in linked.values():
            msev = group_worst(sevs)
            if msev in SEVERITY_SCORE_BY_STATUS:
                units.append(SEVERITY_SCORE_BY_STATUS[msev])
        units.extend(SEVERITY_SCORE_BY_STATUS[s] for s in uncovered
                     if s in SEVERITY_SCORE_BY_STATUS)
        host_score = _average_numbers(units)
        if host_score is not None:
            host_scores.append(host_score)
    return _average_numbers(host_scores)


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
                items[key] = _merge_severity(items.get(key), tsev)

    worst = group_worst(trigger_values)
    return {
        "severity": worst,
        "score": _group_node_score(triggers, tokens, metrics, hosts),
        "items": items,
        **meta,
    }


def _node_trigger_signal(node: BizNode, live_node: dict | None) -> dict:
    if is_group_node(node):
        return _group_trigger_signal(node, live_node)

    triggers = [t for t in (node.triggers or []) if isinstance(t, dict)]
    metrics = [m for m in (node.metrics or []) if isinstance(m, dict)]
    if not triggers:
        return {"severity": "unknown", "score": None, "items": {}}
    if not isinstance(live_node, dict):
        live_node = {}

    by_itemid, by_key = _metric_maps(metrics)
    values: list[str] = []
    items: dict[str, str] = {}
    linked: dict[str, list[str]] = {}
    uncovered: list[str] = []
    for t in triggers:
        tid = str(t.get("triggerid") or "").strip()
        sev = live_node.get(tid) if tid else "unknown"
        if sev not in SEV_RANK:
            sev = "unknown"
        values.append(sev)
        keys = _linked_metric_keys(t, by_itemid, by_key)
        if keys:
            for key in keys:
                linked.setdefault(key, []).append(sev)
        else:
            uncovered.append(sev)

    units: list[float] = []
    for key, sevs in linked.items():
        msev = aggregate_worst(sevs)
        items[key] = _merge_severity(items.get(key), msev)
        if msev in SEVERITY_SCORE_BY_STATUS:
            units.append(SEVERITY_SCORE_BY_STATUS[msev])
    units.extend(SEVERITY_SCORE_BY_STATUS[s] for s in uncovered
                 if s in SEVERITY_SCORE_BY_STATUS)
    worst = aggregate_worst(values)
    return {"severity": worst, "score": _average_numbers(units), "items": items}


def node_trigger_linked_keys(node: BizNode | None) -> set[str]:
    if node is None:
        return set()
    keys: set[str] = set()
    metrics = [m for m in (node.metrics or []) if isinstance(m, dict)]
    for t in (node.triggers or []):
        if not isinstance(t, dict):
            continue
        if is_group_node(node):
            keys.update(group_trigger_item_keys(t))
        else:
            keys.update(normalize_item_keys(t.get("item_keys")))
            t_itemids = _trigger_itemids(t)
            if t_itemids:
                for m in metrics:
                    iid = str(m.get("itemid") or "").strip()
                    key = str(m.get("key_") or "").strip()
                    if iid and key and iid in t_itemids:
                        keys.add(key)
    return keys


def node_signal_results(rows: list[InspectionResult], node: BizNode | None) -> list[InspectionResult]:
    """筛选影响节点状态的巡检结果：仅已关联所选触发器的结果。

    未关联监控项的 zabbix_item 行保留用于报告明细展示，但不污染节点状态；
    额外 zabbix_trigger 行始终参与（避免已选触发器异常被忽略）。
    """
    if node is None:
        return list(rows)
    linked = node_trigger_linked_keys(node)
    out: list[InspectionResult] = []
    for r in rows:
        if str(getattr(r, "check_type", "") or "") == "zabbix_trigger":
            out.append(r)
            continue
        key = str(getattr(r, "item_key", "") or "").strip()
        if key and key in linked:
            out.append(r)
    return out


def _result_score_units(item_sevs: dict[str, str], trigger_sevs: list[str],
                        other_sevs: list[str] | None = None) -> float | None:
    units: list[float] = [
        SEVERITY_SCORE_BY_STATUS[s] for s in item_sevs.values()
        if s in SEVERITY_SCORE_BY_STATUS
    ]
    units.extend(SEVERITY_SCORE_BY_STATUS[s] for s in trigger_sevs
                 if s in SEVERITY_SCORE_BY_STATUS)
    units.extend(SEVERITY_SCORE_BY_STATUS[s] for s in (other_sevs or [])
                 if s in SEVERITY_SCORE_BY_STATUS)
    return _average_numbers(units)


def _node_result_signal(rows: list[InspectionResult], node: BizNode | None = None) -> dict:
    rows = node_signal_results(rows, node)
    items: dict[str, str] = {}
    all_sevs: list[str] = []
    for r in rows:
        sev = sev_str(r.severity)
        if sev not in SEV_RANK:
            sev = "unknown"
        all_sevs.append(sev)
        if sev not in SEV_RANK:
            continue
        if r.item_key:
            items[r.item_key] = _merge_severity(items.get(r.item_key), sev)

    if node is not None and is_group_node(node):
        host_sevs: dict[str, dict] = {}
        for r in rows:
            if r.host_id is None:
                continue
            bucket = host_sevs.setdefault(
                str(r.host_id), {
                    "host_name": r.host_name or str(r.host_id),
                    "values": [], "item_sevs": {}, "trigger_sevs": [], "other_sevs": [],
                })
            sev = sev_str(r.severity)
            if sev not in SEV_RANK:
                sev = "unknown"
            bucket["values"].append(sev)
            if str(getattr(r, "check_type", "") or "") == "zabbix_trigger":
                bucket["trigger_sevs"].append(sev)
            else:
                key = str(getattr(r, "item_key", "") or "").strip()
                if key:
                    bucket["item_sevs"][key] = _merge_severity(
                        bucket["item_sevs"].get(key), sev)
                else:
                    bucket["other_sevs"].append(sev)
        abnormal: list[str] = []
        unknown: list[str] = []
        host_scores: list[float] = []
        for bucket in host_sevs.values():
            hsev = group_worst(bucket["values"])
            if hsev in ABNORMAL_SEVERITIES:
                abnormal.append(bucket["host_name"])
            elif hsev not in SEV_RANK:
                unknown.append(bucket["host_name"])
            hscore = _result_score_units(
                bucket["item_sevs"], bucket["trigger_sevs"], bucket["other_sevs"])
            if hscore is not None:
                host_scores.append(hscore)
        meta = {
            "group_host_count": len(host_sevs),
            "group_abnormal_hosts": sorted(abnormal),
            "group_unknown_hosts": sorted(unknown),
        }
        worst = group_worst(all_sevs)
        return {
            "severity": worst,
            "score": _average_numbers(host_scores),
            "items": items,
            **meta,
        }

    item_score_sevs: dict[str, str] = {}
    trigger_sevs: list[str] = []
    other_sevs: list[str] = []
    for r in rows:
        sev = sev_str(r.severity)
        if sev not in SEV_RANK:
            sev = "unknown"
        if str(getattr(r, "check_type", "") or "") == "zabbix_trigger":
            trigger_sevs.append(sev)
            continue
        key = str(getattr(r, "item_key", "") or "").strip()
        if key:
            item_score_sevs[key] = _merge_severity(item_score_sevs.get(key), sev)
        else:
            other_sevs.append(sev)
    worst = aggregate_worst(all_sevs)
    return {
        "severity": worst,
        "score": _result_score_units(item_score_sevs, trigger_sevs, other_sevs),
        "items": items,
    }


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
        metrics = tuple(sorted(
            (str(m.get("itemid") or "").strip(), str(m.get("key_") or "").strip())
            for m in (n.metrics or []) if isinstance(m, dict)
        ))
        node_keys.append((
            n.id,
            getattr(n, "target_type", None),
            getattr(n, "host_id", None),
            getattr(n, "host_group_id", None),
            tuple(sorted(triggers)),
            metrics,
        ))
    return (get_client, tuple(node_keys))


def invalidate_live_signals_cache() -> None:
    """清空实时信号缓存并递增代际，防止旧的在途采集回填过期结果。"""
    global _LIVE_CACHE_GENERATION
    _LIVE_CACHE_GENERATION += 1
    _LIVE_CACHE.clear()
    _LIVE_INFLIGHT.clear()
    _LIVE_CACHE_EPOCH.clear()


async def _collect_live_signals(
    nodes: list[BizNode], get_client,
) -> tuple[dict[int, dict], list[str]]:
    """实际解析凭据并采集实时信号；凭据失败上抛，采集错误随信号返回。"""
    client = await get_client()
    if hasattr(client, "__aenter__"):
        async with client as entered:
            return await fetch_live_trigger_signals_detailed(entered, nodes)
    return await fetch_live_trigger_signals_detailed(client, nodes)


async def _fetch_live_and_cache(
    nodes: list[BizNode], get_client, cache_key: tuple,
    generation: int, inflight_key: tuple, epoch: int,
) -> tuple[dict[int, dict], str | None]:
    started = time.monotonic()
    try:
        try:
            result, errors = await _collect_live_signals(nodes, get_client)
        except Exception as e:
            logger.warning("[biz] 节点触发器实时信号凭据/采集失败（已降级 unknown）: %s", e)
            return {}, f"实时状态采集失败: {e}"
        error_text = "；".join(errors) if errors else None
        if (error_text is None and generation == _LIVE_CACHE_GENERATION
                and epoch == _LIVE_CACHE_EPOCH.get(cache_key, 0)):
            _LIVE_CACHE[cache_key] = (
                time.monotonic() + LIVE_SIGNALS_CACHE_TTL_SECONDS, result)
        elapsed_ms = (time.monotonic() - started) * 1000
        if elapsed_ms >= 1000:
            logger.warning("[biz] 实时信号采集耗时 %.0fms nodes=%d", elapsed_ms, len(nodes))
        else:
            logger.debug("[biz] 实时信号采集耗时 %.0fms nodes=%d", elapsed_ms, len(nodes))
        return result, error_text
    finally:
        if _LIVE_INFLIGHT.get(inflight_key) is asyncio.current_task():
            _LIVE_INFLIGHT.pop(inflight_key, None)


async def live_signals_for_nodes_detailed(
    nodes: list[BizNode], get_client, *, force: bool = False,
) -> tuple[dict[int, dict], str | None]:
    """业务画布入口：短 TTL 缓存 + 普通请求并发去重；返回 (信号, 错误信息)。

    失败/部分失败不缓存，避免 Zabbix 短暂故障后长时间显示旧值或 unknown。
    force=True 强制启动独立采集（手动刷新/保存后），不复用旧的在途任务，
    并丢弃旧缓存，防止旧任务回填过期结果。
    """
    if not any(n.triggers for n in nodes):
        return {}, None
    cache_key = _live_cache_key(nodes, get_client)
    if force:
        _LIVE_CACHE.pop(cache_key, None)
        _LIVE_CACHE_EPOCH[cache_key] = _LIVE_CACHE_EPOCH.get(cache_key, 0) + 1
    else:
        hit = _LIVE_CACHE.get(cache_key)
        if hit is not None:
            if hit[0] > time.monotonic():
                return hit[1], None
            _LIVE_CACHE.pop(cache_key, None)
    generation = _LIVE_CACHE_GENERATION
    epoch = _LIVE_CACHE_EPOCH.get(cache_key, 0)
    inflight_key = (cache_key, generation)
    task = None if force else _LIVE_INFLIGHT.get(inflight_key)
    if task is None:
        task = asyncio.create_task(_fetch_live_and_cache(
            nodes, get_client, cache_key, generation, inflight_key, epoch))
        _LIVE_INFLIGHT[inflight_key] = task
    return await asyncio.shield(task)


async def live_signals_for_nodes(nodes: list[BizNode], get_client,
                                 *, force: bool = False) -> dict[int, dict]:
    """兼容入口：返回实时信号（错误由 detailed 版本提供）。"""
    signals, _ = await live_signals_for_nodes_detailed(nodes, get_client, force=force)
    return signals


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


def effective_root_ids(nodes: list[BizNode], edges: list[dict],
                       root_ids: list[int] | None) -> list[int]:
    """已配置根节点优先；未配置时按无上游依赖的入口节点自动判定服务状态。"""
    node_ids = {n.id for n in nodes}
    valid = [rid for rid in (root_ids or []) if rid in node_ids]
    if valid:
        return valid
    if not node_ids:
        return []
    targets = {
        e.get("target_id") for e in (edges or [])
        if e.get("source_id") in node_ids and e.get("target_id") in node_ids
    }
    inferred = [n.id for n in nodes if n.id not in targets]
    return inferred or [n.id for n in nodes]


def compute_states(nodes: list[BizNode], edges: list[dict], signals: dict[int, dict],
                   root_ids: list[int]):
    """传播引擎 + 节点加权平均服务分，返回 (status, states)。"""
    node_dicts = [{
        "id": n.id,
        "score_enabled": getattr(n, "score_enabled", True),
        "propagate_enabled": getattr(n, "propagate_enabled", True),
        "weight": getattr(n, "weight", 1.0),
    } for n in nodes]
    states = propagate(node_dicts, edges, signals)
    for nid, st in states.items():
        sig = signals.get(nid) or {}
        st.group_host_count = sig.get("group_host_count")
        st.group_abnormal_hosts = list(sig.get("group_abnormal_hosts") or [])
        st.group_unknown_hosts = list(sig.get("group_unknown_hosts") or [])
    status = chain_status(states, effective_root_ids(nodes, edges, root_ids))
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
            "score_enabled": st.score_enabled,
            "propagate_enabled": st.propagate_enabled,
            "weight": st.weight,
            "group_host_count": st.group_host_count,
            "group_abnormal_hosts": st.group_abnormal_hosts,
            "group_unknown_hosts": st.group_unknown_hosts,
        }
        for nid, st in states.items()
    }
    return status, node_states
