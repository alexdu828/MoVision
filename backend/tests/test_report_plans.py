"""汇总分析计划 P1 单元测试：迁移结构、schema 校验、CRUD 路由行为。

用内存 SQLite（ATTACH 出 public 库以匹配模型 schema="public"）直调路由函数，
不依赖 FastAPI 应用/真实 PG，与仓库现有"纯单元/桩"风格一致。
"""

import asyncio
import re

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.models import ReportPlan, InspectionTemplate, DigestReport, BizChain, ScheduleJob
from app.routers import report_plans as rp
from app.schemas.report_plans import ReportPlanCreate, ReportPlanUpdate


# ─── 测试库 ─────────────────────────────────────────────

@pytest.fixture()
def db():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine, tables=[
        InspectionTemplate.__table__, ReportPlan.__table__,
        DigestReport.__table__, BizChain.__table__, ScheduleJob.__table__,
    ])
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


ADMIN = type("TP", (), {"sub": "admin", "role": "admin", "pv": 0})()


@pytest.fixture(autouse=True)
def _isolate_scheduler(monkeypatch):
    """P1 CRUD 测试不碰调度器/执行任务表（联动逻辑由 P2 测试覆盖）。"""
    from app.services import plan_service

    async def _noop(*a, **k):
        return None

    monkeypatch.setattr(plan_service, "reschedule_plan", _noop)
    monkeypatch.setattr(plan_service, "unregister_plan_jobs", _noop)
    monkeypatch.setattr(plan_service, "register_plan_send_job", lambda p: 1)
    monkeypatch.setattr(plan_service, "unregister_plan_send_job", lambda i: None)


def _call(fn, *a, **kw):
    """路由函数是 async：统一用 asyncio.run 调用。"""
    return asyncio.run(fn(*a, **kw))


def _mk_tpl(db, tid=1, name="交易巡检", enabled=True):
    t = InspectionTemplate(id=tid, name=name, host_group_ids=[1], checks=[],
                           enabled=enabled)
    db.add(t)
    db.commit()
    return t


def _create(name="核心日报", tids=(1,), period="daily", send="18:30",
            method="email", target="a@b.com", days=None):
    return ReportPlanCreate(name=name, template_ids=list(tids),
                            periods=[{"type": period, "send_time": send,
                                      "days": days or []}],
                            notify_method=method, notify_target=target)


# ─── schema 校验 ────────────────────────────────────────

def test_schema_validates_fields():
    with pytest.raises(ValidationError, match="HH:MM"):
        _create(send="18点30")
    with pytest.raises(ValidationError, match="周期类型"):
        _create(period="hourly")
    with pytest.raises(ValidationError, match="通知渠道"):
        _create(method="email,ftp")
    with pytest.raises(ValidationError, match="模板ID"):
        _create(tids=(0,))
    with pytest.raises(ValidationError):
        _create(tids=())


def test_schema_dedups_and_sorts_template_ids():
    p = _create(tids=(3, 1, 3, 2))
    assert p.template_ids == [1, 2, 3]


def test_schema_periods_strict():
    """v1.11.0 periods 多选：标量 days 兼容、去重排序；强约束（非空/范围/类型去重）创建即校验。"""
    mk = lambda **kw: ReportPlanCreate(
        name="x", template_ids=[1], periods=[{"type": "weekly", **kw}])
    assert mk(days=3).periods[0].days == [3]              # 旧标量入参兼容
    assert mk(days=[4, 2, 4]).periods[0].days == [2, 4]  # 去重 + 排序
    # weekly 未选发送日 → 拒绝（v1.6.0 的隐式默认 [0] 改为显式必选）
    with pytest.raises(ValidationError, match="发送日"):
        ReportPlanCreate(name="x", template_ids=[1], periods=[{"type": "weekly"}])
    with pytest.raises(ValidationError, match="发送日"):
        ReportPlanCreate(name="x", template_ids=[1],
                         periods=[{"type": "monthly", "days": []}])
    with pytest.raises(ValidationError):
        mk(days=7)
    with pytest.raises(ValidationError, match="至少选择"):
        ReportPlanCreate(name="x", template_ids=[1], periods=[])
    with pytest.raises(ValidationError, match="重复"):
        ReportPlanCreate(name="x", template_ids=[1],
                         periods=[{"type": "daily"}, {"type": "daily"}])


# ─── CRUD 行为 ──────────────────────────────────────────

def test_create_and_get(db):
    _mk_tpl(db, 1)
    out = _call(rp.create_plan, _create(), db=db, user=ADMIN, _r=ADMIN)
    assert out["id"] > 0 and out["template_names"] == ["交易巡检"]
    got = _call(rp.get_plan, out["id"], db=db, user=ADMIN)
    assert got["name"] == "核心日报" and got["periods"][0]["send_time"] == "18:30"


