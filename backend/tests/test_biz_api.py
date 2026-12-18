"""业务链 API 单元测试（业务视图 P1）。

内存 SQLite（ATTACH public 模式，与 test_plan_report 一致）直调路由函数，
不依赖 FastAPI 应用/真实 PG。覆盖：CRUD、负数临时 id 映射、环校验 400、
状态传播集成（造 InspectionResult 验证 critical 传导）、权限（viewer 写 403）。
"""

import asyncio

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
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


def _result(db, task_id, host_id, severity, check_type="cpu_usage",
            item_key="system.cpu.util", node_id=None):
    r = InspectionResult(task_id=task_id, host_id=host_id, host_name=f"host{host_id}",
                         node_id=node_id,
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


def test_canvas_device_nodes_use_latest_business_task_node_results(db):
    """同主机多设备节点：优先取本链最新 business 任务的节点级结果，互不串扰。"""
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [_node(-1, "设备A", host_id=7), _node(-2, "设备B", host_id=7)],
        "edges": [], "root_node_ids": [-1, -2],
    })
    a_id, b_id = detail["nodes"][0]["id"], detail["nodes"][1]["id"]
    _task(db, 1)
    _result(db, 1, 7, Severity.CRITICAL)
    biz_task = InspectionTask(id=2, template_name="支付服务", scope="business",
                              chain_id=c["id"], status=TaskStatus.COMPLETED,
                              trigger_type="manual")
    db.add(biz_task)
    db.commit()
    _result(db, 2, 7, Severity.CRITICAL, node_id=a_id)
    _result(db, 2, 7, Severity.HEALTHY, node_id=b_id)
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    assert st["nodes"][a_id]["final"] == "critical"
    assert st["nodes"][b_id]["final"] == "healthy" and st["nodes"][b_id]["score"] == 100.0


def test_canvas_falls_back_to_newer_device_task(db):
    """business 快照之后完成的设备任务更新时，画布回退到最新设备结果。"""
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [_node(-1, "设备A", host_id=7)], "edges": [], "root_node_ids": [-1],
    })
    node_id = detail["nodes"][0]["id"]
    biz_task = InspectionTask(id=1, template_name="支付服务", scope="business",
                              chain_id=c["id"], status=TaskStatus.COMPLETED,
                              trigger_type="manual")
    db.add(biz_task)
    db.commit()
    _result(db, 1, 7, Severity.CRITICAL, node_id=node_id)
    _task(db, 2)
    _result(db, 2, 7, Severity.HEALTHY)
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    assert st["nodes"][node_id]["final"] == "healthy" and st["nodes"][node_id]["score"] == 100.0


def test_canvas_device_node_ignores_app_item_results(db):
    """同主机应用节点 app_item 结果不污染设备节点主机分。"""
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [_node(-1, "设备", host_id=7),
                  _node(-2, "应用", "application", host_id=7, app_items=[
                      {"itemid": "1", "key_": "svc.port", "name": "端口"}])],
        "edges": [], "root_node_ids": [-1],
    })
    dev_id = detail["nodes"][0]["id"]
    _task(db, 1)
    _result(db, 1, 7, Severity.HEALTHY)
    _result(db, 1, 7, Severity.CRITICAL, check_type="app_item", item_key="svc.port")
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    assert st["nodes"][dev_id]["final"] == "healthy" and st["nodes"][dev_id]["score"] == 100.0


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
    assert lst[0]["blame_node_name"] == detail["nodes"][1]["name"]
    # 详情节点 state 同构
    got = _call(biz.get_chain, cid, db=db, user=VIEWER)
    assert got["blame_node_name"] == detail["nodes"][1]["name"]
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


# ─── 监控项级模型（0019）：app_items / item_links ─────────

def test_app_node_host_bound_items_match(db):
    """应用节点绑定主机：按 app_items key_ 匹配该主机结果；未选中项不影响。"""
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [_node(-1, "支付应用", "application", host_id=7, app_items=[
            {"itemid": "101", "key_": "svc.port", "name": "服务端口"},
            {"itemid": "102", "key_": "missing.key", "name": "无结果项"},
        ])],
        "edges": [], "root_node_ids": [-1],
    })
    app_id = detail["nodes"][0]["id"]
    assert detail["nodes"][0]["app_items"][0]["key_"] == "svc.port"
    _task(db, 1)
    _result(db, 1, 7, Severity.WARNING, check_type="app", item_key="svc.port")
    _result(db, 1, 7, Severity.CRITICAL, check_type="disk_usage", item_key="vfs.fs.size")
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    # 未选中的 vfs.fs.size critical 不抬高应用节点；missing.key 无结果不计
    assert st["nodes"][app_id]["base"] == "warning"
    assert st["nodes"][app_id]["final"] == "warning"


