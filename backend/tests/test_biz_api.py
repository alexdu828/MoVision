"""业务链 API 单元测试（业务视图 P1）。

内存 SQLite（ATTACH public 模式，与 test_plan_report 一致）直调路由函数，
不依赖 FastAPI 应用/真实 PG。覆盖：CRUD、负数临时 id 映射、环校验 400、
状态传播集成（造 InspectionResult 验证 critical 传导）、权限（viewer 写 403）。
"""

import asyncio

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.models import (
    BizChain, BizNode, BizEdge, InspectionResult, InspectionTask,
    InspectionTemplate, Severity, TaskStatus,
)
from app.routers import business as biz
from app.schemas.schemas import BizChainCreate, BizChainSave


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine, tables=[
        BizChain.__table__, BizNode.__table__, BizEdge.__table__,
        InspectionTemplate.__table__, InspectionTask.__table__, InspectionResult.__table__,
    ])
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


ADMIN = type("TP", (), {"sub": "admin", "role": "admin", "pv": 0})()
VIEWER = type("TP", (), {"sub": "viewer", "role": "viewer", "pv": 0})()


def _call(fn, *a, **kw):
    return asyncio.run(fn(*a, **kw))


def _create_chain(db, name="支付服务", **kw):
    return _call(biz.create_chain, BizChainCreate(name=name, **kw),
                 db=db, user=ADMIN, _r=ADMIN)


def _save(db, cid, payload: dict, user=ADMIN):
    return _call(biz.save_chain, cid, BizChainSave(**payload), db=db, user=user, _r=user)


def _node(nid, name, node_type="device", **kw):
    d = dict(id=nid, name=name, node_type=node_type, pos_x=0.0, pos_y=0.0)
    d.update(kw)
    return d


def _edge(s, t, strength="strong", eid=None):
    return dict(id=eid, source_id=s, target_id=t, strength=strength)


def _result(db, task_id, host_id, severity, check_type="cpu_usage", item_key="system.cpu.util"):
    r = InspectionResult(task_id=task_id, host_id=host_id, host_name=f"host{host_id}",
                         check_type=check_type, check_name=check_type, item_key=item_key,
                         severity=severity)
    db.add(r)
    db.commit()
    return r


def _task(db, tid, status=TaskStatus.COMPLETED):
    t = InspectionTask(id=tid, template_name=f"模板{tid}", status=status)
    db.add(t)
    db.commit()
    return t


def _two_node_chain(db, strength="strong"):
    """应用节点(-1) 依赖 设备节点(-2, host 7)；返回保存后的详情。"""
    c = _create_chain(db)
    return _save(db, c["id"], {
        "nodes": [_node(-1, "支付应用", "application", checks=[
                      {"type": "cpu_usage", "item_key": "system.cpu.util"}]),
                  _node(-2, "数据库主机", host_id=7)],
        "edges": [_edge(-1, -2, strength)],
        "root_node_ids": [-1],
    })


# ─── CRUD ─────────────────────────────────────────────────

def test_create_and_list_chain(db):
    out = _create_chain(db, description="核心支付", critical=True, sort_order=3)
    assert out["id"] > 0 and out["name"] == "支付服务"
    assert out["critical"] is True and out["sort_order"] == 3
    assert out["node_count"] == 0
    assert out["status"] == {"status": "unknown", "score": None,
                             "blame_node_id": None, "blame_path": []}
    lst = _call(biz.list_chains, db=db, user=VIEWER)
    assert len(lst) == 1 and lst[0]["id"] == out["id"]


def test_get_detail_and_delete_cascade(db):
    detail = _two_node_chain(db)
    cid = detail["id"]
    got = _call(biz.get_chain, cid, db=db, user=VIEWER)
    assert len(got["nodes"]) == 2 and len(got["edges"]) == 1
    assert got["root_node_ids"] == [got["nodes"][0]["id"]]
    res = _call(biz.delete_chain, cid, db=db, user=ADMIN, _r=ADMIN)
    assert res == {"ok": True}
    assert db.query(BizChain).count() == 0
    assert db.query(BizNode).count() == 0 and db.query(BizEdge).count() == 0
    with pytest.raises(HTTPException) as ei:
        _call(biz.get_chain, cid, db=db, user=ADMIN)
    assert ei.value.status_code == 404


def test_delete_missing_404(db):
    with pytest.raises(HTTPException) as ei:
        _call(biz.delete_chain, 999, db=db, user=ADMIN, _r=ADMIN)
    assert ei.value.status_code == 404


# ─── 整体保存：负 id 映射 / diff ──────────────────────────

