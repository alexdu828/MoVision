"""任务分组单元测试（v1.11.0）：分组 CRUD、任务数统计、删除守卫（409）、任务侧分组引用校验。

与 test_report_plans.py 同风格：内存 SQLite（ATTACH 出 public 库）直调路由函数，
不依赖 FastAPI 应用/真实 PG。
"""

import asyncio

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.models import InspectionTemplate, PlanGroup, ReportPlan
from app.routers import plan_groups as pg
from app.routers import report_plans as rp
from app.schemas.report_plans import (PlanGroupCreate, PlanGroupUpdate, ReportPlanCreate,
                                      ReportPlanUpdate)


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine, tables=[
        InspectionTemplate.__table__, ReportPlan.__table__, PlanGroup.__table__,
    ])
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


ADMIN = type("TP", (), {"sub": "admin", "role": "admin", "pv": 0})()


@pytest.fixture(autouse=True)
def _isolate_scheduler(monkeypatch):
    """分组/任务引用测试不碰调度器（联动逻辑由 test_plan_report.py 覆盖）。"""
    from app.services import plan_service

    async def _noop(*a, **k):
        return None

    monkeypatch.setattr(plan_service, "reschedule_plan", _noop)
    monkeypatch.setattr(plan_service, "unregister_plan_jobs", _noop)
    monkeypatch.setattr(plan_service, "register_plan_send_job", lambda p: 0)
    monkeypatch.setattr(plan_service, "unregister_plan_send_job", lambda i: None)


def _call(fn, *a, **kw):
    """路由函数是 async：统一用 asyncio.run 调用。"""
    return asyncio.run(fn(*a, **kw))


def _mk_tpl(db, tid=1):
    t = InspectionTemplate(id=tid, name=f"模板{tid}", host_group_ids=[1], checks=[])
    db.add(t)
    db.commit()
    return t


def _mk_group(db, name="核心系统", description=""):
    g = PlanGroup(name=name, description=description)
    db.add(g)
    db.commit()
    return g


def _mk_plan(db, tid=1, gid=None, name="核心日报"):
    p = ReportPlan(name=name, template_ids=[tid], group_id=gid,
                   periods=[{"type": "daily", "send_time": "18:30", "days": []}],
                   enabled=True)
    db.add(p)
    db.commit()
    return p


# ─── 分组 CRUD ──────────────────────────────────────────

def test_create_and_list_groups(db):
    g = _call(pg.create_group, PlanGroupCreate(name="核心系统", description="重点监控"),
              db=db, user=ADMIN, _r=ADMIN)
    assert g["id"] > 0 and g["name"] == "核心系统" and g["task_count"] == 0
    rows = _call(pg.list_groups, db=db, user=ADMIN)
    assert [r["id"] for r in rows] == [g["id"]]
    # 重名拒绝
    with pytest.raises(HTTPException, match="已存在"):
        _call(pg.create_group, PlanGroupCreate(name="核心系统"), db=db, user=ADMIN, _r=ADMIN)
    # 空白名拒绝
    with pytest.raises(HTTPException, match="不能为空"):
        _call(pg.create_group, PlanGroupCreate(name="   "), db=db, user=ADMIN, _r=ADMIN)


def test_update_group_and_rename_conflict(db):
    a = _mk_group(db, "A组")
    _mk_group(db, "B组")
    upd = _call(pg.update_group, a.id, PlanGroupUpdate(name="A组改", description="说明"),
                db=db, user=ADMIN, _r=ADMIN)
    assert upd["name"] == "A组改" and upd["description"] == "说明"
    with pytest.raises(HTTPException, match="已存在"):
        _call(pg.update_group, a.id, PlanGroupUpdate(name="B组"), db=db, user=ADMIN, _r=ADMIN)
    # 改成自身名允许（唯一性排除自身）
    assert _call(pg.update_group, a.id, PlanGroupUpdate(name="A组改"),
                 db=db, user=ADMIN, _r=ADMIN)["name"] == "A组改"
    with pytest.raises(HTTPException, match="不存在"):
        _call(pg.update_group, 999, PlanGroupUpdate(name="x"), db=db, user=ADMIN, _r=ADMIN)


def test_delete_group_guarded_by_task_count(db):
    g = _mk_group(db)
    p = _mk_plan(db, gid=g.id)
    # 组下有任务 → task_count 实时反映、删除 409
    assert _call(pg.list_groups, db=db, user=ADMIN)[0]["task_count"] == 1
    with pytest.raises(HTTPException) as ei:
        _call(pg.delete_group, g.id, db=db, user=ADMIN, _r=ADMIN)
    assert ei.value.status_code == 409 and "1 个任务" in ei.value.detail
    # 移出分组（group_id 显式 null）→ 计数归零、删除成功
    _call(rp.update_plan, p.id, ReportPlanUpdate(group_id=None), db=db, user=ADMIN, _r=ADMIN)
    assert _call(pg.list_groups, db=db, user=ADMIN)[0]["task_count"] == 0
    assert _call(pg.delete_group, g.id, db=db, user=ADMIN, _r=ADMIN) == {"message": "已删除"}
    with pytest.raises(HTTPException, match="不存在"):
        _call(pg.delete_group, g.id, db=db, user=ADMIN, _r=ADMIN)


# ─── 任务侧分组引用 ──────────────────────────────────────

def test_plan_group_roundtrip(db):
    _mk_tpl(db, 1)
    g = _mk_group(db, "网络组")
    out = _call(rp.create_plan, ReportPlanCreate(
        name="核心日报", template_ids=[1], group_id=g.id,
        periods=[{"type": "daily", "send_time": "18:30", "days": []}]),
        db=db, user=ADMIN, _r=ADMIN)
    assert out["group_id"] == g.id and out["group_name"] == "网络组"
    # 组侧任务数实时反映
    assert _call(pg.list_groups, db=db, user=ADMIN)[0]["task_count"] == 1


def test_plan_with_bad_group_400(db):
    _mk_tpl(db, 1)
    # 创建：分组不存在 → 400
    with pytest.raises(HTTPException, match="分组不存在"):
        _call(rp.create_plan, ReportPlanCreate(
            name="核心日报", template_ids=[1], group_id=999,
            periods=[{"type": "daily", "send_time": "18:30", "days": []}]),
            db=db, user=ADMIN, _r=ADMIN)
    # 更新到不存在的分组 → 400
    out = _call(rp.create_plan, ReportPlanCreate(
        name="核心日报", template_ids=[1],
        periods=[{"type": "daily", "send_time": "18:30", "days": []}]),
        db=db, user=ADMIN, _r=ADMIN)
    with pytest.raises(HTTPException, match="分组不存在"):
        _call(rp.update_plan, out["id"], ReportPlanUpdate(group_id=999),
              db=db, user=ADMIN, _r=ADMIN)


def test_plan_out_group_name_tolerant_when_group_missing(db):
    """组行被外部直删（绕过 409 守卫/PG FK SET NULL 之外的路径）时，任务输出 group_name 回落 None，不 500。"""
    _mk_tpl(db, 1)
    g = _mk_group(db)
    p = _mk_plan(db, gid=g.id)
    gid, pid = g.id, p.id
    db.delete(g)
    db.commit()
    got = _call(rp.get_plan, pid, db=db, user=ADMIN)
    assert got["group_id"] == gid and got["group_name"] is None
