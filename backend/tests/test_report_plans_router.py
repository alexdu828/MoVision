"""计划路由测试（2026-12-16 生产故障回归）：删除业务链后 FK ON DELETE SET NULL
留下 target_type='chain' 且 chain_id=NULL 的孤儿计划——列表/详情出参必须容忍
存量脏行（跨字段校验只属于入参 ReportPlanCreate），且创建入参校验语义不回归。

走真实 TestClient + serialize_response（500 发生在 FastAPI 响应序列化层，
直接调用路由函数覆盖不到），DB 为内存 sqlite（ATTACH public，与既有测试同法）。
"""

import time

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models.models import BizChain, InspectionTemplate, ReportPlan
from app.routers.auth import get_current_user
from app.schemas.report_plans import ReportPlanCreate
from app.schemas.auth import TokenPayload


@pytest.fixture()
def db():
    # TestClient 在 worker 线程跑应用：内存 sqlite 必须 StaticPool 共享同一连接
    # 且关 check_same_thread，否则跨线程使用直接 ProgrammingError。
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(
        engine,
        tables=[ReportPlan.__table__, InspectionTemplate.__table__, BizChain.__table__])
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture()
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: TokenPayload(
        sub="tester", exp=int(time.time()) + 3600, role="admin")
    yield TestClient(app)
    app.dependency_overrides.clear()


def _seed_plan(db, name, target_type, chain_id=None, template_ids=None):
    plan = ReportPlan(name=name, target_type=target_type, chain_id=chain_id,
                      template_ids=template_ids or [],
                      periods=[{"type": "daily", "send_time": "18:30", "days": []}],
                      exec_lead_minutes=60,
                      notify_method="", notify_target="", enabled=True)
    db.add(plan)
    db.commit()
    return plan


def test_orphan_chain_plan_list_and_detail_ok(client, db):
    """孤儿链计划（chain_id=NULL）：列表/详情 200，chain_name 明示已删除。"""
    orphan = _seed_plan(db, name="核心 ERP", target_type="chain", chain_id=None)
    resp = client.get("/api/v1/report-plans")
    assert resp.status_code == 200
    rows = resp.json()
    assert [r["id"] for r in rows] == [orphan.id]
    assert rows[0]["chain_name"] == "业务链已删除"
    assert client.get(f"/api/v1/report-plans/{orphan.id}").status_code == 200


def test_live_chain_plan_shows_chain_name(client, db):
    chain = BizChain(name="整体网络和业务", description="")
    db.add(chain)
    db.commit()
    _seed_plan(db, name="整体巡检", target_type="chain", chain_id=chain.id)
    resp = client.get("/api/v1/report-plans")
    assert resp.status_code == 200
    assert resp.json()[0]["chain_name"] == "整体网络和业务"


def test_templates_plan_shows_template_names(client, db):
    tpl = InspectionTemplate(name="主机模板", host_group_ids=[], checks=[])
    db.add(tpl)
    db.commit()
    _seed_plan(db, name="zabbix 日常巡检", target_type="templates",
               template_ids=[tpl.id])
    resp = client.get("/api/v1/report-plans")
    assert resp.status_code == 200
    row = resp.json()[0]
    assert row["template_names"] == ["主机模板"]
    assert row["chain_name"] == ""


def test_create_schema_rejects_inconsistent_targets():
    """跨字段校验下移 Create 后语义不变：chain 缺 chain_id / templates 缺模板均拒绝。"""
    _p = [{"type": "daily", "send_time": "18:30", "days": []}]
    with pytest.raises(ValidationError):
        ReportPlanCreate(name="x", target_type="chain", template_ids=[], periods=_p)
    with pytest.raises(ValidationError):
        ReportPlanCreate(name="x", target_type="templates", template_ids=[], periods=_p)
    # 合法组合照常通过
    ReportPlanCreate(name="x", target_type="chain", chain_id=1, template_ids=[], periods=_p)
    ReportPlanCreate(name="x", target_type="templates", template_ids=[2, 1], periods=_p)


def test_create_endpoint_422_for_chain_without_chain_id(client):
    """HTTP 层：创建 chain 计划缺 chain_id → 422（请求体校验先于处理器）。"""
    resp = client.post("/api/v1/report-plans",
                       json={"name": "x", "target_type": "chain", "template_ids": []})
    assert resp.status_code == 422