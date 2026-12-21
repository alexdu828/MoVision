"""业务链状态传播引擎单元测试（规则先于 UI 锁死）。

覆盖：强/弱依赖传播、unknown 不染红、多级传导、根因路径、
服务短板计分、DAG 环检测、主机分判级口径。
"""

from types import SimpleNamespace

from app.services.biz_propagation import (
    aggregate_worst, propagate, chain_status, detect_cycle, score_to_severity,
)
from app.services.chain_state import compute_states, effective_root_ids


def _nodes(*ids):
    return [{"id": i} for i in ids]


def _edge(s, t, strength="strong"):
    return {"source_id": s, "target_id": t, "strength": strength}


def _sig(sev, score=None):
    return {"severity": sev, "score": score}


# ─── 主机分判级（全站 80/60 口径）─────────────────────────


def test_score_to_severity():
    assert score_to_severity(90) == "healthy"
    assert score_to_severity(85) == "healthy"
    assert score_to_severity(84) == "warning"
    assert score_to_severity(60) == "warning"
    assert score_to_severity(59) == "critical"
    assert score_to_severity(None) == "unknown"


# ─── 强依赖传播 ───────────────────────────────────────────


def test_strong_critical_propagates():
    # 1(应用) 依赖 2(数据库)；数据库 critical → 应用 critical
    states = propagate(_nodes(1, 2), [_edge(1, 2)], {2: _sig("critical", 30)})
    assert states[2].final == "critical"
    assert states[1].final == "critical"
    assert states[1].blame_path == [1, 2]


def test_strong_error_propagates_as_critical():
    states = propagate(_nodes(1, 2), [_edge(1, 2)], {2: _sig("error")})
    assert states[1].final == "critical"  # 强依赖 error 也致命


def test_strong_warning_propagates_warning():
    states = propagate(_nodes(1, 2), [_edge(1, 2)], {2: _sig("warning")})
    assert states[1].final == "warning"


def test_multi_level_propagation():
    # 1 ← 2 ← 3（1 依赖 2，2 依赖 3）；3 critical → 全链 critical
    states = propagate(_nodes(1, 2, 3), [_edge(1, 2), _edge(2, 3)], {3: _sig("critical", 20)})
    assert states[1].final == "critical"
    assert states[1].blame_path == [1, 2, 3]


def test_healthy_dependency_no_effect():
    states = propagate(_nodes(1, 2), [_edge(1, 2)], {2: _sig("healthy", 95)})
    assert states[1].final == "unknown"  # 自身无信号，下游健康不染色


# ─── 弱依赖传播 ───────────────────────────────────────────


def test_weak_critical_degrades_to_warning():
    states = propagate(_nodes(1, 2), [_edge(1, 2, "weak")], {2: _sig("critical")})
    assert states[1].final == "warning"  # 弱依赖致命故障降级不致命


def test_weak_warning_not_propagated():
    states = propagate(_nodes(1, 2), [_edge(1, 2, "weak")], {2: _sig("warning")})
    assert states[1].final == "unknown"  # 弱依赖告警可容忍


# ─── unknown 不染红 ───────────────────────────────────────


def test_unknown_dependency_not_propagated():
    states = propagate(_nodes(1, 2), [_edge(1, 2)], {})  # 2 无数据
    assert states[1].final == "unknown"
    assert states[2].final == "unknown"


# ─── 自身状态与传播取最严重 ───────────────────────────────


def test_self_worse_than_propagated():
    # 自身 critical，下游 warning → 仍 critical，根因是自身
    states = propagate(_nodes(1, 2), [_edge(1, 2)], {1: _sig("critical"), 2: _sig("warning")})
    assert states[1].final == "critical"
    assert states[1].blame_path == [1]


def test_multiple_deps_worst_wins():
    # 1 依赖 2(warning) 和 3(critical) → critical，根因 3
    states = propagate(_nodes(1, 2, 3), [_edge(1, 2), _edge(1, 3)],
                       {2: _sig("warning"), 3: _sig("critical")})
    assert states[1].final == "critical"
    assert states[1].blame_path == [1, 3]


# ─── 服务状态与短板计分 ───────────────────────────────────


def test_chain_status_worst_root():
    states = propagate(_nodes(1, 2, 3), [_edge(1, 3)], {3: _sig("critical", 30)})
    states[2].base = states[2].final = "healthy"
    states[2].score = 95
    st = chain_status(states, [1, 2])
    assert st["status"] == "critical"
    assert st["score"] == 30  # 短板：根节点主机分 min（1 无分，2=95，但 1 传导 critical 无分）
    assert st["blame_node_id"] == 3


def test_chain_status_score_min():
    states = propagate(_nodes(1, 2), [], {1: _sig("healthy", 90), 2: _sig("healthy", 85)})
    st = chain_status(states, [1, 2])
    assert st["status"] == "healthy"
    assert st["score"] == 85  # min(90, 85)


def test_chain_status_empty_roots():
    st = chain_status({}, [])
    assert st["status"] == "unknown"
    assert st["score"] is None


