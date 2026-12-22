"""业务链状态传播引擎 — 沿依赖边自底向上推导节点状态。

语义（与产品定义一致）：
- 边 source→target 表示「source 的运行依赖 target」；target 故障向 source 传播。
- 节点基础状态来自所选健康触发器的实时 severity（多触发器取最重）；
  无信号 = unknown。
- 传播规则（取「自身基础状态」与「全部下游传播影响」的最严重者）：
  - 强依赖 target 为 critical/error → source 至少 critical（强依赖故障必传导）
  - 强依赖 target 为 warning → source 至少 warning
  - 弱依赖 target 故障（critical/error）→ source 降一档为 warning（降级不致命）
  - 弱依赖 target 为 warning → 不传播（弱依赖告警可容忍）
- unknown 不参与传播（无数据不等于故障，避免误染红）。
- 节点开关：
  - score_enabled=false：不参与服务分加权平均，但仍参与故障传播与链状态。
  - propagate_enabled=false：保留自身展示状态，不接收/不向其他节点传播故障，
    且不参与链状态与评分。
- 服务状态 = 参与传播的根节点状态的最严重者；
  服务分 = 参与评分节点健康分的权重加权平均（sum(score*weight)/sum(weight)）。

纯函数，无 DB/IO：输入节点/边/信号，输出每节点状态 + 根因路径。
"""

import math
from dataclasses import dataclass, field
from typing import Optional

# 状态严重度排序（数值越大越严重；unknown 特殊处理不参与传播）
SEV_RANK = {"healthy": 0, "warning": 1, "error": 2, "critical": 3}
RANK_SEV = {v: k for k, v in SEV_RANK.items()}


def aggregate_worst(values, default: str = "unknown") -> str:
    """统一最重状态口径：已知异常优先；仅剩健康但存在缺失/未知时返回 unknown。

    单主机、群组、节点巡检结果与链根节点聚合共用，避免“缺数据被健康掩盖”。
    """
    vals = [str(v or "") for v in (values or [])]
    known = [v for v in vals if v in SEV_RANK]
    if not known:
        return default
    worst = max(known, key=lambda v: SEV_RANK[v])
    if worst == "healthy" and any(v not in SEV_RANK for v in vals):
        return "unknown"
    return worst


def score_to_severity(score) -> str:
    """主机分 → 状态（全站 80/60 口径）；无分 = unknown。"""
    if score is None:
        return "unknown"
    try:
        n = float(score)
    except (TypeError, ValueError):
        return "unknown"
    from app.services.thresholds import score_thresholds
    ok, warn = score_thresholds()
    if n >= ok:
        return "healthy"
    if n >= warn:
        return "warning"
    return "critical"


@dataclass
class NodeState:
    node_id: int
    base: str = "unknown"          # 自身信号状态
    propagated: str = "unknown"    # 下游传播来的最严重状态
    final: str = "unknown"         # max(base, propagated)
    blame_path: list = field(default_factory=list)  # 根因路径 [自身, ..., 根因节点]
    score: Optional[float] = None  # 节点自身健康分（参与服务分加权平均）
    score_enabled: bool = True     # 是否参与服务分加权平均
    propagate_enabled: bool = True # 是否参与依赖传播与链状态
    weight: float = 1.0            # 服务分加权平均权重
    group_host_count: Optional[int] = None
    group_abnormal_hosts: list = field(default_factory=list)
    group_unknown_hosts: list = field(default_factory=list)


