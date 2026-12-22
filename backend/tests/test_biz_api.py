"""业务链 API 单元测试（统一节点模型）。

节点 = Zabbix 主机 + 监控项（metrics）+ 健康触发器（triggers）。
覆盖：CRUD、负 id 映射、整体保存 diff、环/重复校验、监控项级关联校验与传播、
触发器实时状态（同主机多节点隔离/无触发器未知/不可达降级）、
host-items / host-triggers 端点、乐观锁 409、权限。
"""

import asyncio
from io import BytesIO

import pytest
from fastapi import HTTPException, UploadFile
from pydantic import ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from starlette.datastructures import Headers

from app.database import Base
from app.models.models import (
    BizChain, BizNode, BizEdge, BizIcon, InspectionResult, InspectionTask,
    InspectionTemplate, Severity, TaskStatus,
)
from app.routers import business as biz
from app.schemas.business import BizChainCreate, BizChainSave
from app.services import chain_state as cs
from app.services.biz_group import trigger_signature_token


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine, tables=[
        BizChain.__table__, BizNode.__table__, BizEdge.__table__, BizIcon.__table__,
        InspectionTemplate.__table__, InspectionTask.__table__, InspectionResult.__table__,
    ])
    s = sessionmaker(bind=engine)()
    cs.invalidate_live_signals_cache()
    yield s
    s.close()


ADMIN = type("TP", (), {"sub": "admin", "role": "admin", "pv": 0})()
VIEWER = type("TP", (), {"sub": "viewer", "role": "viewer", "pv": 0})()

M_CPU = {"itemid": "1001", "key_": "system.cpu.util", "name": "CPU 使用率", "unit": "%"}
M_DISK = {"itemid": "1002", "key_": "vfs.fs.size", "name": "磁盘使用率", "unit": "%"}
M_SVC = {"itemid": "2001", "key_": "svc.port", "name": "服务端口", "unit": ""}
T_CPU = {"triggerid": "9001", "description": "CPU 过高", "priority": 4,
         "itemids": ["1001"]}
T_DISK = {"triggerid": "9002", "description": "磁盘过高", "priority": 4,
          "itemids": ["1002"]}
T_SVC = {"triggerid": "9003", "description": "服务端口异常", "priority": 4,
         "itemids": ["2001"]}


def _call(fn, *a, **kw):
    return asyncio.run(fn(*a, **kw))


def _create_chain(db, name="支付服务", **kw):
    return _call(biz.create_chain, BizChainCreate(name=name, **kw),
                 db=db, user=ADMIN, _r=ADMIN)


def _save(db, cid, payload: dict, user=ADMIN):
    return _call(biz.save_chain, cid, BizChainSave(**payload), db=db, user=user, _r=user)


def _node(nid, name, host_id=7, metrics=None, triggers=None, **kw):
    d = dict(id=nid, name=name, host_id=host_id, host_name=f"host{host_id}",
             metrics=[dict(M_CPU)] if metrics is None else metrics,
             triggers=[dict(T_CPU)] if triggers is None else triggers,
             pos_x=0.0, pos_y=0.0)
    d.update(kw)
    return d


def _edge(s, t, strength="strong", eid=None):
    return dict(id=eid, source_id=s, target_id=t, strength=strength)


class FakeZabbix:
    def __init__(self, triggers=None, problems=None, error=None):
        self.triggers = triggers or []
        self.problems = problems or []
        self.error = error
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def call(self, method, params=None):
        params = params or {}
        self.calls.append((method, params))
        if self.error:
            raise self.error
        if method == "trigger.get":
            ids = set(params.get("triggerids") or [])
            return [t for t in self.triggers if not ids or t.get("triggerid") in ids]
        if method == "problem.get":
            ids = set(params.get("objectids") or [])
            return [p for p in self.problems if not ids or p.get("objectid") in ids]
        if method == "item.get":
            return []
        return []


def _patch_client(monkeypatch, client):
    async def _factory(user=None):
        return client
    monkeypatch.setattr(biz, "get_zabbix_client", _factory)


def _live(monkeypatch, triggers=None, problems=None, error=None):
    client = FakeZabbix(triggers=triggers, problems=problems, error=error)
    _patch_client(monkeypatch, client)
    return client


def _two_node_chain(db, strength="strong"):
    """应用(-1, host8) 依赖 数据库(-2, host7)；根=应用。"""
    c = _create_chain(db)
    return _save(db, c["id"], {
        "nodes": [
            _node(-1, "支付网关", host_id=8, metrics=[dict(M_SVC)], triggers=[dict(T_SVC)]),
            _node(-2, "数据库主机", host_id=7, metrics=[dict(M_DISK)],
                  triggers=[dict(T_DISK)]),
        ],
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
    assert got["nodes"][0]["metrics"] == [M_SVC]
    assert got["nodes"][0]["triggers"] == [T_SVC]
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
    assert edge["source_id"] == app_node["id"] and edge["target_id"] == dev_node["id"]
    assert detail["root_node_ids"] == [app_node["id"]]
    assert app_node["host_id"] == 8 and dev_node["host_id"] == 7


def test_save_node_scoring_controls_roundtrip(db):
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [
            _node(-1, "A", score_enabled=False, propagate_enabled=False, weight=2.5),
            _node(-2, "B"),
        ],
        "edges": [], "root_node_ids": [-2],
    })
    by_name = {n["name"]: n for n in detail["nodes"]}
    assert by_name["A"]["score_enabled"] is False
    assert by_name["A"]["propagate_enabled"] is False
    assert by_name["A"]["weight"] == 2.5
    # 旧 payload 未传新字段时按默认值落库
    assert by_name["B"]["score_enabled"] is True
    assert by_name["B"]["propagate_enabled"] is True
    assert by_name["B"]["weight"] == 1.0


def test_live_weighted_score(db, monkeypatch):
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [
            _node(-1, "支付网关", host_id=8, metrics=[dict(M_SVC)],
                  triggers=[dict(T_SVC)], weight=3),
            _node(-2, "数据库主机", host_id=7, metrics=[dict(M_DISK)],
                  triggers=[dict(T_DISK)], weight=1),
        ],
        "edges": [_edge(-1, -2)],
        "root_node_ids": [-1],
    })
    _live(monkeypatch, triggers=[
        {"triggerid": "9002", "value": "1", "priority": "4"},
        {"triggerid": "9003", "value": "0", "priority": "4"},
    ], problems=[{"objectid": "9002", "severity": 4}])
    st = _call(biz.get_chain_status, detail["id"], db=db, user=VIEWER)
    assert st["status"] == "critical"
    assert st["score"] == 75.0  # 应用 100*3 + 数据库 0*1，除以 4


def test_live_score_disabled_node_still_propagates(db, monkeypatch):
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [
            _node(-1, "支付网关", host_id=8, metrics=[dict(M_SVC)],
                  triggers=[dict(T_SVC)]),
            _node(-2, "数据库主机", host_id=7, metrics=[dict(M_DISK)],
                  triggers=[dict(T_DISK)], score_enabled=False),
        ],
        "edges": [_edge(-1, -2)],
        "root_node_ids": [-1],
    })
    _live(monkeypatch, triggers=[
        {"triggerid": "9002", "value": "1", "priority": "4"},
        {"triggerid": "9003", "value": "0", "priority": "4"},
    ], problems=[{"objectid": "9002", "severity": 4}])
    st = _call(biz.get_chain_status, detail["id"], db=db, user=VIEWER)
    app_id = next(n["id"] for n in detail["nodes"] if n["name"] == "支付网关")
    assert st["nodes"][app_id]["final"] == "critical"  # 仍参与传播
    assert st["status"] == "critical"
    assert st["score"] == 100.0  # 数据库关闭评分，不拉低服务分