def test_chain_status_healthy_root_does_not_hide_unknown_root():
    """根节点既有健康又有未知：服务状态取未知，不能被健康根掩盖。"""
    states = propagate(_nodes(1, 2), [], {
        1: _sig("healthy", 100), 2: _sig("unknown"),
    })
    st = chain_status(states, [1, 2])
    assert st["status"] == "unknown"
    assert st["blame_node_id"] == 2
    assert st["blame_path"] == [2]


def test_aggregate_worst_unknown_only_without_known_issue():
    assert aggregate_worst(["healthy", "unknown"]) == "unknown"
    assert aggregate_worst(["healthy", None, "unknown"]) == "unknown"
    assert aggregate_worst(["healthy", "warning", "unknown"]) == "warning"
    assert aggregate_worst(["critical", "unknown"]) == "critical"
    assert aggregate_worst([None, "unknown"]) == "unknown"
    assert aggregate_worst([], default="unknown") == "unknown"


def test_effective_root_ids_falls_back_to_entry_nodes():
    """未显式配置根节点时，按无上游入口节点自动判定，空图仍为空。"""
    nodes = [SimpleNamespace(id=1), SimpleNamespace(id=2), SimpleNamespace(id=3)]
    edges = [{"source_id": 1, "target_id": 2, "strength": "strong"}]
    assert effective_root_ids(nodes, edges, [3]) == [3]
    assert effective_root_ids(nodes, edges, []) == [1, 3]
    assert effective_root_ids([], [], []) == []

    status, states = compute_states(
        nodes,
        [{"source_id": 1, "target_id": 2, "strength": "strong"}],
        {1: {"severity": "healthy", "score": 100},
         2: {"severity": "healthy", "score": 100},
         3: {"severity": "healthy", "score": 95}},
        [],
    )
    assert status["status"] == "healthy"
    assert status["score"] == 95  # 入口节点 1=100、3=95，取短板
    assert states[2].final == "healthy"


# ─── DAG 环检测 ───────────────────────────────────────────


def test_detect_cycle_none_for_dag():
    assert detect_cycle(_nodes(1, 2, 3), [_edge(1, 2), _edge(2, 3)]) is None


def test_detect_cycle_finds_loop():
    cyc = detect_cycle(_nodes(1, 2, 3), [_edge(1, 2), _edge(2, 3), _edge(3, 1)])
    assert cyc is not None
    assert set(cyc) == {1, 2, 3}


def test_self_loop_detected():
    cyc = detect_cycle(_nodes(1), [_edge(1, 1)])
    assert cyc == [1]

# ─── 监控项级关联（0019 模型修正）──────────────────────────


def test_item_level_link_propagates_only_linked_item():
    # 1(应用) 依赖 2(设备)；边关联 2 的 disk 项 → 1 的 svc 项
    # 2 的 cpu 项 healthy、disk 项 critical；1 的 svc 项自身 healthy
    nodes = [{"id": 1}, {"id": 2}]
    edges = [{"source_id": 1, "target_id": 2, "strength": "strong",
              "item_links": [{"source_key": "svc.port", "target_key": "vfs.fs.size"}]}]
    signals = {
        1: {"severity": "healthy", "items": {"svc.port": "healthy"}},
        2: {"severity": "warning", "items": {"vfs.fs.size": "critical", "cpu.util": "healthy"}},
    }
    states = propagate(nodes, edges, signals)
    assert states[1].final == "critical"  # disk 故障传导到 svc
    assert states[1].blame_path == [1, 2]


def test_item_level_unlinked_item_fault_not_propagated():
    # 2 的 cpu 项 critical 但边只关联 disk 项 → 不传导
    nodes = [{"id": 1}, {"id": 2}]
    edges = [{"source_id": 1, "target_id": 2, "strength": "strong",
              "item_links": [{"source_key": "svc.port", "target_key": "vfs.fs.size"}]}]
    signals = {
        1: {"severity": "healthy", "items": {"svc.port": "healthy"}},
        2: {"severity": "critical", "items": {"cpu.util": "critical", "vfs.fs.size": "healthy"}},
    }
    states = propagate(nodes, edges, signals)
    assert states[1].final == "healthy"  # 未关联的 cpu 故障不传导


def test_item_level_weak_degrades():
    nodes = [{"id": 1}, {"id": 2}]
    edges = [{"source_id": 1, "target_id": 2, "strength": "weak",
              "item_links": [{"source_key": "svc.port", "target_key": "vfs.fs.size"}]}]
    signals = {
        1: {"severity": "healthy", "items": {"svc.port": "healthy"}},
        2: {"severity": "critical", "items": {"vfs.fs.size": "critical"}},
    }
    states = propagate(nodes, edges, signals)
    assert states[1].final == "warning"  # 弱依赖降级


def test_item_level_empty_links_falls_back_to_node():
    # item_links 空 → 节点级整体关联（P1 兼容）
    nodes = [{"id": 1}, {"id": 2}]
    edges = [{"source_id": 1, "target_id": 2, "strength": "strong", "item_links": []}]
    signals = {2: {"severity": "critical"}}
    states = propagate(nodes, edges, signals)
    assert states[1].final == "critical"
