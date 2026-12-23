"""业务链状态传播引擎单元测试（规则先于 UI 锁死）。

覆盖：强/弱依赖传播、unknown 不染红、多级传导、根因路径、
节点加权平均计分、评分/传播开关、节点监控项计分、DAG 环检测、主机分判级口径。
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


def test_score_to_severity(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "SCORE_OK_THRESHOLD", 80)
    monkeypatch.setattr(settings, "SCORE_WARN_THRESHOLD", 60)
    assert score_to_severity(90) == "healthy"
    assert score_to_severity(80) == "healthy"
    assert score_to_severity(79) == "warning"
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
    assert st["score"] == 62.5  # 有有效分节点加权平均：(95+30)/2
    assert st["blame_node_id"] == 3


def test_chain_status_weighted_average():
    states = propagate(_nodes(1, 2), [], {1: _sig("healthy", 90), 2: _sig("healthy", 85)})
    st = chain_status(states, [1, 2])
    assert st["status"] == "healthy"
    assert st["score"] == 87.5  # (90+85)/2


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
    assert status["score"] == 98.3  # 参与评分节点 1/2/3 加权平均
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


# ─── 评分/传播开关与权重 ─────────────────────────────────


def test_score_disabled_node_still_propagates_but_not_scored():
    nodes = [
        {"id": 1, "score_enabled": True, "propagate_enabled": True, "weight": 1},
        {"id": 2, "score_enabled": False, "propagate_enabled": True, "weight": 1},
    ]
    states = propagate(nodes, [_edge(1, 2)], {1: _sig("healthy", 100), 2: _sig("critical", 0)})
    assert states[1].final == "critical"  # 关闭评分不影响传播
    st = chain_status(states, [1])
    assert st["status"] == "critical"
    assert st["score"] == 100.0  # 节点 2 关闭评分，不拉低服务分


def test_propagate_disabled_node_isolated_and_excluded():
    nodes = [
        {"id": 1, "score_enabled": True, "propagate_enabled": True, "weight": 1},
        {"id": 2, "score_enabled": True, "propagate_enabled": False, "weight": 1},
    ]
    states = propagate(nodes, [_edge(1, 2)], {1: _sig("healthy", 100), 2: _sig("critical", 0)})
    assert states[1].final == "healthy"  # 不接收传播
    assert states[2].final == "critical"  # 保留自身展示状态
    st = chain_status(states, [1, 2])
    assert st["status"] == "healthy"
    assert st["score"] == 100.0


def test_propagate_disabled_root_does_not_affect_chain_status():
    nodes = [
        {"id": 1, "score_enabled": True, "propagate_enabled": False, "weight": 1},
        {"id": 2, "score_enabled": True, "propagate_enabled": True, "weight": 1},
    ]
    states = propagate(nodes, [], {1: _sig("critical", 0), 2: _sig("healthy", 90)})
    st = chain_status(states, [1, 2])
    assert st["status"] == "healthy"
    assert st["score"] == 90.0


def test_chain_status_weight_and_zero_weight():
    nodes = [
        {"id": 1, "weight": 3},
        {"id": 2, "weight": 1},
        {"id": 3, "weight": 0},
    ]
    states = propagate(nodes, [], {
        1: _sig("healthy", 100), 2: _sig("healthy", 80), 3: _sig("healthy", 0),
    })
    st = chain_status(states, [1, 2, 3])
    assert st["score"] == 95.0  # (100*3 + 80*1) / 4，权重 0 不参与


def test_chain_status_all_nodes_unscored_returns_none():
    nodes = [
        {"id": 1, "score_enabled": False},
        {"id": 2, "weight": 0},
        {"id": 3},
    ]
    states = propagate(nodes, [], {
        1: _sig("healthy", 100), 2: _sig("healthy", 90), 3: _sig("healthy", None),
    })
    st = chain_status(states, [1, 2, 3])
    assert st["score"] is None
    assert st["status"] == "healthy"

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


# ─── 节点监控项纳入评分 ───────────────────────────────────


def test_node_metrics_and_uncovered_triggers_scored():
    from app.services.chain_state import _node_trigger_signal

    node = SimpleNamespace(
        id=1, target_type="host",
        metrics=[
            {"itemid": "101", "key_": "cpu.util"},
            {"itemid": "102", "key_": "mem.util"},
        ],
        triggers=[
            {"triggerid": "t1", "itemids": ["101"]},
            {"triggerid": "t2", "itemids": ["102"]},
            {"triggerid": "t3", "itemids": ["999"]},
        ],
    )
    sig = _node_trigger_signal(node, {
        "t1": "healthy", "t2": "critical", "t3": "warning",
    })
    # cpu=100、mem=0、未覆盖触发器 t3=60 → 53.3
    assert sig["score"] == 53.3
    assert sig["severity"] == "critical"
    assert sig["items"] == {"cpu.util": "healthy", "mem.util": "critical"}


def test_node_metric_scoring_skips_unknown_and_merges_same_key():
    from app.services.chain_state import _node_trigger_signal

    node = SimpleNamespace(
        id=1, target_type="host",
        metrics=[{"itemid": "101", "key_": "cpu.util"}],
        triggers=[
            {"triggerid": "t1", "itemids": ["101"]},
            {"triggerid": "t2", "itemids": ["101"]},
            {"triggerid": "t3", "itemids": ["999"]},
        ],
    )
    sig = _node_trigger_signal(node, {
        "t1": "healthy", "t2": "critical", "t3": "unknown",
    })
    # 同一 key 取最重 critical=0；unknown 跳过，不污染评分
    assert sig["score"] == 0.0
    assert sig["severity"] == "critical"


def test_group_node_metric_scoring_averages_hosts():
    from app.services.chain_state import _group_trigger_signal

    node = SimpleNamespace(
        id=1, target_type="host_group",
        metrics=[{"key_": "cpu.util"}, {"key_": "mem.util"}],
        triggers=[
            {"description": "CPU high", "item_keys": ["cpu.util"], "signature": "cpu-sig"},
            {"description": "MEM high", "item_keys": ["mem.util"], "signature": "mem-sig"},
        ],
    )
    sig = _group_trigger_signal(node, {
        "hosts": {
            "1": {"triggers": {"cpu-sig": "healthy", "mem-sig": "healthy"}},
            "2": {"triggers": {"cpu-sig": "critical", "mem-sig": "critical"}},
        },
    })
    # 主机 1=100，主机 2=0 → 平均 50
    assert sig["score"] == 50.0
    assert sig["severity"] == "critical"


def test_unknown_signal_skips_only_unknown_units():
    """未知信号不污染有效分：healthy+unknown 时状态 unknown，分数仍取 healthy。"""
    from app.services.chain_state import (
        _group_trigger_signal, _node_result_signal, _node_trigger_signal,
    )

    node = SimpleNamespace(
        id=1, target_type="host",
        metrics=[
            {"itemid": "101", "key_": "cpu.util"},
            {"itemid": "102", "key_": "mem.util"},
        ],
        triggers=[
            {"triggerid": "t1", "itemids": ["101"]},
            {"triggerid": "t2", "itemids": ["102"]},
        ],
    )
    sig = _node_trigger_signal(node, {"t1": "healthy", "t2": "unknown"})
    assert sig["severity"] == "unknown"
    assert sig["score"] == 100.0

    group = SimpleNamespace(
        id=2, target_type="host_group",
        metrics=[{"key_": "cpu.util"}, {"key_": "mem.util"}],
        triggers=[
            {"description": "CPU", "item_keys": ["cpu.util"], "signature": "cpu-sig"},
            {"description": "MEM", "item_keys": ["mem.util"], "signature": "mem-sig"},
        ],
    )
    gsig = _group_trigger_signal(group, {
        "hosts": {
            "1": {"host_name": "h1", "triggers": {
                "cpu-sig": "healthy", "mem-sig": "healthy"}},
            "2": {"host_name": "h2", "triggers": {
                "cpu-sig": "unknown", "mem-sig": "unknown"}},
        },
    })
    assert gsig["severity"] == "unknown"
    assert gsig["score"] == 100.0
    assert gsig["group_unknown_hosts"] == ["h2"]

    rows = [
        SimpleNamespace(check_type="zabbix_item", item_key="cpu.util",
                        severity="healthy", host_id=1, host_name="h1"),
        SimpleNamespace(check_type="zabbix_item", item_key="mem.util",
                        severity="unknown", host_id=1, host_name="h1"),
    ]
    rsig = _node_result_signal(rows, node)
    assert rsig["severity"] == "unknown"
    assert rsig["score"] == 100.0