def test_live_propagate_disabled_node_isolated(db, monkeypatch):
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [
            _node(-1, "支付网关", host_id=8, metrics=[dict(M_SVC)],
                  triggers=[dict(T_SVC)]),
            _node(-2, "数据库主机", host_id=7, metrics=[dict(M_DISK)],
                  triggers=[dict(T_DISK)], propagate_enabled=False),
        ],
        "edges": [_edge(-1, -2)],
        "root_node_ids": [-1],
    })
    _live(monkeypatch, triggers=[
        {"triggerid": "9002", "value": "1", "priority": "4"},
        {"triggerid": "9003", "value": "0", "priority": "4"},
    ], problems=[{"objectid": "9002", "severity": 4}])
    st = _call(biz.get_chain_status, detail["id"], db=db, user=VIEWER)
    app_id = next(n["id"] for n in detail["nodes"] if n["name"] == "支付网关")
    dev_id = next(n["id"] for n in detail["nodes"] if n["name"] == "数据库主机")
    assert st["nodes"][app_id]["final"] == "healthy"  # 不接收传播
    assert st["nodes"][dev_id]["final"] == "critical"  # 保留自身展示状态
    assert st["status"] == "healthy"
    assert st["score"] == 100.0


def test_save_diff_update_add_remove(db):
    detail = _two_node_chain(db)
    cid = detail["id"]
    app_id, dev_id = detail["nodes"][0]["id"], detail["nodes"][1]["id"]
    edge_id = detail["edges"][0]["id"]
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
        "nodes": [_node(app_id, "支付网关", host_id=8, metrics=[dict(M_SVC)],
                        triggers=[dict(T_SVC)]),
                  _node(dev_id, "数据库主机", host_id=7, metrics=[dict(M_DISK)],
                        triggers=[dict(T_DISK)])],
        "edges": [_edge(app_id, dev_id, "weak", eid=edge_id)],
        "root_node_ids": [app_id],
    })
    assert out["edges"][0]["id"] == edge_id and out["edges"][0]["strength"] == "weak"


def test_save_unknown_positive_node_400(db):
    c = _create_chain(db)
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {"nodes": [_node(999, "幽灵")], "edges": []})
    assert ei.value.status_code == 400 and "节点不存在" in ei.value.detail


def test_save_edge_dangling_ref_400(db):
    c = _create_chain(db)
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {"nodes": [_node(-1, "A")], "edges": [_edge(-1, -2)]})
    assert ei.value.status_code == 400


# ─── 统一节点必填校验 ─────────────────────────────────────

def test_save_node_requires_host_metrics_triggers(db):
    c = _create_chain(db)
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {"nodes": [_node(-1, "A", host_id=None)], "edges": []})
    assert ei.value.status_code == 400 and "未选择主机" in ei.value.detail
    assert db.query(BizNode).count() == 0

    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {"nodes": [_node(-1, "A", metrics=[])], "edges": []})
    assert ei.value.status_code == 400 and "未选择监控项" in ei.value.detail
    assert db.query(BizNode).count() == 0

    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {"nodes": [_node(-1, "A", triggers=[])], "edges": []})
    assert ei.value.status_code == 400 and "未选择健康触发器" in ei.value.detail
    assert db.query(BizNode).count() == 0


def test_save_node_metrics_triggers_dedup_and_clean(db):
    c = _create_chain(db)
    out = _save(db, c["id"], {
        "nodes": [_node(-1, "A", metrics=[dict(M_CPU), dict(M_CPU), {
            "itemid": "1001", "key_": "system.cpu.util", "name": "CPU", "unit": "%"}],
            triggers=[dict(T_CPU), dict(T_CPU), {
                "triggerid": "9001", "description": "CPU", "priority": "3",
                "itemids": ["1001"]}])],
        "edges": [],
    })
    n = out["nodes"][0]
    assert len(n["metrics"]) == 1 and n["metrics"][0]["key_"] == "system.cpu.util"
    assert len(n["triggers"]) == 1 and n["triggers"][0]["priority"] == 4


def test_save_missing_metric_key_400_without_internal_id(db):
    c = _create_chain(db)
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "nodes": [_node(-1, "节点甲", metrics=[{"itemid": "1001", "name": "CPU"}])],
            "edges": [],
        })
    assert ei.value.status_code == 400
    assert "节点甲" in ei.value.detail and "监控项" in ei.value.detail
    assert "1001" not in ei.value.detail


# ─── DAG 校验 ─────────────────────────────────────────────

def test_save_cycle_400_and_rollback(db):
    c = _create_chain(db)
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "nodes": [_node(-1, "A"), _node(-2, "B")],
            "edges": [_edge(-1, -2), _edge(-2, -1)],
        })
    assert ei.value.status_code == 400 and "依赖关系存在环" in ei.value.detail
    assert db.query(BizNode).count() == 0 and db.query(BizEdge).count() == 0


def test_save_self_loop_400(db):
    c = _create_chain(db)
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {"nodes": [_node(-1, "A")], "edges": [_edge(-1, -1)]})
    assert ei.value.status_code == 400 and "依赖关系存在环" in ei.value.detail


# ─── 实时触发器状态与传播 ─────────────────────────────────

def test_live_trigger_problem_status(db, monkeypatch):
    help_node = {
        "nodes": [_node(-1, "DB", host_id=7, metrics=[dict(M_CPU)], triggers=[dict(T_CPU)])],
        "edges": [], "root_node_ids": [-1],
    }
    c = _create_chain(db)
    detail = _save(db, c["id"], help_node)
    node_id = detail["nodes"][0]["id"]

    _live(monkeypatch, triggers=[{"triggerid": "9001", "value": "1", "priority": "4"}],
          problems=[{"objectid": "9001", "severity": 4}])
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    assert st["nodes"][node_id]["base"] == "critical"
    assert st["nodes"][node_id]["final"] == "critical"
    assert st["status"] == "critical" and st["score"] == 0.0

    _live(monkeypatch, triggers=[{"triggerid": "9001", "value": "0", "priority": "4"}])
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    assert st["nodes"][node_id]["final"] == "healthy"
    assert st["nodes"][node_id]["score"] == 100.0
    assert st["status"] == "healthy"


def test_live_multiple_triggers_take_worst(db, monkeypatch):
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [_node(-1, "DB", metrics=[dict(M_CPU), dict(M_DISK)],
                        triggers=[dict(T_CPU), dict(T_DISK)])],
        "edges": [], "root_node_ids": [-1],
    })
    node_id = detail["nodes"][0]["id"]
    _live(monkeypatch, triggers=[
        {"triggerid": "9001", "value": "1", "priority": "2"},
        {"triggerid": "9002", "value": "1", "priority": "5"},
    ], problems=[
        {"objectid": "9001", "severity": 2},
        {"objectid": "9002", "severity": 5},
    ])
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    assert st["nodes"][node_id]["base"] == "critical"
    assert st["status"] == "critical"