def test_app_node_host_bound_no_match_unknown(db):
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [_node(-1, "应用", "application", host_id=7,
                        app_items=[{"itemid": "1", "key_": "svc.port", "name": "端口"}])],
        "edges": [], "root_node_ids": [-1],
    })
    _task(db, 1)
    _result(db, 1, 7, Severity.CRITICAL, item_key="other.key")
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    assert st["nodes"][detail["nodes"][0]["id"]]["final"] == "unknown"


def _item_level_chain(db, target_key):
    """应用(host 8, svc.port healthy) 依赖 设备(host 7)；边关联 target_key → svc.port。"""
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [_node(-1, "支付应用", "application", host_id=8,
                        app_items=[{"itemid": "1", "key_": "svc.port", "name": "端口"}]),
                  _node(-2, "数据库主机", host_id=7)],
        "edges": [dict(_edge(-1, -2), item_links=[
            {"source_key": "svc.port", "target_key": target_key}])],
        "root_node_ids": [-1],
    })
    _task(db, 1)
    _result(db, 1, 7, Severity.CRITICAL, check_type="disk_usage", item_key="vfs.fs.size")
    _result(db, 1, 7, Severity.HEALTHY)  # system.cpu.util
    _result(db, 1, 8, Severity.HEALTHY, check_type="app", item_key="svc.port")
    return c["id"], detail["nodes"][0]["id"], detail["nodes"][1]["id"]


def test_item_level_link_propagates_disk_to_app(db):
    """device disk 项 critical → 经 item_links 传导至 app svc 项（cpu healthy 不相关）。"""
    cid, app_id, dev_id = _item_level_chain(db, "vfs.fs.size")
    st = _call(biz.get_chain_status, cid, db=db, user=VIEWER)
    assert st["nodes"][dev_id]["final"] == "critical"
    assert st["nodes"][app_id]["final"] == "critical"
    assert st["nodes"][app_id]["blame_path"] == [app_id, dev_id]
    assert st["status"] == "critical"


def test_item_level_unlinked_fault_not_propagated(db):
    """边只关联 cpu 项（healthy）：disk critical 不传导，应用保持 healthy。"""
    cid, app_id, _ = _item_level_chain(db, "system.cpu.util")
    st = _call(biz.get_chain_status, cid, db=db, user=VIEWER)
    assert st["nodes"][app_id]["final"] == "healthy"
    assert st["status"] == "healthy"


def test_item_links_and_app_items_save_roundtrip(db):
    c = _create_chain(db)
    links = [{"source_key": "svc.port", "target_key": "vfs.fs.size"}]
    items = [{"itemid": "1", "key_": "svc.port", "name": "端口"}]
    detail = _save(db, c["id"], {
        "nodes": [_node(-1, "应用", "application", host_id=8, app_items=items),
                  _node(-2, "主机", host_id=7)],
        "edges": [dict(_edge(-1, -2), item_links=links)],
        "root_node_ids": [-1],
    })
    assert detail["edges"][0]["item_links"] == links
    assert detail["nodes"][0]["app_items"] == items
    # 更新既有节点/边：新值覆盖回读
    nid, did, eid = detail["nodes"][0]["id"], detail["nodes"][1]["id"], detail["edges"][0]["id"]
    links2 = [{"source_key": "svc.http", "target_key": "system.cpu.util"}]
    items2 = [{"itemid": "2", "key_": "svc.http", "name": "HTTP"}]
    out = _save(db, c["id"], {
        "nodes": [_node(nid, "应用", "application", host_id=8, app_items=items2),
                  _node(did, "主机", host_id=7)],
        "edges": [dict(_edge(nid, did, eid=eid), item_links=links2)],
        "root_node_ids": [nid],
    })
    assert out["edges"][0]["item_links"] == links2
    assert out["nodes"][0]["app_items"] == items2
    got = _call(biz.get_chain, c["id"], db=db, user=VIEWER)
    assert got["edges"][0]["item_links"] == links2