def test_create_rejects_bad_input(db):
    # 模板不存在
    with pytest.raises(HTTPException, match="模板不存在"):
        _call(rp.create_plan, _create(tids=(99,)), db=db, user=ADMIN, _r=ADMIN)
    # 有渠道无收件人
    _mk_tpl(db, 1)
    with pytest.raises(HTTPException, match="收件人"):
        _call(rp.create_plan, _create(target=""), db=db, user=ADMIN, _r=ADMIN)
    # 重名
    _call(rp.create_plan, _create(), db=db, user=ADMIN, _r=ADMIN)
    with pytest.raises(HTTPException, match="名称已存在"):
        _call(rp.create_plan, _create(), db=db, user=ADMIN, _r=ADMIN)


def test_attach_detail_excel_default_and_update(db):
    _mk_tpl(db, 1)
    out = _call(rp.create_plan, _create(), db=db, user=ADMIN, _r=ADMIN)
    assert out["attach_detail_excel"] is True
    upd = _call(rp.update_plan, out["id"],
                ReportPlanUpdate(attach_detail_excel=False),
                db=db, user=ADMIN, _r=ADMIN)
    assert upd["attach_detail_excel"] is False
    assert db.query(ReportPlan).filter(ReportPlan.id == out["id"]).one().attach_detail_excel is False
    # 未传该字段时不会被其它更新重置
    upd2 = _call(rp.update_plan, out["id"],
                 ReportPlanUpdate(description="仅改描述"),
                 db=db, user=ADMIN, _r=ADMIN)
    assert upd2["attach_detail_excel"] is False
    assert _create().attach_detail_excel is True


def test_update_partial_fields(db):
    _mk_tpl(db, 1)
    _mk_tpl(db, 2, name="DB巡检")
    out = _call(rp.create_plan, _create(), db=db, user=ADMIN, _r=ADMIN)
    upd = _call(rp.update_plan, out["id"],
                ReportPlanUpdate(template_ids=[1, 2],
                                 periods=[{"type": "daily", "send_time": "09:00", "days": []}]),
                db=db, user=ADMIN, _r=ADMIN)
    assert upd["template_ids"] == [1, 2] and upd["periods"][0]["send_time"] == "09:00"
    assert upd["name"] == "核心日报"          # 未传字段保持不变
    assert upd["periods"][0]["type"] == "daily"
    with pytest.raises(ValidationError):     # 非法时间在建 schema 时即拦截（422 级）
        ReportPlanUpdate(periods=[{"type": "daily", "send_time": "25:00", "days": []}])


def test_shared_templates_hint(db):
    _mk_tpl(db, 1)
    _mk_tpl(db, 2, name="DB巡检")
    a = _call(rp.create_plan, _create(name="计划A", tids=(1, 2)),
              db=db, user=ADMIN, _r=ADMIN)
    b = _call(rp.create_plan, _create(name="计划B", tids=(2,)),
              db=db, user=ADMIN, _r=ADMIN)
    assert b["shared_templates"] == [
        {"template_id": 2, "template_name": "DB巡检", "other_plans": ["计划A"]}]
    # 不互斥：创建成功即提醒；反向提示在事后查询中可见
    a_after = _call(rp.get_plan, a["id"], db=db, user=ADMIN)
    assert a_after["shared_templates"][0]["other_plans"] == ["计划B"]


def test_list_and_delete(db):
    _mk_tpl(db, 1)
    out = _call(rp.create_plan, _create(), db=db, user=ADMIN, _r=ADMIN)
    assert [p["id"] for p in _call(rp.list_plans, db=db, user=ADMIN)] == [out["id"]]
    _call(rp.delete_plan, out["id"], db=db, user=ADMIN, _r=ADMIN)
    assert _call(rp.list_plans, db=db, user=ADMIN) == []
    with pytest.raises(HTTPException, match="任务不存在"):
        _call(rp.delete_plan, out["id"], db=db, user=ADMIN, _r=ADMIN)


# ─── 迁移链完整性（0001..0035 线性、可 import）──────────
# 链头哨兵：新增迁移文件后，必须同步把 head 断言推进到新的最大 revision
# （另见 test_migration_smoke.py::test_chain_linear_head_0035 与 docs/生产部署手册.md §6）