def test_same_host_multiple_nodes_isolated(db, monkeypatch):
    """同主机两个节点选择不同触发器：状态各按自身触发器集合计算。"""
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [
            _node(-1, "节点A", host_id=7, metrics=[dict(M_CPU)], triggers=[dict(T_CPU)]),
            _node(-2, "节点B", host_id=7, metrics=[dict(M_DISK)], triggers=[dict(T_DISK)]),
        ],
        "edges": [], "root_node_ids": [-1, -2],
    })
    a_id, b_id = detail["nodes"][0]["id"], detail["nodes"][1]["id"]
    client = _live(monkeypatch, triggers=[
        {"triggerid": "9001", "value": "1", "priority": "4"},
        {"triggerid": "9002", "value": "0", "priority": "4"},
    ], problems=[{"objectid": "9001", "severity": 4}])
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    assert st["nodes"][a_id]["final"] == "critical"
    assert st["nodes"][b_id]["final"] == "healthy" and st["nodes"][b_id]["score"] == 100.0
    # 状态查询只需一次 trigger.get（合并所选触发器），problem.get 仅查活跃问题
    trigger_calls = [p for m, p in client.calls if m == "trigger.get"]
    assert len(trigger_calls) == 1
    assert set(trigger_calls[0]["triggerids"]) == {"9001", "9002"}


def test_live_signals_zabbix_unreachable_degrades_unknown(db, monkeypatch):
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [_node(-1, "DB", triggers=[dict(T_CPU)])],
        "edges": [], "root_node_ids": [-1],
    })
    _live(monkeypatch, error=RuntimeError("zabbix down"))
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    node_id = detail["nodes"][0]["id"]
    assert st["nodes"][node_id]["final"] == "unknown"
    assert st["status"] == "unknown"
    assert st["status_error"] and "zabbix down" in st["status_error"]


def test_list_detail_and_save_expose_status_error(db, monkeypatch):
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [_node(-1, "DB", triggers=[dict(T_CPU)])],
        "edges": [], "root_node_ids": [-1],
    })
    node_id = detail["nodes"][0]["id"]
    client = _live(monkeypatch, error=RuntimeError("zabbix down"))
    cs.invalidate_live_signals_cache()

    lst = _call(biz.list_chains, db=db, user=VIEWER)
    assert lst[0]["status_error"] and "zabbix down" in lst[0]["status_error"]

    got = _call(biz.get_chain, c["id"], db=db, user=VIEWER)
    assert got["status_error"] and "zabbix down" in got["status_error"]

    off = _call(biz.get_chain, c["id"], with_status=False, db=db, user=VIEWER)
    assert off["status_error"] is None

    saved = _call(
        biz.save_chain, c["id"],
        BizChainSave(
            name="支付服务改名",
            nodes=[_node(node_id, "DB", triggers=[dict(T_CPU)])],
            edges=[], root_node_ids=[node_id], version=detail["version"],
        ),
        with_status=True, db=db, user=ADMIN, _r=ADMIN,
    )
    assert saved["status_error"] and "zabbix down" in saved["status_error"]

    client.error = None
    client.triggers = [{"triggerid": "9001", "value": "0", "priority": "4"}]
    cs.invalidate_live_signals_cache()
    lst = _call(biz.list_chains, db=db, user=VIEWER)
    assert lst[0]["status_error"] is None
    got = _call(biz.get_chain, c["id"], db=db, user=VIEWER)
    assert got["status_error"] is None


def test_live_signals_missing_trigger_unknown(db, monkeypatch):
    """所选触发器在 Zabbix 返回结果中缺失 = unknown（非 healthy）。"""
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [_node(-1, "DB", triggers=[dict(T_CPU)])],
        "edges": [], "root_node_ids": [-1],
    })
    _live(monkeypatch, triggers=[])
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    assert st["nodes"][detail["nodes"][0]["id"]]["final"] == "unknown"


def test_node_without_matching_metric_items_uses_trigger_base_only(db, monkeypatch):
    """监控项与触发器 itemids 无交集：节点状态仍由触发器决定，不会误判健康。"""
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [_node(-1, "DB", metrics=[dict(M_CPU)], triggers=[dict(T_DISK)])],
        "edges": [], "root_node_ids": [-1],
    })
    node_id = detail["nodes"][0]["id"]
    _live(monkeypatch, triggers=[{"triggerid": "9002", "value": "1", "priority": "4"}],
          problems=[{"objectid": "9002", "severity": 4}])
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    assert st["nodes"][node_id]["base"] == "critical"


def test_critical_propagates_to_app_root(db, monkeypatch):
    detail = _two_node_chain(db)
    cid = detail["id"]
    app_id, dev_id = detail["nodes"][0]["id"], detail["nodes"][1]["id"]
    _live(monkeypatch, triggers=[
        {"triggerid": "9002", "value": "1", "priority": "4"},
        {"triggerid": "9003", "value": "0", "priority": "4"},
    ], problems=[{"objectid": "9002", "severity": 4}])
    st = _call(biz.get_chain_status, cid, db=db, user=VIEWER)
    assert st["nodes"][dev_id]["final"] == "critical"
    assert st["nodes"][app_id]["base"] == "healthy"
    assert st["nodes"][app_id]["final"] == "critical"
    assert st["nodes"][app_id]["blame_path"] == [app_id, dev_id]
    assert st["status"] == "critical" and st["score"] == 50.0  # DB 0 分 + 应用 100 分
    assert st["blame_node_id"] == dev_id and st["blame_path"] == [app_id, dev_id]

    lst = _call(biz.list_chains, db=db, user=VIEWER)
    assert lst[0]["status"]["status"] == "critical" and lst[0]["status"]["score"] == 50.0
    assert lst[0]["blame_node_name"] == detail["nodes"][1]["name"]
    got = _call(biz.get_chain, cid, db=db, user=VIEWER)
    assert got["blame_node_name"] == detail["nodes"][1]["name"]
    assert got["nodes"][0]["state"]["final"] == "critical"
    assert got["status"]["status"] == "critical"


def test_weak_dependency_downgrades_to_warning(db, monkeypatch):
    detail = _two_node_chain(db, strength="weak")
    cid = detail["id"]
    app_id = detail["nodes"][0]["id"]
    _live(monkeypatch, triggers=[
        {"triggerid": "9002", "value": "1", "priority": "4"},
        {"triggerid": "9003", "value": "0", "priority": "4"},
    ], problems=[{"objectid": "9002", "severity": 4}])
    st = _call(biz.get_chain_status, cid, db=db, user=VIEWER)
    assert st["nodes"][app_id]["final"] == "warning"
    assert st["status"] == "warning"


def test_no_signal_unknown(db):
    detail = _two_node_chain(db)
    st = _call(biz.get_chain_status, detail["id"], db=db, user=VIEWER)
    # 未 mock Zabbix 时降级 unknown
    assert st["status"] == "unknown" and st["score"] is None
    assert all(s["final"] == "unknown" for s in st["nodes"].values())