def test_edge_sides_and_style_roundtrip(db):
    """0021：四向连接点边与线条样式 JSON 保存/回读/清空；非法 side 被 schema 拒绝。"""
    c = _create_chain(db)
    style = {"shape": "curve", "color": "#2563eb", "width": 2.5, "dash": "dashed"}
    detail = _save(db, c["id"], {
        "nodes": [_node(-1, "应用"), _node(-2, "主机", host_id=7)],
        "edges": [dict(_edge(-1, -2), source_side="right", target_side="left", style=style)],
        "root_node_ids": [-1],
    })
    e0 = detail["edges"][0]
    assert (e0["source_side"], e0["target_side"]) == ("right", "left")
    assert e0["style"] == style
    # 更新既有边：改 side、清空 style（None=回默认）
    nid, did, eid = detail["nodes"][0]["id"], detail["nodes"][1]["id"], e0["id"]
    out = _save(db, c["id"], {
        "nodes": [_node(nid, "应用"), _node(did, "主机", host_id=7)],
        "edges": [dict(_edge(nid, did, eid=eid), source_side="bottom", target_side="top", style=None)],
        "root_node_ids": [nid],
    })
    assert out["edges"][0]["source_side"] == "bottom"
    assert out["edges"][0]["style"] is None
    with pytest.raises(ValidationError):
        BizChainSave(**{"nodes": [], "edges": [
            {"source_id": 1, "target_id": 2, "source_side": "middle"}]})


def test_legacy_checks_fallback_when_host_bound_but_items_empty(db):
    """app_items 空（即使有 host_id）回退旧 checks 全局匹配。"""
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [_node(-1, "应用", "application", host_id=7, checks=[
            {"type": "cpu_usage", "item_key": "system.cpu.util"}])],
        "edges": [], "root_node_ids": [-1],
    })
    _task(db, 1)
    _result(db, 1, 8, Severity.WARNING)  # 其他主机结果，旧逻辑全局匹配
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    assert st["nodes"][detail["nodes"][0]["id"]]["final"] == "warning"


# ─── host-items 端点（mock get_zabbix_client）─────────────

class _FakeZabbixClient:
    def __init__(self, items=None, error=None):
        self.items = items or []
        self.error = error
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def call(self, method, params=None):
        self.calls.append((method, params))
        if self.error:
            raise self.error
        return self.items


def _patch_client(monkeypatch, client):
    async def _factory(user=None):
        return client
    monkeypatch.setattr(biz, "get_zabbix_client", _factory)


def test_host_items_returns_selector_fields(db, monkeypatch):
    from app.zabbix.client import ZabbixAPIError

    client = _FakeZabbixClient(items=[
        {"itemid": "101", "hostid": "7", "key_": "svc.port", "name": "服务端口",
         "units": "", "lastvalue": "1", "prevvalue": "0", "value_type": "3"},
    ])
    _patch_client(monkeypatch, client)
    out = _call(biz.host_items, 7, user=ADMIN, _r=ADMIN)
    assert out == [{"itemid": "101", "key_": "svc.port", "name": "服务端口",
                    "units": "", "lastvalue": "1"}]
    assert client.calls[0][0] == "item.get"
    assert client.calls[0][1]["hostids"] == [7]
    # Zabbix 不可达 → 502（不是 401）
    _patch_client(monkeypatch, _FakeZabbixClient(error=ZabbixAPIError(0, "连接超时")))
    with pytest.raises(HTTPException) as ei:
        _call(biz.host_items, 7, user=ADMIN, _r=ADMIN)
    assert ei.value.status_code == 502


def test_host_items_credential_502_passthrough(db, monkeypatch):
    async def _factory(user=None):
        raise HTTPException(status_code=502, detail="Zabbix 凭据不可用")
    monkeypatch.setattr(biz, "get_zabbix_client", _factory)
    with pytest.raises(HTTPException) as ei:
        _call(biz.host_items, 7, user=ADMIN, _r=ADMIN)
    assert ei.value.status_code == 502


def test_host_items_viewer_rejected(db):
    import inspect
    guard = inspect.signature(biz.host_items).parameters["_r"].default
    with pytest.raises(HTTPException) as ei:
        _call(guard.dependency, user=VIEWER)
    assert ei.value.status_code == 403

# ─── 应用节点 Zabbix 实时信号（巡检未覆盖项的信号源）─────────