def _as_flag(value, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("0", "false", "no", "off", "")
    return bool(value)


def _as_weight(value) -> float:
    if value is None:
        return 1.0
    try:
        weight = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(weight) or weight < 0:
        return 0.0
    return weight


def node_participates_in_score(node: dict) -> bool:
    """节点是否参与服务分（与 chain_status 口径一致；不要求已有有效分）。

    展示层用它区分重点节点；服务分实际计算仍要求 score is not None。
    显式 score_participates 字段优先，便于历史快照兼容。
    """
    if not isinstance(node, dict):
        return False
    if "score_participates" in node:
        return bool(node["score_participates"])
    return (
        _as_flag(node.get("score_enabled"), True)
        and _as_flag(node.get("propagate_enabled"), True)
        and _as_weight(node.get("weight")) > 0
    )


def detect_cycle(nodes: list[dict], edges: list[dict]) -> Optional[list[int]]:
    """DAG 校验：返回环上节点 id 列表（无环返回 None）。Kahn 拓扑排序。"""
    ids = {n["id"] for n in nodes}
    indeg = {i: 0 for i in ids}
    adj: dict[int, list[int]] = {i: [] for i in ids}
    for e in edges:
        s, t = e["source_id"], e["target_id"]
        if s not in ids or t not in ids:
            continue
        adj[t].append(s)   # target 故障传向 source：传播方向 target→source
        indeg[s] += 1
    queue = [i for i in ids if indeg[i] == 0]
    seen = 0
    while queue:
        cur = queue.pop()
        seen += 1
        for nxt in adj[cur]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                queue.append(nxt)
    if seen == len(ids):
        return None
    return [i for i in ids if indeg[i] > 0]


def propagate(nodes: list[dict], edges: list[dict],
              signals: dict[int, dict]) -> dict[int, NodeState]:
    """计算每节点最终状态与根因路径（支持监控项级关联）。

    nodes: [{id, name, host_id, metrics, triggers, ...}]
    edges: [{source_id, target_id, strength, item_links?}]
           item_links=[{source_key,target_key}] 非空时为监控项级关联：
           仅当 target 的指定项故障时传导至 source 的指定项；空=节点级整体关联。
    signals: {node_id: {"severity": str, "score": float|None, "items": {key: sev}?}}
             severity 由节点所选健康触发器状态决定；items 为节点监控项逐项 severity
             （监控项级关联判定用）。
    """
    states: dict[int, NodeState] = {}
    item_sevs: dict[int, dict[str, str]] = {}   # 每节点逐监控项最终状态
    for n in nodes:
        sig = signals.get(n["id"], {})
        base = sig.get("severity", "unknown")
        if base not in SEV_RANK:
            base = "unknown"
        states[n["id"]] = NodeState(
            node_id=n["id"], base=base, score=sig.get("score"),
            score_enabled=_as_flag(n.get("score_enabled"), True),
            propagate_enabled=_as_flag(n.get("propagate_enabled"), True),
            weight=_as_weight(n.get("weight")),
            group_host_count=sig.get("group_host_count"),
            group_abnormal_hosts=list(sig.get("group_abnormal_hosts") or []),
            group_unknown_hosts=list(sig.get("group_unknown_hosts") or []),
        )
        item_sevs[n["id"]] = {k: v for k, v in (sig.get("items") or {}).items()
                              if v in SEV_RANK}

    # 依赖索引：source 的全部下游 (target, strength, item_links)
    deps: dict[int, list[tuple[int, str, list]]] = {n["id"]: [] for n in nodes}
    for e in edges:
        s, t = e["source_id"], e["target_id"]
        if s not in deps or t not in states:
            continue
        # 任一端口关闭传播：该依赖边不参与故障传导（节点仍保留自身展示状态）
        if not states[s].propagate_enabled or not states[t].propagate_enabled:
            continue
        deps[s].append((t, e.get("strength", "strong"), e.get("item_links") or []))

    # 拓扑序自底向上（先算被依赖方）：按传播方向 target→source 的逆序
    # 用 DFS 后序保证依赖先算；DAG 由 detect_cycle 前置保证
    order: list[int] = []
    visited: set[int] = set()

    def dfs(i: int):
        if i in visited:
            return
        visited.add(i)
        for t, _, _ in deps[i]:
            dfs(t)
        order.append(i)

    for n in nodes:
        dfs(n["id"])

    def _impact(trank: int, strength: str) -> int:
        """强依赖：error/critical→critical(3)，warning→warning(1)；弱依赖：致命→warning(1)。"""
        if strength == "strong":
            return 3 if trank >= 2 else (1 if trank == 1 else -1)
        return 1 if trank >= 2 else -1

    for nid in order:
        st = states[nid]
        orig_base_rank = SEV_RANK.get(st.base, -1)  # 自身原始信号（不含传导）
        worst_rank = -1
        blame: list[int] = []
        my_items = item_sevs[nid]
        for t, strength, links in deps[nid]:
            tst = states[t]
            t_items = item_sevs[t]
            if links:
                # 监控项级关联：仅指定 target 项故障时传导至对应 source 项
                for lk in links:
                    tk, sk = lk.get("target_key", ""), lk.get("source_key", "")
                    tsev = t_items.get(tk, "unknown")
                    if tsev == "unknown":
                        continue
                    impact = _impact(SEV_RANK[tsev], strength)
                    if impact < 0:
                        continue
                    # source 项状态取 max(自身, 传导)
                    cur = my_items.get(sk, "unknown")
                    if impact > SEV_RANK.get(cur, -1):
                        my_items[sk] = RANK_SEV[impact]
                    if impact > worst_rank:
                        worst_rank = impact
                        blame = list(tst.blame_path) if tst.blame_path else [t]
            else:
                # 节点级整体关联（P1 兼容）
                if tst.final == "unknown":
                    continue
                impact = _impact(SEV_RANK[tst.final], strength)
                if impact > worst_rank:
                    worst_rank = impact
                    blame = list(tst.blame_path) if tst.blame_path else [t]
        # 监控项级传导后，节点状态取逐监控项最严重（自身信号与传导合并）
        item_worst = max((SEV_RANK.get(v, -1) for v in my_items.values()), default=-1)
        if worst_rank >= 0:
            st.propagated = RANK_SEV[worst_rank]
        # final = max(自身原始信号, 监控项合并, 节点级传导)；
        # 根因归属：自身原始信号最严重 → 根因自身；否则沿传导路径
        prank = SEV_RANK.get(st.propagated, -1)
        eff_rank = max(orig_base_rank, item_worst, prank)
        if eff_rank < 0:
            st.final = "unknown"
            st.blame_path = [nid]
        elif orig_base_rank >= max(item_worst, prank):
            st.final = RANK_SEV[orig_base_rank]
            st.blame_path = [nid]
        else:
            st.final = RANK_SEV[eff_rank]
            st.blame_path = [nid] + blame if blame else [nid]
        # base 展示为合并后状态（含监控项传导），供前端逐节点着色
        if item_worst > SEV_RANK.get(st.base, -1):
            st.base = RANK_SEV[item_worst]
    return states


def chain_status(states: dict[int, NodeState], root_ids: list[int]) -> dict:
    """服务状态 = 参与传播的根节点聚合状态；服务分 = 节点分权重加权平均。

    - 根节点聚合统一走 aggregate_worst：已知异常优先；根节点全健康但存在 unknown
      时服务状态为 unknown（不把缺数据当健康），且取该 unknown 根节点作为代表。
    - 服务分只统计 score_enabled=true、propagate_enabled=true、weight>0 且有有效分的
      节点；权重为 0 等同不参与评分。全部无有效分返回 None。
    - propagate_enabled=false 的节点不参与链状态（根节点也不作为服务状态来源）。
    返回 {status, score, blame_node_id, blame_path}。
    """
    scored = [
        s for s in states.values()
        if s.score_enabled and s.propagate_enabled and s.weight > 0 and s.score is not None
    ]
    total_weight = sum(s.weight for s in scored)
    service_score = (
        round(sum(float(s.score) * s.weight for s in scored) / total_weight, 1)
        if total_weight > 0 else None
    )
    roots = [
        states[i] for i in root_ids
        if i in states and states[i].propagate_enabled
    ]
    if not roots:
        return {"status": "unknown", "score": service_score,
                "blame_node_id": None, "blame_path": []}
    overall = aggregate_worst([s.final for s in roots])
    candidates = [s for s in roots if s.final == overall]
    if not candidates:
        # 理论不可达；兜底取 unknown 根节点，避免返回值与根节点状态脱节。
        candidates = [s for s in roots if s.final not in SEV_RANK] or roots
    # 同状态时主机分最低者为先（短板代表故障根因）
    worst = min(candidates, key=lambda s: s.score if s.score is not None else 101)
    path = worst.blame_path or [worst.node_id]
    return {
        "status": overall,
        "score": service_score,
        "blame_node_id": path[-1],
        "blame_path": path,
    }