def test_get_chain_without_status_skips_zabbix(db, monkeypatch):
    detail = _two_node_chain(db)

    async def boom(*a, **kw):
        raise AssertionError("with_status=false 不应采集 Zabbix 实时状态")

    monkeypatch.setattr(biz, "_live_signals_detailed", boom)
    got = _call(biz.get_chain, detail["id"], with_status=False, db=db, user=VIEWER)
    assert got["id"] == detail["id"]
    assert got["status_error"] is None
    assert len(got["nodes"]) == len(detail["nodes"])
    assert len(got["edges"]) == len(detail["edges"])
    root_id = detail["nodes"][0]["id"]
    assert got["status"] == {"status": "unknown", "score": None,
                             "blame_node_id": root_id, "blame_path": [root_id]}
    assert all(n["state"]["base"] == "unknown" and n["state"]["final"] == "unknown"
               and n["state"]["blame_path"] == [n["id"]]
               for n in got["nodes"])


def test_save_chain_without_status_skips_zabbix(db, monkeypatch):
    detail = _two_node_chain(db)
    app_node, dev_node = detail["nodes"]

    async def boom(*a, **kw):
        raise AssertionError("with_status=false 不应采集 Zabbix 实时状态")

    monkeypatch.setattr(biz, "_live_signals_detailed", boom)
    out = _call(
        biz.save_chain,
        detail["id"],
        BizChainSave(name="支付服务V2", nodes=[
            _node(app_node["id"], "支付网关", host_id=8, metrics=[dict(M_SVC)],
                  triggers=[dict(T_SVC)]),
            _node(dev_node["id"], "数据库主机", host_id=7, metrics=[dict(M_DISK)],
                  triggers=[dict(T_DISK)]),
        ], edges=[_edge(app_node["id"], dev_node["id"])], root_node_ids=[app_node["id"]],
            version=detail["version"]),
        with_status=False,
        db=db, user=ADMIN, _r=ADMIN,
    )
    assert out["name"] == "支付服务V2"
    assert out["version"] == detail["version"] + 1
    assert out["status_error"] is None
    assert out["status"]["status"] == "unknown"
    assert out["status"]["score"] is None
    assert out["status"]["blame_node_id"] == app_node["id"]
    assert all(n["state"]["base"] == "unknown" and n["state"]["final"] == "unknown"
               for n in out["nodes"])


def test_list_multiple_chains_batch_status(db, monkeypatch):
    d1 = _two_node_chain(db)
    c2 = _create_chain(db, name="物流服务", sort_order=1)
    _save(db, c2["id"], {"nodes": [_node(-1, "物流主机", host_id=9)],
                         "edges": [], "root_node_ids": [-1]})
    _live(monkeypatch, triggers=[
        {"triggerid": "9002", "value": "1", "priority": "4"},
        {"triggerid": "9003", "value": "0", "priority": "4"},
        {"triggerid": "9001", "value": "0", "priority": "4"},
    ], problems=[{"objectid": "9002", "severity": 4}])
    lst = _call(biz.list_chains, db=db, user=VIEWER)
    assert len(lst) == 2
    by_id = {c["id"]: c for c in lst}
    assert by_id[d1["id"]]["status"]["status"] == "critical"
    assert by_id[c2["id"]]["status"]["status"] == "healthy"
    assert by_id[c2["id"]]["node_count"] == 1


def test_list_chains_batches_edge_query(db, monkeypatch):
    """多链列表只做一次 patrol_biz_edges 查询，避免逐链 N+1。"""
    d1 = _two_node_chain(db)
    d2 = _two_node_chain(db)
    _live(monkeypatch, triggers=[
        {"triggerid": "9002", "value": "0", "priority": "4"},
        {"triggerid": "9003", "value": "0", "priority": "4"},
    ])
    edge_selects: list[str] = []

    def _record(conn, cursor, statement, parameters, context, executemany):
        s = statement.lstrip().lower()
        if s.startswith("select") and "patrol_biz_edges" in s:
            edge_selects.append(statement)

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", _record)
    try:
        lst = _call(biz.list_chains, db=db, user=VIEWER)
    finally:
        event.remove(engine, "before_cursor_execute", _record)
    assert {c["id"] for c in lst} == {d1["id"], d2["id"]}
    assert len(edge_selects) == 1


def test_status_cache_ttl_force_and_save_invalidation(db, monkeypatch):
    """TTL 内复用采集；force 绕过；保存后定义变更立即失效。"""
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [_node(-1, "DB", triggers=[dict(T_CPU)])],
        "edges": [], "root_node_ids": [-1],
    })
    node_id = detail["nodes"][0]["id"]
    client = FakeZabbix(
        triggers=[{"triggerid": "9001", "value": "1", "priority": "5"}],
        problems=[{"objectid": "9001", "severity": 5}],
    )
    _patch_client(monkeypatch, client)
    cs.invalidate_live_signals_cache()

    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    assert st["status"] == "critical"
    trigger_calls = lambda: sum(1 for m, _ in client.calls if m == "trigger.get")
    assert trigger_calls() == 1

    # TTL 内即使上游变化也返回缓存；force 立即绕过缓存取新值。
    client.triggers = [{"triggerid": "9001", "value": "0", "priority": "5"}]
    client.problems = []
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    assert st["status"] == "critical"
    assert trigger_calls() == 1
    st = _call(biz.get_chain_status, c["id"], force=True, db=db, user=VIEWER)
    assert st["status"] == "healthy"
    assert trigger_calls() == 2

    # 保存定义后旧缓存失效；随后 /status 必须重新采集。
    _call(
        biz.save_chain, c["id"],
        BizChainSave(
            name="支付服务改名",
            nodes=[_node(node_id, "DB", triggers=[dict(T_CPU)])],
            edges=[], root_node_ids=[node_id], version=detail["version"],
        ),
        with_status=False, db=db, user=ADMIN, _r=ADMIN,
    )
    client.triggers = [{"triggerid": "9001", "value": "1", "priority": "5"}]
    client.problems = [{"objectid": "9001", "severity": 5}]
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    assert st["status"] == "critical"
    assert trigger_calls() == 3


def test_status_failure_not_cached(db, monkeypatch):
    """Zabbix 采集异常降级 unknown 但不缓存，恢复后下一次立即重采。"""
    c = _create_chain(db)
    _save(db, c["id"], {
        "nodes": [_node(-1, "DB", triggers=[dict(T_CPU)])],
        "edges": [], "root_node_ids": [-1],
    })
    client = FakeZabbix(error=RuntimeError("zabbix down"))
    _patch_client(monkeypatch, client)
    cs.invalidate_live_signals_cache()

    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    assert st["status"] == "unknown"
    assert st["status_error"]
    client.error = None
    client.triggers = [{"triggerid": "9001", "value": "1", "priority": "5"}]
    client.problems = [{"objectid": "9001", "severity": 5}]
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    assert st["status"] == "critical"
    assert st["status_error"] is None
    assert sum(1 for m, _ in client.calls if m == "trigger.get") == 2


def test_firing_trigger_without_problem_does_not_fallback_priority(db, monkeypatch):
    """活动触发器缺少 problem 记录：严重度 unknown，不拿配置 priority 冒充故障级别。"""
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [_node(-1, "DB", triggers=[dict(T_CPU)])],
        "edges": [], "root_node_ids": [-1],
    })
    _live(monkeypatch, triggers=[{"triggerid": "9001", "value": "1", "priority": "5"}])
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    assert st["nodes"][detail["nodes"][0]["id"]]["final"] == "unknown"
    assert st["status"] == "unknown" and st["status_error"] is None