def test_live_app_signals_trigger_problem(db, monkeypatch):
    """应用节点监控项无巡检覆盖时，取 Zabbix 触发器当前问题状态。"""
    import app.routers.business as biz
    from app.models.models import BizChain, BizNode

    chain = BizChain(name="支付", root_node_ids=[])
    db.add(chain); db.flush()
    app_node = BizNode(chain_id=chain.id, name="支付应用", node_type="application",
                       host_id=101, host_name="app-01",
                       app_items=[{"itemid": "5001", "key_": "net.tcp.listen[8080]", "name": "端口"}])
    db.add(app_node); db.commit()

    class FakeClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def call(self, method, params):
            if method == "trigger.get":
                return [{"triggerid": "9001", "value": "1", "priority": "4",
                         "items": [{"itemid": "5001"}]}]
            if method == "problem.get":
                return [{"objectid": "9001", "severity": 4}]
            return []
    async def fake_get_client(user=None): return FakeClient()
    monkeypatch.setattr(biz, "get_zabbix_client", fake_get_client)

    import asyncio
    live = asyncio.run(biz._live_app_signals([app_node]))
    assert live[101]["net.tcp.listen[8080]"] == "critical"

    # 信号合并：无巡检结果，仅实时信号 → 节点 critical
    signals = biz._build_signals([app_node], {}, [], live)
    assert signals[app_node.id]["severity"] == "critical"
    assert signals[app_node.id]["items"]["net.tcp.listen[8080]"] == "critical"


def test_live_app_signals_no_problem_healthy(db, monkeypatch):
    """触发器无活跃问题 → healthy（非 unknown）。"""
    import app.routers.business as biz
    from app.models.models import BizChain, BizNode
    chain = BizChain(name="c", root_node_ids=[]); db.add(chain); db.flush()
    n = BizNode(chain_id=chain.id, name="app", node_type="application", host_id=102,
                app_items=[{"itemid": "5002", "key_": "proc.num[nginx]", "name": "进程"}])
    db.add(n); db.commit()
    class FakeClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def call(self, method, params):
            if method == "trigger.get":
                return [{"triggerid": "9002", "value": "0", "items": [{"itemid": "5002"}]}]
            return []
    async def fake_get_client(user=None): return FakeClient()
    monkeypatch.setattr(biz, "get_zabbix_client", fake_get_client)
    import asyncio
    live = asyncio.run(biz._live_app_signals([n]))
    assert live[102]["proc.num[nginx]"] == "healthy"


def test_live_signals_zabbix_unreachable_degrades(db, monkeypatch):
    """Zabbix 不可达 → 静默降级空，状态回退 unknown 不阻断。"""
    import app.routers.business as biz
    from app.models.models import BizChain, BizNode
    chain = BizChain(name="c", root_node_ids=[]); db.add(chain); db.flush()
    n = BizNode(chain_id=chain.id, name="app", node_type="application", host_id=103,
                app_items=[{"itemid": "5003", "key_": "k", "name": "n"}])
    db.add(n); db.commit()
    async def boom(user=None): raise RuntimeError("zabbix down")
    monkeypatch.setattr(biz, "get_zabbix_client", boom)
    import asyncio
    live = asyncio.run(biz._live_app_signals([n]))
    assert live == {}
    signals = biz._build_signals([n], {}, [], live)
    assert signals[n.id]["severity"] == "unknown"


def test_live_and_inspection_take_worst(db, monkeypatch):
    """巡检结果与实时信号双源取最严重。"""
    import app.routers.business as biz
    from app.models.models import BizChain, BizNode, InspectionResult, InspectionTask, TaskStatus, Severity
    from datetime import datetime
    chain = BizChain(name="c", root_node_ids=[]); db.add(chain); db.flush()
    n = BizNode(chain_id=chain.id, name="app", node_type="application", host_id=104,
                app_items=[{"itemid": "5004", "key_": "svc.key", "name": "svc"}])
    db.add(n); db.commit()
    task = InspectionTask(template_id=1, template_name="t", status=TaskStatus.COMPLETED,
                          trigger_type="manual", finished_at=datetime.now())
    db.add(task); db.flush()
    db.add(InspectionResult(task_id=task.id, host_id=104, host_name="h", check_type="custom_item",
                            check_name="svc", item_key="svc.key", severity=Severity.WARNING,
                            current_value="1", checked_at=datetime.now()))
    db.commit()
    host_results = biz._latest_results_by_host(db, {104})
    live = {104: {"svc.key": "critical"}}
    signals = biz._build_signals([n], host_results, [], live)
    assert signals[n.id]["severity"] == "critical"  # max(warning, critical)


# ─── P3：乐观锁版本与写校验 ──────────────────────────────