def test_save_negative_id_mapping(db):
    detail = _two_node_chain(db)
    app_node, dev_node = detail["nodes"]
    assert app_node["id"] > 0 and dev_node["id"] > 0
    edge = detail["edges"][0]
    # 边引用与根节点均已映射为真实 id
    assert edge["source_id"] == app_node["id"] and edge["target_id"] == dev_node["id"]
    assert detail["root_node_ids"] == [app_node["id"]]
    assert app_node["host_id"] is None and dev_node["host_id"] == 7


def test_save_diff_update_add_remove(db):
    detail = _two_node_chain(db)
    cid = detail["id"]
    app_id, dev_id = detail["nodes"][0]["id"], detail["nodes"][1]["id"]
    edge_id = detail["edges"][0]["id"]
    # 更新设备节点 + 新增节点(-3) + 新增边；旧应用节点与旧边不再出现 → 删除
    out = _save(db, cid, {
        "name": "支付服务V2",
        "nodes": [_node(dev_id, "数据库主机改名", host_id=8, pos_x=10.0, pos_y=20.0),
                  _node(-3, "缓存主机", host_id=9)],
        "edges": [_edge(dev_id, -3, "weak")],
        "root_node_ids": [dev_id],
    })
    assert out["name"] == "支付服务V2"
    assert len(out["nodes"]) == 2 and len(out["edges"]) == 1
    dev = next(n for n in out["nodes"] if n["id"] == dev_id)
    assert dev["name"] == "数据库主机改名" and dev["host_id"] == 8
    assert dev["pos_x"] == 10.0 and dev["pos_y"] == 20.0
    cache = next(n for n in out["nodes"] if n["name"] == "缓存主机")
    assert cache["id"] > 0
    assert out["edges"][0]["source_id"] == dev_id and out["edges"][0]["target_id"] == cache["id"]
    assert out["edges"][0]["strength"] == "weak" and out["edges"][0]["id"] != edge_id
    assert out["root_node_ids"] == [dev_id]
    assert db.query(BizNode).filter(BizNode.id == app_id).first() is None
    assert db.query(BizEdge).filter(BizEdge.id == edge_id).first() is None


def test_save_keep_existing_edge_update_strength(db):
    detail = _two_node_chain(db)
    cid = detail["id"]
    app_id, dev_id = detail["nodes"][0]["id"], detail["nodes"][1]["id"]
    edge_id = detail["edges"][0]["id"]
    out = _save(db, cid, {
        "nodes": [_node(app_id, "支付应用", "application"), _node(dev_id, "数据库主机", host_id=7)],
        "edges": [_edge(app_id, dev_id, "weak", eid=edge_id)],
        "root_node_ids": [app_id],
    })
    assert out["edges"][0]["id"] == edge_id and out["edges"][0]["strength"] == "weak"


def test_save_unknown_positive_node_400(db):
    c = _create_chain(db)
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {"nodes": [_node(999, "幽灵")], "edges": []})
    assert ei.value.status_code == 400


def test_save_edge_dangling_ref_400(db):
    c = _create_chain(db)
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {"nodes": [_node(-1, "A")], "edges": [_edge(-1, -2)]})
    assert ei.value.status_code == 400


# ─── DAG 校验 ─────────────────────────────────────────────

def test_save_cycle_400_and_rollback(db):
    c = _create_chain(db)
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "nodes": [_node(-1, "A"), _node(-2, "B")],
            "edges": [_edge(-1, -2), _edge(-2, -1)],
        })
    assert ei.value.status_code == 400 and "依赖关系存在环" in ei.value.detail
    # 事务回滚：环保存不落任何节点/边
    assert db.query(BizNode).count() == 0 and db.query(BizEdge).count() == 0


def test_save_self_loop_400(db):
    c = _create_chain(db)
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {"nodes": [_node(-1, "A")], "edges": [_edge(-1, -1)]})
    assert ei.value.status_code == 400 and "依赖关系存在环" in ei.value.detail


# ─── 状态现算与传播集成 ───────────────────────────────────

def test_device_host_score_from_latest_completed_task(db):
    detail = _two_node_chain(db)
    cid = detail["id"]
    dev_id = detail["nodes"][1]["id"]
    _task(db, 1)
    _result(db, 1, 7, Severity.HEALTHY)
    _result(db, 1, 7, Severity.CRITICAL)   # 均值 (100+0)/2 = 50 → critical
    _task(db, 2)
    _result(db, 2, 7, Severity.HEALTHY)    # 最近任务全 healthy → 100
    st = _call(biz.get_chain_status, cid, db=db, user=VIEWER)
    assert st["nodes"][dev_id]["score"] == 100.0
    assert st["nodes"][dev_id]["final"] == "healthy"
    assert st["status"] == "healthy"