def test_problem_query_failure_keeps_determinable_healthy_nodes(db, monkeypatch):
    """problem.get 失败：返回错误且保留 value=0 的可确定健康节点。"""
    class ProblemDown(FakeZabbix):
        async def call(self, method, params=None):
            if method == "problem.get":
                raise RuntimeError("problem down")
            return await super().call(method, params)

    client = ProblemDown(triggers=[
        {"triggerid": "9001", "value": "0", "priority": "4"},
        {"triggerid": "9002", "value": "1", "priority": "4"},
    ])
    _patch_client(monkeypatch, client)
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [
            _node(-1, "健康节点", host_id=7, triggers=[dict(T_CPU)]),
            _node(-2, "故障节点", host_id=8, metrics=[dict(M_DISK)],
                  triggers=[dict(T_DISK)]),
        ],
        "edges": [], "root_node_ids": [-1],
    })
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    healthy_id = next(n["id"] for n in detail["nodes"] if n["name"] == "健康节点")
    failing_id = next(n["id"] for n in detail["nodes"] if n["name"] == "故障节点")
    assert st["nodes"][healthy_id]["final"] == "healthy"
    assert st["nodes"][failing_id]["final"] == "unknown"
    assert st["status"] == "healthy"
    assert st["status_error"] and "problem" in st["status_error"]


def test_live_signals_concurrent_single_flight(monkeypatch):
    """普通并发请求单飞；force 独立采集，不复用旧在途结果。"""
    class SlowClient(FakeZabbix):
        async def call(self, method, params=None):
            await asyncio.sleep(0.03)
            return await super().call(method, params)

    client = SlowClient(triggers=[
        {"triggerid": "9001", "value": "1", "priority": "5"}],
        problems=[{"objectid": "9001", "severity": 5}])
    factory_calls = 0

    async def factory(user=None):
        nonlocal factory_calls
        factory_calls += 1
        return client

    node = BizNode(id=101, chain_id=1, target_type="host", host_id=7,
                   metrics=[dict(M_CPU)], triggers=[dict(T_CPU)])
    cs.invalidate_live_signals_cache()

    async def _run():
        return await asyncio.gather(
            cs.live_signals_for_nodes([node], factory),
            cs.live_signals_for_nodes([node], factory),
            cs.live_signals_for_nodes([node], factory, force=True),
        )

    results = asyncio.run(_run())
    # 两个普通请求共享一次采集；force 不受在途普通任务约束，单独触发一次采集。
    assert factory_calls == 2
    assert sum(1 for m, _ in client.calls if m == "trigger.get") == 2
    assert all(r[101]["9001"] == "critical" for r in results)


def test_force_refresh_does_not_let_stale_inflight_overwrite_cache(monkeypatch):
    """force 采集先完成时，更早启动的普通采集不得把旧结果写回缓存。"""
    entered = asyncio.Event()
    release = asyncio.Event()

    class SlowOldClient(FakeZabbix):
        async def call(self, method, params=None):
            if method == "trigger.get":
                entered.set()
                await release.wait()
            return await super().call(method, params)

    old_client = SlowOldClient(triggers=[
        {"triggerid": "9001", "value": "1", "priority": "5"}],
        problems=[{"objectid": "9001", "severity": 5}])
    new_client = FakeZabbix(triggers=[
        {"triggerid": "9001", "value": "0", "priority": "5"}])
    factory_calls = 0

    async def factory(user=None):
        nonlocal factory_calls
        factory_calls += 1
        return old_client if factory_calls == 1 else new_client

    node = BizNode(id=102, chain_id=1, target_type="host", host_id=7,
                   metrics=[dict(M_CPU)], triggers=[dict(T_CPU)])
    cs.invalidate_live_signals_cache()

    async def _run():
        old_task = asyncio.create_task(
            cs.live_signals_for_nodes_detailed([node], factory))
        await entered.wait()
        forced, _ = await cs.live_signals_for_nodes_detailed([node], factory, force=True)
        release.set()
        old, _ = await old_task
        return forced, old

    forced, old = asyncio.run(_run())
    assert forced[102]["9001"] == "healthy"
    assert old[102]["9001"] == "critical"
    cached, err = asyncio.run(cs.live_signals_for_nodes_detailed([node], factory))
    assert err is None and cached[102]["9001"] == "healthy"
    assert factory_calls == 2


# ─── 监控项级关联 ─────────────────────────────────────────

def _item_level_chain(db, target_key):
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [
            _node(-1, "支付网关", host_id=8, metrics=[dict(M_SVC)], triggers=[dict(T_SVC)]),
            _node(-2, "数据库主机", host_id=7, metrics=[dict(M_CPU), dict(M_DISK)],
                  triggers=[dict(T_CPU), dict(T_DISK)]),
        ],
        "edges": [dict(_edge(-1, -2), item_links=[
            {"source_key": "svc.port", "target_key": target_key}])],
        "root_node_ids": [-1],
    })
    return c["id"], detail["nodes"][0]["id"], detail["nodes"][1]["id"]


def test_item_level_link_propagates_disk_to_app(db, monkeypatch):
    cid, app_id, dev_id = _item_level_chain(db, "vfs.fs.size")
    _live(monkeypatch, triggers=[
        {"triggerid": "9001", "value": "0", "priority": "4"},
        {"triggerid": "9002", "value": "1", "priority": "4"},
        {"triggerid": "9003", "value": "0", "priority": "4"},
    ], problems=[{"objectid": "9002", "severity": 4}])
    st = _call(biz.get_chain_status, cid, db=db, user=VIEWER)
    assert st["nodes"][dev_id]["final"] == "critical"
    assert st["nodes"][app_id]["final"] == "critical"
    assert st["nodes"][app_id]["blame_path"] == [app_id, dev_id]
    assert st["status"] == "critical"


def test_item_level_unlinked_fault_not_propagated(db, monkeypatch):
    cid, app_id, _ = _item_level_chain(db, "system.cpu.util")
    _live(monkeypatch, triggers=[
        {"triggerid": "9001", "value": "0", "priority": "4"},
        {"triggerid": "9002", "value": "1", "priority": "4"},
        {"triggerid": "9003", "value": "0", "priority": "4"},
    ], problems=[{"objectid": "9002", "severity": 4}])
    st = _call(biz.get_chain_status, cid, db=db, user=VIEWER)
    assert st["nodes"][app_id]["final"] == "healthy"
    assert st["status"] == "healthy"


def test_item_level_weak_degrades(db, monkeypatch):
    c = _create_chain(db)
    detail = _save(db, c["id"], {
        "nodes": [
            _node(-1, "支付网关", host_id=8, metrics=[dict(M_SVC)], triggers=[dict(T_SVC)]),
            _node(-2, "数据库主机", host_id=7, metrics=[dict(M_CPU), dict(M_DISK)],
                  triggers=[dict(T_CPU), dict(T_DISK)]),
        ],
        "edges": [dict(_edge(-1, -2, "weak"), item_links=[
            {"source_key": "svc.port", "target_key": "vfs.fs.size"}])],
        "root_node_ids": [-1],
    })
    _live(monkeypatch, triggers=[
        {"triggerid": "9001", "value": "0", "priority": "4"},
        {"triggerid": "9002", "value": "1", "priority": "4"},
        {"triggerid": "9003", "value": "0", "priority": "4"},
    ], problems=[{"objectid": "9002", "severity": 4}])
    st = _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)
    assert st["nodes"][detail["nodes"][0]["id"]]["final"] == "warning"
    assert st["status"] == "warning"