def test_save_version_increments_and_stale_version_409(db):
    c = _create_chain(db)
    assert c["version"] == 1
    out = _save(db, c["id"], {
        "version": 1, "nodes": [_node(-1, "A")], "edges": [], "root_node_ids": [-1],
    })
    assert out["version"] == 2
    assert _call(biz.get_chain, c["id"], db=db, user=VIEWER)["version"] == 2

    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "version": 1, "name": "陈旧提交",
            "nodes": [_node(-1, "B")], "edges": [], "root_node_ids": [-1],
        })
    assert ei.value.status_code == 409 and "已被其他用户修改" in ei.value.detail
    chain = db.query(BizChain).filter(BizChain.id == c["id"]).first()
    assert chain.name == "支付服务" and chain.version == 2
    assert [n.name for n in db.query(BizNode).all()] == ["A"]


def test_save_duplicate_edge_400_and_rollback(db):
    c = _create_chain(db)
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "nodes": [_node(-1, "A"), _node(-2, "B")],
            "edges": [_edge(-1, -2), _edge(-1, -2, "weak")],
        })
    assert ei.value.status_code == 400 and "依赖关系重复" in ei.value.detail
    assert db.query(BizNode).count() == 0 and db.query(BizEdge).count() == 0


def test_save_duplicate_root_node_400_and_rollback(db):
    c = _create_chain(db)
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "nodes": [_node(-1, "A")], "edges": [], "root_node_ids": [-1, -1],
        })
    assert ei.value.status_code == 400 and "根节点列表存在重复" in ei.value.detail
    assert db.query(BizNode).count() == 0


def test_save_unknown_template_400(db):
    c = _create_chain(db)
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "nodes": [_node(-1, "设备", host_id=7, template_ids=[999])],
            "edges": [],
        })
    assert ei.value.status_code == 400 and "模板不存在" in ei.value.detail
    assert db.query(BizNode).count() == 0


def test_save_blank_names_rejected_by_schema():
    with pytest.raises(ValidationError):
        BizChainSave(name="   ", nodes=[], edges=[])
    with pytest.raises(ValidationError):
        BizChainSave(nodes=[_node(-1, "   ")], edges=[])
    assert BizChainSave(nodes=[_node(-1, "  合法名称  ")], edges=[]).nodes[0].name == "合法名称"


def test_save_item_links_reject_foreign_app_key_and_rollback(db):
    c = _create_chain(db)
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "nodes": [
                _node(-1, "应用", "application", host_id=8,
                      app_items=[{"itemid": "1", "key_": "svc.port", "name": "端口"}]),
                _node(-2, "主机", host_id=7),
            ],
            "edges": [dict(_edge(-1, -2), item_links=[
                {"source_key": "svc.missing", "target_key": "vfs.fs.size"}])],
        })
    assert ei.value.status_code == 400 and "source_key" in ei.value.detail
    assert db.query(BizNode).count() == 0 and db.query(BizEdge).count() == 0


def test_save_item_links_validate_bound_template_keys(db):
    tpl = InspectionTemplate(
        name="Web 模板", host_group_ids=[],
        checks=[{"type": "cpu_usage", "name": "CPU", "item_key": "system.cpu.util"}],
    )
    db.add(tpl)
    db.commit()
    c = _create_chain(db)
    base_nodes = [
        _node(-1, "应用", "application", host_id=8,
              app_items=[{"itemid": "1", "key_": "system.cpu.util", "name": "CPU"}]),
        _node(-2, "主机", host_id=7, template_ids=[tpl.id]),
    ]
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "nodes": base_nodes,
            "edges": [dict(_edge(-1, -2), item_links=[
                {"source_key": "system.cpu.util", "target_key": "vfs.fs.size"}])],
        })
    assert ei.value.status_code == 400 and "target_key" in ei.value.detail

    out = _save(db, c["id"], {
        "nodes": base_nodes,
        "edges": [dict(_edge(-1, -2), item_links=[
            {"source_key": "system.cpu.util", "target_key": "system.cpu.util"}])],
    })
    assert out["edges"][0]["item_links"] == [
        {"source_key": "system.cpu.util", "target_key": "system.cpu.util"}]


def test_save_item_links_blank_or_duplicate_rejected(db):
    c = _create_chain(db)
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "nodes": [_node(-1, "A"), _node(-2, "B")],
            "edges": [dict(_edge(-1, -2), item_links=[
                {"source_key": "a", "target_key": ""}])],
        })
    assert ei.value.status_code == 400 and "缺少监控项 Key" in ei.value.detail

    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "nodes": [_node(-1, "A"), _node(-2, "B")],
            "edges": [dict(_edge(-1, -2), item_links=[
                {"source_key": "a", "target_key": "b"},
                {"source_key": "a", "target_key": "b"}])],
        })
    assert ei.value.status_code == 400 and "监控项级关联重复" in ei.value.detail
    assert db.query(BizNode).count() == 0 and db.query(BizEdge).count() == 0