def test_migration_chain_head_0035():
    import importlib.util
    from pathlib import Path
    vs = sorted(Path(__file__).resolve().parents[1].joinpath("migrations/versions").glob("0*.py"))
    chain, prev = {}, None
    for f in vs:
        spec = importlib.util.spec_from_file_location(f.stem, f)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        chain[mod.revision] = mod.down_revision
        assert mod.down_revision == prev, f"{f.name} 链断裂"
        prev = mod.revision
    assert prev == "0046" and chain["0046"] == "0045" and chain["0045"] == "0044" and chain["0041"] == "0040" and chain["0042"] == "0041" and chain["0043"] == "0042" and chain["0044"] == "0043" and chain["0040"] == "0039" and chain["0031"] == "0029" and chain["0032"] == "0031" and chain["0033"] == "0032" and chain["0034"] == "0033" and chain["0035"] == "0034" and chain["0036"] == "0035" and chain["0037"] == "0036" and chain["0038"] == "0037" and chain["0039"] == "0038", "迁移链头已变化：新增迁移后请同步更新本哨兵（含 test_migration_smoke.py 同名哨兵）"


# ─── 模型默认值（双轨哨兵 plan_id=0）────────────────────

def test_digest_plan_id_defaults_to_global(db):
    from app.models.models import DigestReport
    from datetime import datetime
    d = DigestReport(period_type="daily", date_start=datetime(2026, 9, 8),
                     date_end=datetime(2026, 9, 8, 23, 55), biz_date=datetime(2026, 9, 8).date())
    db.add(d)
    db.commit()
    assert d.plan_id == 0                      # 全局综合报告哨兵
    uq = [c for c in ReportPlan.__table__.constraints if c.name]  # 冒烟：计划表无多余约束
    assert not uq
    from sqlalchemy.schema import UniqueConstraint
    dig_uqs = [c for c in DigestReport.__table__.constraints
               if isinstance(c, UniqueConstraint)]
    assert any(c.name == "uq_patrol_digest_reports_period_biz_plan" and
               [col.name for col in c.columns] == ["period_type", "biz_date", "plan_id"]
               for c in dig_uqs)


# ─── P2 业务链计划（target_type=chain）──────────────────

def _mk_chain(db, name="支付服务"):
    c = BizChain(name=name, root_node_ids=[])
    db.add(c)
    db.commit()
    return c


def _chain_create(name="支付链日报", chain_id=1, method="email", target="a@b.com"):
    return ReportPlanCreate(name=name, target_type="chain", chain_id=chain_id,
                            periods=[{"type": "daily", "send_time": "18:30", "days": []}],
                            notify_method=method, notify_target=target)


def test_schema_chain_requires_chain_id():
    with pytest.raises(ValidationError, match="chain_id"):
        ReportPlanCreate(name="x", target_type="chain")
    # chain 计划允许 template_ids 为空
    p = _chain_create(chain_id=3)
    assert p.template_ids == [] and p.chain_id == 3


def test_create_chain_plan_and_out(db):
    c = _mk_chain(db)
    out = _call(rp.create_plan, _chain_create(chain_id=c.id), db=db, user=ADMIN, _r=ADMIN)
    assert out["target_type"] == "chain" and out["chain_id"] == c.id
    assert out["chain_name"] == "支付服务"
    assert out["template_ids"] == [] and out["template_names"] == []
    assert out["shared_templates"] == []
    got = _call(rp.get_plan, out["id"], db=db, user=ADMIN)
    assert got["chain_name"] == "支付服务"


def test_create_chain_plan_missing_chain_400(db):
    with pytest.raises(HTTPException, match="业务链不存在"):
        _call(rp.create_plan, _chain_create(chain_id=99), db=db, user=ADMIN, _r=ADMIN)


def test_update_switch_target_type(db):
    _mk_tpl(db, 1)
    c = _mk_chain(db)
    out = _call(rp.create_plan, _create(), db=db, user=ADMIN, _r=ADMIN)
    # templates → chain：校验链存在，模板列表清空
    upd = _call(rp.update_plan, out["id"],
                ReportPlanUpdate(target_type="chain", chain_id=c.id),
                db=db, user=ADMIN, _r=ADMIN)
    assert upd["target_type"] == "chain" and upd["chain_name"] == "支付服务"
    assert upd["template_ids"] == []
    # chain → 不存在的链 400
    with pytest.raises(HTTPException, match="业务链不存在"):
        _call(rp.update_plan, out["id"], ReportPlanUpdate(chain_id=99),
              db=db, user=ADMIN, _r=ADMIN)
    # chain → templates：chain_id 置空，需模板
    with pytest.raises(HTTPException, match="template_ids"):
        _call(rp.update_plan, out["id"], ReportPlanUpdate(target_type="templates"),
              db=db, user=ADMIN, _r=ADMIN)
    back = _call(rp.update_plan, out["id"],
                 ReportPlanUpdate(target_type="templates", template_ids=[1]),
                 db=db, user=ADMIN, _r=ADMIN)
    assert back["target_type"] == "templates" and back["chain_id"] is None
    assert back["template_ids"] == [1] and back["chain_name"] == ""