def test_item_links_and_metrics_triggers_save_roundtrip(db):
    c = _create_chain(db)
    links = [{"source_key": "svc.port", "target_key": "vfs.fs.size"}]
    detail = _save(db, c["id"], {
        "nodes": [
            _node(-1, "应用", host_id=8, metrics=[dict(M_SVC)], triggers=[dict(T_SVC)]),
            _node(-2, "主机", host_id=7, metrics=[dict(M_DISK)], triggers=[dict(T_DISK)]),
        ],
        "edges": [dict(_edge(-1, -2), item_links=links)],
        "root_node_ids": [-1],
    })
    assert detail["edges"][0]["item_links"] == links
    assert detail["nodes"][0]["metrics"] == [M_SVC]
    assert detail["nodes"][0]["triggers"] == [T_SVC]
    nid, did, eid = detail["nodes"][0]["id"], detail["nodes"][1]["id"], detail["edges"][0]["id"]
    links2 = [{"source_key": "svc.http", "target_key": "system.cpu.util"}]
    out = _save(db, c["id"], {
        "nodes": [
            _node(nid, "应用", host_id=8, metrics=[{
                "itemid": "2002", "key_": "svc.http", "name": "HTTP", "unit": ""}],
                triggers=[dict(T_SVC)]),
            _node(did, "主机", host_id=7, metrics=[dict(M_CPU)], triggers=[dict(T_CPU)]),
        ],
        "edges": [dict(_edge(nid, did, eid=eid), item_links=links2)],
        "root_node_ids": [nid],
    })
    assert out["edges"][0]["item_links"] == links2
    assert out["nodes"][0]["metrics"][0]["key_"] == "svc.http"
    got = _call(biz.get_chain, c["id"], db=db, user=VIEWER)
    assert got["edges"][0]["item_links"] == links2


def test_edge_sides_and_style_roundtrip(db):
    c = _create_chain(db)
    style = {"shape": "curve", "color": "#2563eb", "width": 2.5, "dash": "dashed"}
    detail = _save(db, c["id"], {
        "nodes": [_node(-1, "应用", host_id=8), _node(-2, "主机", host_id=7)],
        "edges": [dict(_edge(-1, -2), source_side="right", target_side="left", style=style)],
        "root_node_ids": [-1],
    })
    e0 = detail["edges"][0]
    assert (e0["source_side"], e0["target_side"]) == ("right", "left")
    assert e0["style"] == style
    nid, did, eid = detail["nodes"][0]["id"], detail["nodes"][1]["id"], e0["id"]
    out = _save(db, c["id"], {
        "nodes": [_node(nid, "应用", host_id=8), _node(did, "主机", host_id=7)],
        "edges": [dict(_edge(nid, did, eid=eid), source_side="bottom",
                       target_side="top", style=None)],
        "root_node_ids": [nid],
    })
    assert out["edges"][0]["source_side"] == "bottom"
    assert out["edges"][0]["style"] is None
    with pytest.raises(ValidationError):
        BizChainSave(**{"nodes": [], "edges": [
            {"source_id": 1, "target_id": 2, "source_side": "middle"}]})


def test_edge_advanced_style_roundtrip(db):
    c = _create_chain(db)
    style = {"shape": "ortho", "width": 2.5, "dash": "dashdot", "rainbow": True}
    detail = _save(db, c["id"], {
        "nodes": [_node(-1, "应用", host_id=8), _node(-2, "主机", host_id=7)],
        "edges": [dict(_edge(-1, -2), style=style)],
        "root_node_ids": [-1],
    })
    assert detail["edges"][0]["style"] == style
    nid, did, eid = detail["nodes"][0]["id"], detail["nodes"][1]["id"], detail["edges"][0]["id"]
    style2 = {
        "shape": "rounded", "color": "#2563eb", "width": 1.5, "dash": "solid",
        "source_endpoint": "solid-circle", "target_endpoint": "arrow",
    }
    out = _save(db, c["id"], {
        "nodes": [_node(nid, "应用", host_id=8), _node(did, "主机", host_id=7)],
        "edges": [dict(_edge(nid, did, eid=eid), style=style2)],
        "root_node_ids": [nid],
    })
    assert out["edges"][0]["style"] == style2


# ─── 节点尺寸 / 注释组件 ─────────────────────────────────

def test_node_style_roundtrip(db):
    c = _create_chain(db)
    style = {"fill": "#fff7ed", "stroke": "#2563eb"}
    detail = _save(db, c["id"], {
        "nodes": [dict(_node(-1, "应用", host_id=8), style=style)],
        "edges": [], "root_node_ids": [-1],
    })
    assert detail["nodes"][0]["style"] == style
    nid = detail["nodes"][0]["id"]
    out = _save(db, c["id"], {
        "nodes": [_node(nid, "应用", host_id=8)],
        "edges": [], "root_node_ids": [nid],
    })
    assert out["nodes"][0]["style"] is None


def test_node_size_defaults_and_roundtrip(db):
    detail = _two_node_chain(db)
    assert all((n["width"], n["height"]) == (160.0, 64.0) for n in detail["nodes"])
    cid = detail["id"]
    app, dev = detail["nodes"]
    edge = detail["edges"][0]
    out = _save(db, cid, {
        "nodes": [
            _node(app["id"], "支付网关", host_id=8, metrics=[dict(M_SVC)],
                  triggers=[dict(T_SVC)], width=320, height=180),
            _node(dev["id"], "数据库主机", host_id=7, metrics=[dict(M_DISK)],
                  triggers=[dict(T_DISK)], width=80, height=48),
            _node(-3, "缓存主机", host_id=9),
        ],
        "edges": [_edge(app["id"], dev["id"], eid=edge["id"]), _edge(app["id"], -3)],
        "root_node_ids": [app["id"]],
    })
    sizes = {n["name"]: (n["width"], n["height"]) for n in out["nodes"]}
    assert sizes["支付网关"] == (320.0, 180.0)
    assert sizes["数据库主机"] == (80.0, 48.0)
    assert sizes["缓存主机"] == (160.0, 64.0)
    got = _call(biz.get_chain, cid, db=db, user=VIEWER)
    assert {n["name"]: (n["width"], n["height"]) for n in got["nodes"]} == sizes
    assert db.query(BizNode).filter(BizNode.chain_id == cid).count() == 3


def test_node_size_validation_bounds():
    for width, height in [(80, 48), (600, 320)]:
        node = BizChainSave(nodes=[_node(-1, "A", width=width, height=height)],
                            edges=[]).nodes[0]
        assert (node.width, node.height) == (width, height)
    for bad in ({"width": 79}, {"width": 601}, {"height": 47}, {"height": 321}):
        with pytest.raises(ValidationError):
            BizChainSave(nodes=[_node(-1, "A", **bad)], edges=[])


