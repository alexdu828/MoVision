"""业务链状态传播引擎 — 沿依赖边自底向上推导节点状态。

语义（与产品定义一致）：
- 边 source→target 表示「source 的运行依赖 target」；target 故障向 source 传播。
- 设备节点基础状态来自巡检结果（主机分 80/60 判级，与全站口径一致）；
  应用节点基础状态来自绑定检查项 severity；无信号 = unknown。
- 传播规则（取「自身基础状态」与「全部下游传播影响」的最严重者）：
  - 强依赖 target 为 critical/error → source 至少 critical（强依赖故障必传导）
  - 强依赖 target 为 warning → source 至少 warning
  - 弱依赖 target 故障（critical/error）→ source 降一档为 warning（降级不致命）
  - 弱依赖 target 为 warning → 不传播（弱依赖告警可容忍）
- unknown 不参与传播（无数据不等于故障，避免误染红）。
- 服务状态 = 根节点状态的最严重者；服务分 = 根节点绑定主机分的短板值（min）。

纯函数，无 DB/IO：输入节点/边/信号，输出每节点状态 + 根因路径。
"""

from dataclasses import dataclass, field
from typing import Optional

# 状态严重度排序（数值越大越严重；unknown 特殊处理不参与传播）
SEV_RANK = {"healthy": 0, "warning": 1, "error": 2, "critical": 3}
RANK_SEV = {v: k for k, v in SEV_RANK.items()}


def score_to_severity(score) -> str:
    """主机分 → 状态（全站 80/60 口径）；无分 = unknown。"""
    if score is None:
        return "unknown"
    try:
        n = float(score)
    except (TypeError, ValueError):
        return "unknown"
    if n >= 80:
        return "healthy"
    if n >= 60:
        return "warning"
    return "critical"


@dataclass
class NodeState:
    node_id: int
    base: str = "unknown"          # 自身信号状态
    propagated: str = "unknown"    # 下游传播来的最严重状态
    final: str = "unknown"         # max(base, propagated)
    blame_path: list = field(default_factory=list)  # 根因路径 [自身, ..., 根因节点]
    score: Optional[float] = None  # 设备节点主机分（服务短板计分用）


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
    """计算每节点最终状态与根因路径。

    nodes: [{id, node_type, ...}]
    edges: [{source_id, target_id, strength}]
    signals: {node_id: {"severity": str, "score": float|None}}
             设备节点传主机分判级后的 severity + score；应用节点传检查项最严重 severity。
    """
    states: dict[int, NodeState] = {}
    for n in nodes:
        sig = signals.get(n["id"], {})
        base = sig.get("severity", "unknown")
        if base not in SEV_RANK:
            base = "unknown"
        states[n["id"]] = NodeState(node_id=n["id"], base=base, score=sig.get("score"))

    # 依赖索引：source 的全部下游 (target, strength)
    deps: dict[int, list[tuple[int, str]]] = {n["id"]: [] for n in nodes}
    for e in edges:
        s, t = e["source_id"], e["target_id"]
        if s in deps and t in states:
            deps[s].append((t, e.get("strength", "strong")))

    # 拓扑序自底向上（先算被依赖方）：按传播方向 target→source 的逆序
    # 用 DFS 后序保证依赖先算；DAG 由 detect_cycle 前置保证
    order: list[int] = []
    visited: set[int] = set()

    def dfs(i: int):
        if i in visited:
            return
        visited.add(i)
        for t, _ in deps[i]:
            dfs(t)
        order.append(i)

    for n in nodes:
        dfs(n["id"])

    for nid in order:
        st = states[nid]
        worst_rank = -1
        blame: list[int] = []
        for t, strength in deps[nid]:
            tst = states[t]
            if tst.final == "unknown":
                continue  # 无数据不传播
            trank = SEV_RANK[tst.final]
            if strength == "strong":
                # 强依赖：error/critical 一律视为致命传导到 critical；warning 传 warning
                impact = 3 if trank >= 2 else (1 if trank == 1 else -1)
            else:
                # 弱依赖：致命故障降一档为 warning；warning 不传播
                impact = 1 if trank >= 2 else -1
            if impact > worst_rank:
                worst_rank = impact
                # tst.blame_path 已含 t 自身，避免重复拼接
                blame = list(tst.blame_path) if tst.blame_path else [t]
        if worst_rank >= 0:
            st.propagated = RANK_SEV[worst_rank]
        # final = max(base, propagated)；根因路径跟随最终状态的来源：
        # 自身更严重 → 根因是自身；传播更严重 → 根因沿下游路径
        brank = SEV_RANK.get(st.base, -1)
        prank = SEV_RANK.get(st.propagated, -1)
        if max(brank, prank) < 0:
            st.final = "unknown"
            st.blame_path = [nid]
        elif brank >= prank:
            st.final = st.base
            st.blame_path = [nid]
        else:
            st.final = st.propagated
            st.blame_path = [nid] + blame
    return states


def chain_status(states: dict[int, NodeState], root_ids: list[int]) -> dict:
    """服务状态 = 根节点最严重者；服务分 = 根因路径上主机分的短板（min）。

    分数沿根因路径取（而非仅根节点）：根是应用节点无主机分时，
    分数取传导路径上设备节点的最差值，与状态语义一致。
    返回 {status, score, blame_node_id, blame_path}。
    """
    roots = [states[i] for i in root_ids if i in states]
    if not roots:
        return {"status": "unknown", "score": None, "blame_node_id": None, "blame_path": []}
    # 最严重状态优先；同级时主机分最低者为先（短板代表服务）
    worst = max(roots, key=lambda s: (SEV_RANK.get(s.final, -1),
                                      -(s.score if s.score is not None else 101)))
    path = worst.blame_path or [worst.node_id]
    # 服务分 = 全部根节点主机分短板 与 根因路径设备分 的最小值
    root_scores = [s.score for s in roots if s.score is not None]
    path_scores = [states[i].score for i in path if i in states and states[i].score is not None]
    all_scores = root_scores + path_scores
    return {
        "status": worst.final,
        "score": min(all_scores) if all_scores else None,
        "blame_node_id": path[-1],
        "blame_path": path,
    }