def test_update_chain_plan_partial_keeps_chain(db):
    c = _mk_chain(db)
    out = _call(rp.create_plan, _chain_create(chain_id=c.id), db=db, user=ADMIN, _r=ADMIN)
    upd = _call(rp.update_plan, out["id"],
                ReportPlanUpdate(periods=[{"type": "daily", "send_time": "09:00", "days": []}]),
                db=db, user=ADMIN, _r=ADMIN)
    assert upd["periods"][0]["send_time"] == "09:00" and upd["target_type"] == "chain"
    assert upd["chain_id"] == c.id and upd["chain_name"] == "支付服务"


def test_create_all_plan_dynamic_templates(db):
    """target_type=all：不绑定固定模板，不要求 template_ids。"""
    p = ReportPlanCreate(name="全站日报", target_type="all", template_ids=[],
                         periods=[{"type": "daily", "send_time": "08:00", "days": []}],
                         notify_method="email", notify_target="a@b.com")
    out = _call(rp.create_plan, p, db=db, user=ADMIN, _r=ADMIN)
    assert out["target_type"] == "all" and out["template_ids"] == []
    assert out["template_names"] == []


def test_align_defaults_only_legacy_1830(db):
    """旧默认 18:30 对齐为 08:00；自定义时间保留。"""
    _mk_tpl(db, 1)
    out = _call(rp.create_plan, _create(send="18:30"), db=db, user=ADMIN, _r=ADMIN)
    _call(rp.update_plan, out["id"],
          ReportPlanUpdate(periods=[
              {"type": "daily", "send_time": "18:30", "days": []},
              {"type": "weekly", "send_time": "09:00", "days": [0]},
          ]), db=db, user=ADMIN, _r=ADMIN)
    res = _call(rp.align_plan_defaults, out["id"], db=db, user=ADMIN, _r=ADMIN)
    assert res["changed"] == 1
    times = {p["type"]: p["send_time"] for p in res["periods"]}
    assert times == {"daily": "08:00", "weekly": "09:00"}


def test_collect_plan_all_and_templates(db, monkeypatch):
    """立即采集：all 动态采集全部启用模板；templates 仅采计划模板；chain 拒绝。"""
    from app.services import scheduler_service as ss
    captured = []

    async def fake_collect(_db, tids, **kw):
        captured.append((tids, kw))
        return [11, 12]

    monkeypatch.setattr(ss, "collect_templates", fake_collect)
    _mk_tpl(db, 1)
    c = _mk_chain(db)
    all_plan = _call(rp.create_plan, ReportPlanCreate(
        name="全站日报", target_type="all", template_ids=[],
        periods=[{"type": "daily", "send_time": "08:00", "days": []}],
        notify_method="email", notify_target="a@b.com"), db=db, user=ADMIN, _r=ADMIN)
    res = _call(rp.collect_plan_now, all_plan["id"], db=db, user=ADMIN, _r=ADMIN)
    assert res["task_ids"] == [11, 12] and captured[-1][0] is None
    assert captured[-1][1] == {"mode": "incremental", "trigger_type": "manual"}

    tpl_plan = _call(rp.create_plan, _create(), db=db, user=ADMIN, _r=ADMIN)
    _call(rp.collect_plan_now, tpl_plan["id"], db=db, user=ADMIN, _r=ADMIN)
    assert captured[-1][0] == [1]

    chain_plan = _call(rp.create_plan, _chain_create(chain_id=c.id), db=db, user=ADMIN, _r=ADMIN)
    with pytest.raises(HTTPException, match="业务链"):
        _call(rp.collect_plan_now, chain_plan["id"], db=db, user=ADMIN, _r=ADMIN)


def test_ensure_plan_jobs_stale_retires_after_one_cycle(db):
    """移除模板后旧执行任务保留双跑一个周期（retire_pending），不立即停用。"""
    from app.services import plan_service
    _mk_tpl(db, 1)
    _mk_tpl(db, 2, name="数据库巡检")
    plan = ReportPlan(name="日报", target_type="templates", template_ids=[1],
                      periods=[{"type": "daily", "send_time": "08:00", "days": []}],
                      enabled=True)
    db.add(plan)
    db.commit()
    first = plan_service.ensure_plan_jobs(db, plan)
    old_job = first[0]
    plan.template_ids = [2]
    db.commit()
    new_jobs = plan_service.ensure_plan_jobs(db, plan)
    db.refresh(old_job)
    assert old_job.enabled is True and old_job.retire_pending is True
    assert any(j.template_id == 2 and j.enabled and not j.retire_pending for j in new_jobs)


def test_templates_plan_unaffected_by_chain_fields(db):
    """存量 templates 计划行为不变：新字段默认值输出。"""
    _mk_tpl(db, 1)
    out = _call(rp.create_plan, _create(), db=db, user=ADMIN, _r=ADMIN)
    assert out["target_type"] == "templates" and out["chain_id"] is None
    assert out["chain_name"] == "" and out["template_names"] == ["交易巡检"]