def test_annotations_save_load_and_id_normalization(db):
    c = _create_chain(db)
    anns = [
        {"id": -1, "type": "note", "x": 12, "y": 24, "width": 260, "height": 140,
         "title": "说明", "text": "只展示不参与巡检", "color": "amber",
         "font_size": 16, "align": "center"},
        {"id": 7, "type": "frame", "x": 0, "y": 0, "width": 500, "height": 300,
         "title": "分组", "text": "", "color": "blue", "font_size": 14, "align": "left"},
        {"id": 7, "type": "divider", "x": 40, "y": 360, "width": 220, "height": 16,
         "title": "", "text": "", "color": "gray", "font_size": 14, "align": "left"},
        {"id": 0, "type": "text", "x": 300, "y": 40, "width": 180, "height": 40,
         "title": "", "text": "右侧说明", "color": "green", "font_size": 14, "align": "right"},
    ]
    out = _save(db, c["id"], {"annotations": anns, "nodes": [], "edges": []})
    saved = out["annotations"]
    assert len(saved) == 4
    ids = [a["id"] for a in saved]
    assert all(isinstance(i, int) and i > 0 for i in ids)
    assert len(set(ids)) == 4
    assert saved[1]["id"] == 7
    assert saved[0]["type"] == "note" and saved[0]["title"] == "说明"
    assert saved[0]["text"] == "只展示不参与巡检" and saved[0]["align"] == "center"
    assert saved[1]["type"] == "frame" and saved[2]["type"] == "divider"
    assert saved[3]["type"] == "text" and saved[3]["color"] == "green"

    got = _call(biz.get_chain, c["id"], db=db, user=VIEWER)
    assert got["annotations"] == saved

    # 再次保存保留已有正整数 id；显式空列表清空；不传则保持已有注释
    resaved = _save(db, c["id"], {"annotations": saved, "nodes": [], "edges": []})
    assert resaved["annotations"] == saved
    preserved = _save(db, c["id"], {"nodes": [], "edges": []})
    assert preserved["annotations"] == saved
    cleared = _save(db, c["id"], {"annotations": [], "nodes": [], "edges": []})
    assert cleared["annotations"] == []
    assert db.query(BizChain).filter(BizChain.id == c["id"]).first().annotations == []


def test_annotation_validation_bounds():
    base = {"type": "note", "x": 0, "y": 0, "width": 200, "height": 100}
    for good in ({"width": 20, "height": 12}, {"width": 1200, "height": 800},
                 {"font_size": 10}, {"font_size": 32}):
        annotated = BizChainSave(annotations=[dict(base, **good)], nodes=[], edges=[])
        assert len(annotated.annotations) == 1
    for bad in ({"type": "bad"}, {"color": "pink"}, {"align": "justify"},
                {"width": 19}, {"width": 1201}, {"height": 11}, {"height": 801},
                {"font_size": 9}, {"font_size": 33}):
        with pytest.raises(ValidationError):
            BizChainSave(annotations=[dict(base, **bad)], nodes=[], edges=[])


def test_annotations_do_not_affect_propagation_or_status(db, monkeypatch):
    detail = _two_node_chain(db)
    cid = detail["id"]
    app, dev = detail["nodes"]
    edge = detail["edges"][0]
    _live(monkeypatch, triggers=[
        {"triggerid": "9002", "value": "1", "priority": "4"},
        {"triggerid": "9003", "value": "0", "priority": "4"},
    ], problems=[{"objectid": "9002", "severity": 4}])
    before = _call(biz.get_chain, cid, db=db, user=VIEWER)
    assert before["status"]["status"] == "critical"
    assert before["status"]["blame_path"] == [app["id"], dev["id"]]

    out = _save(db, cid, {
        "nodes": [
            _node(app["id"], app["name"], host_id=app["host_id"],
                  metrics=app["metrics"], triggers=app["triggers"],
                  pos_x=app["pos_x"], pos_y=app["pos_y"],
                  width=app["width"], height=app["height"]),
            _node(dev["id"], dev["name"], host_id=dev["host_id"],
                  metrics=dev["metrics"], triggers=dev["triggers"],
                  pos_x=dev["pos_x"], pos_y=dev["pos_y"],
                  width=dev["width"], height=dev["height"]),
        ],
        "edges": [{"id": edge["id"], "source_id": edge["source_id"],
                   "target_id": edge["target_id"], "strength": edge["strength"]}],
        "root_node_ids": before["root_node_ids"],
        "annotations": [{"type": "frame", "x": -100, "y": -100,
                         "width": 600, "height": 400, "title": "注释框"}],
    })
    assert len(out["annotations"]) == 1
    assert out["status"] == before["status"]
    assert out["blame_node_name"] == before["blame_node_name"]
    assert out["nodes"] == before["nodes"]
    assert out["edges"] == before["edges"]


# ─── host-items / host-triggers 端点 ─────────────────────

def test_host_items_returns_selector_fields(db, monkeypatch):
    from app.zabbix.client import ZabbixAPIError

    class Client(FakeZabbix):
        async def call(self, method, params=None):
            self.calls.append((method, params or {}))
            return [{"itemid": "101", "hostid": "7", "key_": "svc.port",
                     "name": "服务端口", "units": "", "lastvalue": "1",
                     "prevvalue": "0", "value_type": "3"}]

    client = Client()
    _patch_client(monkeypatch, client)
    out = _call(biz.host_items, 7, user=ADMIN, _r=ADMIN)
    assert out == [{"itemid": "101", "key_": "svc.port", "name": "服务端口",
                    "units": "", "lastvalue": "1"}]
    assert client.calls[0][0] == "item.get"
    assert client.calls[0][1]["hostids"] == [7]
    _patch_client(monkeypatch, FakeZabbix(error=ZabbixAPIError(0, "连接超时")))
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


def test_host_triggers_returns_selector_fields(db, monkeypatch):
    client = FakeZabbix(triggers=[{
        "triggerid": "9001", "description": "CPU 过高", "priority": "4",
        "value": "0", "items": [{"itemid": "1001"}, {"itemid": "1002"}],
    }])
    _patch_client(monkeypatch, client)
    out = _call(biz.host_triggers, 7, user=ADMIN, _r=ADMIN)
    assert out == [{"triggerid": "9001", "description": "CPU 过高", "priority": 4,
                    "value": "0", "itemids": ["1001", "1002"],
                    "item_keys": [], "signature": '["CPU 过高",[]]'}]
    assert client.calls[0][0] == "trigger.get"
    assert client.calls[0][1]["hostids"] == [7]
    guard = __import__("inspect").signature(biz.host_triggers).parameters["_r"].default
    with pytest.raises(HTTPException) as ei:
        _call(guard.dependency, user=VIEWER)
    assert ei.value.status_code == 403