def test_critical_propagates_to_app_root(db):
    detail = _two_node_chain(db)
    cid = detail["id"]
    app_id, dev_id = detail["nodes"][0]["id"], detail["nodes"][1]["id"]
    _task(db, 1)
    _result(db, 1, 7, Severity.CRITICAL, check_type="mem_usage", item_key="vm.memory.size")  # 主机分 0 → critical
    st = _call(biz.get_chain_status, cid, db=db, user=VIEWER)
    assert st["nodes"][dev_id]["final"] == "critical"
    assert st["nodes"][app_id]["base"] == "unknown"      # 无应用信号
    assert st["nodes"][app_id]["final"] == "critical"    # 强依赖传导
    assert st["nodes"][app_id]["blame_path"] == [app_id, dev_id]
    assert st["status"] == "critical" and st["score"] == 0.0
    assert st["blame_node_id"] == dev_id and st["blame_path"] == [app_id, dev_id]
    # 列表页同口径
    lst = _call(biz.list_chains, db=db, user=VIEWER)
    assert lst[0]["status"]["status"] == "critical" and lst[0]["status"]["score"] == 0.0
    # 详情节点 state 同构
    got = _call(biz.get_chain, cid, db=db, user=VIEWER)
    assert got["nodes"][0]["state"]["final"] == "critical"
    assert got["status"]["status"] == "critical"


def test_weak_dependency_downgrades_to_warning(db):
    detail = _two_node_chain(db, strength="weak")
    cid = detail["id"]
    app_id = detail["nodes"][0]["id"]
    _task(db, 1)
    _result(db, 1, 7, Severity.CRITICAL, check_type="mem_usage", item_key="vm.memory.size")
    st = _call(biz.get_chain_status, cid, db=db, user=VIEWER)
    assert st["nodes"][app_id]["final"] == "warning"   # 弱依赖降级不致命
    assert st["status"] == "warning"


def test_app_node_checks_match_latest_result(db):
    detail = _two_node_chain(db)
    cid = detail["id"]
    app_id = detail["nodes"][0]["id"]
    _task(db, 1)
    # 应用检查项 cpu_usage/system.cpu.util 命中 warning；不匹配项不影响
    _result(db, 1, 7, Severity.HEALTHY)
    _result(db, 1, 8, Severity.WARNING, check_type="cpu_usage", item_key="system.cpu.util")
    st = _call(biz.get_chain_status, cid, db=db, user=VIEWER)
    assert st["nodes"][app_id]["base"] == "warning"
    assert st["nodes"][app_id]["final"] == "warning"


def test_no_signal_unknown(db):
    detail = _two_node_chain(db)
    st = _call(biz.get_chain_status, detail["id"], db=db, user=VIEWER)
    assert st["status"] == "unknown" and st["score"] is None
    assert all(s["final"] == "unknown" for s in st["nodes"].values())
    # 未完成任务的结果不算信号
    _task(db, 1, status=TaskStatus.RUNNING)
    _result(db, 1, 7, Severity.CRITICAL)
    st = _call(biz.get_chain_status, detail["id"], db=db, user=VIEWER)
    assert st["status"] == "unknown"


def test_list_multiple_chains_batch_status(db):
    d1 = _two_node_chain(db)
    c2 = _create_chain(db, name="物流服务", sort_order=1)
    _save(db, c2["id"], {"nodes": [_node(-1, "物流主机", host_id=9)], "edges": [],
                         "root_node_ids": [-1]})
    _task(db, 1)
    _result(db, 1, 7, Severity.CRITICAL)
    _result(db, 1, 9, Severity.HEALTHY)
    lst = _call(biz.list_chains, db=db, user=VIEWER)
    assert len(lst) == 2
    by_id = {c["id"]: c for c in lst}
    assert by_id[d1["id"]]["status"]["status"] == "critical"
    assert by_id[c2["id"]]["status"]["status"] == "healthy"
    assert by_id[c2["id"]]["node_count"] == 1


# ─── 权限 ─────────────────────────────────────────────────

def test_viewer_write_rejected(db):
    """写端点挂 require_role('operator') 守卫：viewer 触发守卫 403；读不受限。"""
    import inspect
    from app.routers.auth import require_role

    c = _create_chain(db)
    for fn in (biz.create_chain, biz.save_chain, biz.delete_chain):
        # 守卫确挂在该端点上（默认依赖为 require_role("operator") 的 checker）
        guard = inspect.signature(fn).parameters["_r"].default
        assert guard.dependency is not None
        with pytest.raises(HTTPException) as ei:
            _call(guard.dependency, user=VIEWER)
        assert ei.value.status_code == 403
    # operator/admin 守卫放行
    _call(require_role("operator"), user=ADMIN)
    # viewer 可读
    assert _call(biz.list_chains, db=db, user=VIEWER)
    assert _call(biz.get_chain, c["id"], db=db, user=VIEWER)
    assert _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)