def test_save_group_node_converts_trigger_signature(db):
    c = _create_chain(db)
    out = _save(db, c["id"], {
        "nodes": [_node(
            -1, "数据库集群", host_id=7, target_type="host_group",
            host_group_id=3, host_group_name="数据库组", icon="preset:database",
            triggers=[{**T_CPU, "item_keys": [" system.cpu.util ", "system.cpu.util"],
                       "signature": "ignored"}],
        )],
        "edges": [], "root_node_ids": [-1],
    })
    node = out["nodes"][0]
    assert node["target_type"] == "host_group"
    assert node["host_group_id"] == 3 and node["host_group_name"] == "数据库组"
    assert node["icon"] == "preset:database"
    assert node["host_id"] == 7 and node["host_name"] == "host7"
    trigger = node["triggers"][0]
    assert trigger["itemids"] == []
    assert trigger["item_keys"] == ["system.cpu.util"]
    assert trigger["signature"] == trigger_signature_token("CPU 过高", ["system.cpu.util"])

    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "nodes": [_node(-2, "缺群组", target_type="host_group",
                            triggers=[{**T_CPU, "item_keys": ["system.cpu.util"]}])],
            "edges": [],
        })
    assert ei.value.status_code == 400 and "主机群组" in ei.value.detail
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "nodes": [_node(-2, "缺基准主机", host_id=None, target_type="host_group",
                            host_group_id=3,
                            triggers=[{**T_CPU, "item_keys": ["system.cpu.util"]}])],
            "edges": [],
        })
    assert ei.value.status_code == 400 and "基准主机" in ei.value.detail
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "nodes": [_node(-2, "缺签名项", target_type="host_group",
                            host_group_id=3, triggers=[dict(T_CPU)])],
            "edges": [],
        })
    assert ei.value.status_code == 400 and "未关联监控项" in ei.value.detail


def test_biz_icon_upload_list_image_delete_and_reference_guard(db):
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16

    def upload(raw, name="", filename="icon.png", mime="image/png"):
        return biz.upload_biz_icon(
            file=UploadFile(filename=filename, file=BytesIO(raw),
                            headers=Headers({"content-type": mime})),
            name=name, db=db, user=ADMIN, _r=ADMIN,
        )

    with pytest.raises(HTTPException) as ei:
        asyncio.run(upload(b"not-png"))
    assert ei.value.status_code == 400
    with pytest.raises(HTTPException) as ei:
        asyncio.run(upload(png, mime="image/svg+xml"))
    assert ei.value.status_code == 400

    row = asyncio.run(upload(png, name="  数据库图标  "))
    assert row["name"] == "数据库图标" and row["mime"] == "image/png"
    assert row["size"] == len(png) and row["url"] == f"/api/v1/business/icons/{row['id']}/image"
    listed = biz.list_biz_icons(db=db, user=VIEWER)
    assert [x["id"] for x in listed] == [row["id"]]
    assert "data" not in listed[0]

    img = biz.get_biz_icon_image(row["id"], db=db)
    assert img.body == png and img.media_type == "image/png"
    assert img.headers["x-content-type-options"] == "nosniff"
    assert "immutable" in img.headers["cache-control"]

    c = _create_chain(db)
    _save(db, c["id"], {
        "nodes": [_node(-1, "图标节点", icon=f"custom:{row['id']}")],
        "edges": [],
    })
    with pytest.raises(HTTPException) as ei:
        biz.delete_biz_icon(row["id"], db=db, user=ADMIN, _r=ADMIN)
    assert ei.value.status_code == 409

    _save(db, c["id"], {"nodes": [], "edges": []})
    assert biz.delete_biz_icon(row["id"], db=db, user=ADMIN, _r=ADMIN) == {"ok": True}
    with pytest.raises(HTTPException) as ei:
        biz.get_biz_icon_image(row["id"], db=db)
    assert ei.value.status_code == 404
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "nodes": [_node(-1, "坏图标", icon="custom:9999")],
            "edges": [],
        })
    assert ei.value.status_code == 400


# ─── 权限 / 乐观锁 / 重复校验 ─────────────────────────────

def test_viewer_write_rejected(db):
    import inspect
    from app.routers.auth import require_role

    c = _create_chain(db)
    for fn in (biz.create_chain, biz.save_chain, biz.delete_chain):
        guard = inspect.signature(fn).parameters["_r"].default
        assert guard.dependency is not None
        with pytest.raises(HTTPException) as ei:
            _call(guard.dependency, user=VIEWER)
        assert ei.value.status_code == 403
    _call(require_role("operator"), user=ADMIN)
    assert _call(biz.list_chains, db=db, user=VIEWER)
    assert _call(biz.get_chain, c["id"], db=db, user=VIEWER)
    assert _call(biz.get_chain_status, c["id"], db=db, user=VIEWER)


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


def test_save_blank_names_rejected_by_schema():
    with pytest.raises(ValidationError):
        BizChainSave(name="   ", nodes=[], edges=[])
    with pytest.raises(ValidationError):
        BizChainSave(nodes=[_node(-1, "   ")], edges=[])
    assert BizChainSave(nodes=[_node(-1, "  合法名称  ")], edges=[]).nodes[0].name == "合法名称"


def test_save_item_links_reject_foreign_metric_without_internal_id(db):
    c = _create_chain(db)
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "nodes": [
                _node(-1, "应用", host_id=8, metrics=[dict(M_SVC)]),
                _node(-2, "主机", host_id=7, metrics=[dict(M_CPU)]),
            ],
            "edges": [dict(_edge(-1, -2), item_links=[
                {"source_key": "svc.missing", "target_key": "system.cpu.util"}])],
        })
    assert ei.value.status_code == 400 and "源监控项" in ei.value.detail
    assert "2001" not in ei.value.detail and "1001" not in ei.value.detail
    assert db.query(BizNode).count() == 0 and db.query(BizEdge).count() == 0


def test_save_item_links_target_metric_validation(db):
    c = _create_chain(db)
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "nodes": [
                _node(-1, "应用", host_id=8, metrics=[dict(M_SVC)]),
                _node(-2, "主机", host_id=7, metrics=[dict(M_CPU)]),
            ],
            "edges": [dict(_edge(-1, -2), item_links=[
                {"source_key": "svc.port", "target_key": "vfs.fs.size"}])],
        })
    assert ei.value.status_code == 400 and "目标监控项" in ei.value.detail

    out = _save(db, c["id"], {
        "nodes": [
            _node(-1, "应用", host_id=8, metrics=[dict(M_SVC)]),
            _node(-2, "主机", host_id=7, metrics=[dict(M_CPU)]),
        ],
        "edges": [dict(_edge(-1, -2), item_links=[
            {"source_key": "svc.port", "target_key": "system.cpu.util"}])],
    })
    assert out["edges"][0]["item_links"] == [
        {"source_key": "svc.port", "target_key": "system.cpu.util"}]


def test_save_item_links_blank_or_duplicate_rejected(db):
    c = _create_chain(db)
    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "nodes": [_node(-1, "A"), _node(-2, "B")],
            "edges": [dict(_edge(-1, -2), item_links=[
                {"source_key": "system.cpu.util", "target_key": ""}])],
        })
    assert ei.value.status_code == 400 and "未选择完整监控项" in ei.value.detail

    with pytest.raises(HTTPException) as ei:
        _save(db, c["id"], {
            "nodes": [_node(-1, "A"), _node(-2, "B")],
            "edges": [dict(_edge(-1, -2), item_links=[
                {"source_key": "system.cpu.util", "target_key": "system.cpu.util"},
                {"source_key": "system.cpu.util", "target_key": "system.cpu.util"}])],
        })
    assert ei.value.status_code == 400 and "监控项级关联重复" in ei.value.detail
    assert db.query(BizNode).count() == 0 and db.query(BizEdge).count() == 0
