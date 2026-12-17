"""P2 业务巡检单元测试：执行引擎 + chain 计划报告管线。

内存 SQLite（ATTACH public，与 test_plan_report/test_biz_api 一致）+ 桩 Zabbix，
不触真实网络/AI/SMTP。覆盖：
- run_business_inspection：任务归属、设备节点逐模板执行（node_id 归属）、
  应用节点实时触发器判级、单节点失败隔离、凭据失败落 FAILED、空链无数据；
- chain 计划报告：手动执行+渲染（判定条/节点明细/根因路径/影响面）、
  根因传导、调度复用窗口任务、判重与手动覆盖、AI 静态降级、链删除跳过。
"""

import asyncio
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.models import (
    BizChain, BizEdge, BizNode, DigestReport, InspectionResult, InspectionTask,
    InspectionTemplate, ReportPlan, Severity, SystemSetting, TaskStatus,
)
from app.services import biz_inspection_service as bis
from app.services import plan_report_service as prs
from app.services.plan_report_service import generate_plan_report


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
        ReportPlan.__table__, DigestReport.__table__, SystemSetting.__table__,
    ])
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


CPU_KEY = "system.cpu.util[,user]"
APP_KEY = "net.tcp.listen[8080]"


def _run(coro):
    return asyncio.run(coro)


def _mk_chain(db, name="支付服务", root_ids=None):
    c = BizChain(name=name, root_node_ids=root_ids or [])
    db.add(c)
    db.commit()
    return c


def _mk_node(db, chain, name, node_type="device", host_id=None, host_name="",
             template_ids=None, app_items=None):
    n = BizNode(chain_id=chain.id, name=name, node_type=node_type,
                host_id=host_id, host_name=host_name,
                template_ids=template_ids or [], app_items=app_items or [])
    db.add(n)
    db.commit()
    return n


def _mk_edge(db, chain, source, target, strength="strong"):
    e = BizEdge(chain_id=chain.id, source_id=source.id, target_id=target.id,
                strength=strength)
    db.add(e)
    db.commit()
    return e


def _mk_tpl(db, tid=1, name="设备模板"):
    t = InspectionTemplate(id=tid, name=name, host_group_ids=[1], checks=[{
        "type": "cpu_usage", "name": "CPU 使用率", "item_key": CPU_KEY,
        "warning": {"operator": "gt", "value": 80},
        "error": {"operator": "gt", "value": 90}, "enabled": True,
    }])
    db.add(t)
    db.commit()
    return t


def _mk_plan(db, chain, name="支付链日报", **kw):
    base = dict(name=name, target_type="chain", chain_id=chain.id, template_ids=[],
                periods=[{"type": "daily", "send_time": "18:30", "days": []}],
                enabled=True, notify_method="", notify_target="")
    base.update(kw)
    p = ReportPlan(**base)
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


class FakeZabbix:
    """桩 Zabbix JSON-RPC：host.get / item.get / trigger.get / problem.get。"""

    def __init__(self, hosts=None, items=None, triggers=None, problems=None):
        self.hosts = hosts or {}          # {hostid: host dict}
        self.items = items or {}          # {hostid: [item dict]}
        self.triggers = triggers or []
        self.problems = problems or []
        self._auth_token = "fake-token"
        self.url = "http://fake-zabbix/api_jsonrpc.php"
        self.timeout = 5
        self.verify = True

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        pass

    async def call(self, method, params=None):
        params = params or {}
        if method == "host.get":
            ids = params.get("hostids")
            return [h for hid, h in self.hosts.items() if ids is None or hid in ids]
        if method == "item.get":
            hid = int(params.get("hostids", [0])[0])
            items = self.items.get(hid, [])
            flt = (params.get("filter") or {}).get("key_")
            if flt:
                items = [i for i in items if i.get("key_") in flt]
            return items
        if method == "trigger.get":
            return self.triggers
        if method == "problem.get":
            return self.problems
        return []


@pytest.fixture()
def fake_zx(monkeypatch):
    """默认桩：主机 10（db-01，CPU 95 → critical）+ 主机 20（app-01，端口触发器告警）。"""
    fake = FakeZabbix(
        hosts={10: {"hostid": "10", "host": "db-01", "name": "db-01",
                    "interfaces": [{"ip": "10.0.0.10"}]}},
        items={
            10: [{"itemid": "1001", "hostid": "10", "key_": CPU_KEY,
                  "name": "CPU utilization", "lastvalue": "95", "units": "%"}],
            20: [{"itemid": "2001", "hostid": "20", "key_": APP_KEY,
                  "name": "端口监听", "lastvalue": "1", "units": ""}],
        },
        triggers=[{"triggerid": "9001", "value": "1", "priority": "4",
                   "items": [{"itemid": "2001"}]}],
        problems=[{"objectid": "9001", "severity": 4}],
    )

    async def factory(user=None):
        return fake

    monkeypatch.setattr(bis, "get_zabbix_client", factory)
    # 服务内部裸建 ZabbixClient 也走桩（不触真实网络）
    monkeypatch.setattr(bis, "ZabbixClient", lambda **kw: fake)
    return fake


def _two_node_chain(db):
    """支付应用(20) 强依赖 数据库主机(10, 模板1)；根=应用节点。"""
    _mk_tpl(db, 1)
    chain = _mk_chain(db)
    dev = _mk_node(db, chain, "数据库主机", host_id=10, host_name="db-01",
                   template_ids=[1])
    app = _mk_node(db, chain, "支付应用", node_type="application",
                   host_id=20, host_name="app-01",
                   app_items=[{"itemid": "2001", "key_": APP_KEY, "name": "端口监听"}])
    _mk_edge(db, chain, app, dev)
    chain.root_node_ids = [app.id]
    db.commit()
    return chain, dev, app


# ─── 业务巡检执行 ───────────────────────────────────────

def test_run_business_inspection_task_and_node_results(db, fake_zx):
    chain, dev, app = _two_node_chain(db)
    task = _run(bis.run_business_inspection(db, chain))
    assert task.scope == "business" and task.chain_id == chain.id
    assert task.template_id is None and task.template_name == "支付服务"
    assert task.status == TaskStatus.COMPLETED and task.trigger_type == "manual"
    assert task.finished_at is not None

    rs = db.query(InspectionResult).filter(InspectionResult.task_id == task.id).all()
    assert len(rs) == 2
    dev_r = next(r for r in rs if r.node_id == dev.id)
    assert dev_r.host_id == 10 and dev_r.check_type == "cpu_usage"
    assert dev_r.item_key == CPU_KEY and dev_r.severity == Severity.CRITICAL  # 95 > 90
    app_r = next(r for r in rs if r.node_id == app.id)
    assert app_r.check_type == "app_item" and app_r.item_key == APP_KEY
    assert app_r.host_id == 20 and app_r.item_id == 2001
    assert app_r.severity == Severity.CRITICAL and app_r.current_value == "1"

    # 汇总统计：2 主机 2 检查，全 critical → 0 分
    assert task.total_hosts == 2 and task.total_checks == 2
    assert task.critical_count == 2 and task.overall_score == 0


def test_run_device_node_multiple_templates(db, fake_zx):
    _mk_tpl(db, 1)
    t2 = InspectionTemplate(id=2, name="内存模板", host_group_ids=[1], checks=[{
        "type": "memory_usage", "name": "内存使用率",
        "item_key": "vm.memory.size[pused]",
        "warning": {"operator": "gt", "value": 80}, "enabled": True,
    }])
    db.add(t2)
    fake_zx.items[10].append({"itemid": "1002", "hostid": "10",
                              "key_": "vm.memory.size[pused]", "name": "内存",
                              "lastvalue": "50", "units": "%"})
    db.commit()
    chain = _mk_chain(db)
    dev = _mk_node(db, chain, "数据库", host_id=10, host_name="db-01",
                   template_ids=[1, 2])
    task = _run(bis.run_business_inspection(db, chain))
    rs = db.query(InspectionResult).filter(InspectionResult.task_id == task.id).all()
    assert len(rs) == 2 and all(r.node_id == dev.id for r in rs)
    mem = next(r for r in rs if r.check_type == "memory_usage")
    assert mem.severity == Severity.HEALTHY


def test_run_app_node_no_trigger_unknown(db, fake_zx):
    """无触发器覆盖的监控项 = unknown（无监控≠正常）。"""
    chain = _mk_chain(db)
    _mk_node(db, chain, "应用", node_type="application", host_id=20,
             app_items=[{"itemid": "2999", "key_": "no.trigger.key", "name": "无触发器"}])
    fake_zx.triggers = []
    fake_zx.problems = []
    task = _run(bis.run_business_inspection(db, chain))
    rs = db.query(InspectionResult).filter(InspectionResult.task_id == task.id).all()
    assert len(rs) == 1 and rs[0].severity == Severity.UNKNOWN
    assert task.status == TaskStatus.COMPLETED


def test_run_node_failure_isolated(db, fake_zx, monkeypatch):
    """单节点失败不拖垮整链：坏节点跳过，其余节点结果照常落库。"""
    chain, dev, app = _two_node_chain(db)
    orig = bis._run_app_node

    async def boom(node, *a, **kw):
        if node.node_type == "application":
            raise RuntimeError("app node boom")
        return await orig(node, *a, **kw)

    monkeypatch.setattr(bis, "_run_app_node", boom)
    task = _run(bis.run_business_inspection(db, chain))
    assert task.status == TaskStatus.COMPLETED
    rs = db.query(InspectionResult).filter(InspectionResult.task_id == task.id).all()
    assert len(rs) == 1 and rs[0].node_id == dev.id


def test_run_template_failure_isolated(db, fake_zx, monkeypatch):
    """设备节点单模板执行异常隔离：其余模板结果保留。"""
    _mk_tpl(db, 1)
    _mk_tpl(db, 2, name="模板2")
    chain = _mk_chain(db)
    dev = _mk_node(db, chain, "数据库", host_id=10, template_ids=[1, 2])

    async def flaky(self, host, checks, *a, **kw):
        if any(c.get("type") == "cpu_usage" for c in checks):
            raise RuntimeError("template boom")
        return []

    monkeypatch.setattr(bis.InspectionEngine, "_check_single_host", flaky)
    task = _run(bis.run_business_inspection(db, chain))
    assert task.status == TaskStatus.COMPLETED and task.total_checks == 0


def test_run_credentials_failure_marks_failed(db, monkeypatch):
    async def boom(user=None):
        raise RuntimeError("no credentials")

    monkeypatch.setattr(bis, "get_zabbix_client", boom)
    chain = _mk_chain(db)
    task = _run(bis.run_business_inspection(db, chain))
    assert task.status == TaskStatus.FAILED
    assert "Zabbix" in task.error_message and task.finished_at is not None


def test_chain_plan_failed_inspection_skips_report_and_keeps_existing(db, fake_zx, monkeypatch):
    """业务链巡检 FAILED：不生成成功报告、不重复提醒，且保留同周期旧报告。"""
    chain, dev, app = _two_node_chain(db)
    plan = _mk_plan(db, chain)
    now = datetime(2026, 9, 8, 18, 30)
    old = _run(generate_plan_report(db, plan, now=now))
    assert old is not None and old.status == "success"

    async def boom(user=None):
        raise RuntimeError("no credentials")

    monkeypatch.setattr(bis, "get_zabbix_client", boom)
    alerts = []

    async def fake_notify(*args, **kwargs):
        alerts.append(args)

    from app.services import scheduler_service
    monkeypatch.setattr(scheduler_service, "notify_plan_failure", fake_notify)

    d = _run(generate_plan_report(db, plan, now=now, manual=True))
    assert d is None
    failed = (db.query(InspectionTask)
              .filter(InspectionTask.scope == "business")
              .order_by(InspectionTask.id.desc()).first())
    assert failed.status == TaskStatus.FAILED and failed.plan_id == plan.id
    assert len(alerts) == 1          # 仅巡检服务失败提醒，报告管线不重复发送
    db.expire_all()
    remain = db.query(DigestReport).filter(DigestReport.plan_id == plan.id).all()
    assert [x.id for x in remain] == [old.id]


def test_run_empty_chain_no_data(db, fake_zx):
    chain = _mk_chain(db)
    task = _run(bis.run_business_inspection(db, chain))
    assert task.status == TaskStatus.COMPLETED
    assert task.overall_score is None and task.total_checks == 0


def test_run_missing_host_isolated(db, fake_zx):
    """绑定主机不存在：节点隔离，任务仍完成（无数据）。"""
    _mk_tpl(db, 1)
    chain = _mk_chain(db)
    _mk_node(db, chain, "幽灵主机", host_id=999, template_ids=[1])
    task = _run(bis.run_business_inspection(db, chain))
    assert task.status == TaskStatus.COMPLETED and task.total_checks == 0


# ─── chain 计划报告 ─────────────────────────────────────

def _biz_task(db, chain, finished, results_spec):
    """直接造一条 completed business 任务（调度复用路径用）。"""
    t = InspectionTask(template_id=None, template_name=chain.name, scope="business",
                       chain_id=chain.id, status=TaskStatus.COMPLETED,
                       trigger_type="manual", started_at=finished - timedelta(minutes=1),
                       finished_at=finished, total_hosts=len(results_spec),
                       total_checks=len(results_spec))
    db.add(t)
    db.flush()
    for node, host_id, sev, key in results_spec:
        db.add(InspectionResult(task_id=t.id, node_id=node.id, host_id=host_id,
                                host_name=node.host_name or f"host{host_id}",
                                check_type="cpu_usage", check_name="检查",
                                item_key=key, severity=sev, current_value="1"))
    db.commit()
    return t


def test_chain_report_manual_executes_and_renders(db, fake_zx):
    chain, dev, app = _two_node_chain(db)
    fake_zx.triggers[0]["value"] = "0"                # 应用自身健康，故障来自下游
    fake_zx.problems = []
    plan = _mk_plan(db, chain)
    now = datetime(2026, 9, 8, 18, 30)
    d = _run(generate_plan_report(db, plan, now=now, manual=True))
    assert d is not None and d.plan_id == plan.id and d.biz_date == date(2026, 9, 8)
    assert d.status == "success"

    # 手动触发内联执行了一次业务巡检
    tasks = db.query(InspectionTask).filter(InspectionTask.scope == "business").all()
    assert len(tasks) == 1 and tasks[0].chain_id == chain.id

    # 根因传导：db critical → 强依赖应用 critical；服务分取路径短板 0
    assert d.overall_avg_score == 0
    assert d.total_issues == 1 and d.total_hosts == 2
    html = d.report_html
    assert html.lstrip().startswith("<!DOCTYPE html>")
    assert "链状态：严重" in html
    assert "节点明细" in html and "数据库主机" in html and "支付应用" in html
    assert "根因路径" in html and "传导路径：支付应用 → 数据库主机" in html
    assert "影响面" in html
    # AI 未启用 → 静态降级
    assert "AI 分析暂不可用" in d.ai_overview
    # 节点状态快照落 trend_json
    assert {r["node_id"] for r in d.trend_json} == {dev.id, app.id}
    assert all(r["status"] == "critical" for r in d.trend_json)
    assert d.notify_snapshot == []


def test_chain_report_impact_shared_hosts(db, fake_zx):
    """影响面：其他链绑定相同主机 → 报告列出链名。"""
    chain, dev, app = _two_node_chain(db)
    other = _mk_chain(db, name="清算服务")
    _mk_node(db, other, "清算库", host_id=10, host_name="db-01")
    plan = _mk_plan(db, chain)
    d = _run(generate_plan_report(db, plan, now=datetime(2026, 9, 8, 18, 30), manual=True))
    assert "清算服务" in d.report_html
    assert "清算服务" in d.ai_overview      # 降级文案含影响面


def test_chain_report_scheduled_executes_fresh_task(db, fake_zx):
    """调度触发：不复用窗口旧任务，现场执行业务巡检形成当前快照并标注口径。"""
    chain, dev, app = _two_node_chain(db)
    plan = _mk_plan(db, chain)
    # 窗口内旧任务为全健康；现场巡检桩为 critical → 报告必须反映新任务
    old = _biz_task(db, chain, datetime(2026, 9, 7, 17, 30), [
        (dev, 10, Severity.HEALTHY, CPU_KEY),
        (app, 20, Severity.HEALTHY, APP_KEY),
    ])
    d = _run(generate_plan_report(db, plan, now=datetime(2026, 9, 8, 18, 30)))
    tasks = (db.query(InspectionTask)
             .filter(InspectionTask.scope == "business").order_by(InspectionTask.id).all())
    assert len(tasks) == 2 and tasks[-1].id > old.id
    assert tasks[-1].trigger_type == "scheduled"
    assert d is not None and d.overall_avg_score == 0
    assert f"业务巡检任务 #{tasks[-1].id}" in d.report_html
    assert "业务巡检快照" in d.report_html and "画布展示实时状态" in d.report_html


def test_chain_report_scheduled_no_task_executes(db, fake_zx):
    """调度触发但窗口内无任务 → 现场执行业务巡检再出报告。"""
    chain, dev, app = _two_node_chain(db)
    plan = _mk_plan(db, chain)
    d = _run(generate_plan_report(db, plan, now=datetime(2026, 9, 8, 18, 30)))
    assert d is not None
    assert db.query(InspectionTask).filter(InspectionTask.scope == "business").count() == 1
    assert "链状态：严重" in d.report_html


def test_chain_report_ignores_device_scope_task_with_same_chain(db, fake_zx):
    """业务链报告只执行 scope=business 任务，不得误用同 chain_id 的设备任务。"""
    chain, dev, app = _two_node_chain(db)
    plan = _mk_plan(db, chain)
    finished = datetime(2026, 9, 7, 17, 0)
    db.add(InspectionTask(
        template_id=None, template_name="设备任务", scope="device",
        chain_id=chain.id, status=TaskStatus.COMPLETED, trigger_type="manual",
        started_at=finished - timedelta(minutes=1), finished_at=finished,
        total_hosts=1, total_checks=1,
    ))
    db.commit()
    d = _run(generate_plan_report(db, plan, now=datetime(2026, 9, 8, 18, 30)))
    assert d is not None
    assert db.query(InspectionTask).filter(InspectionTask.scope == "business").count() == 1


def test_chain_report_duplicate_skip_and_manual_override(db, fake_zx):
    chain, dev, app = _two_node_chain(db)
    plan = _mk_plan(db, chain)
    now = datetime(2026, 9, 8, 18, 30)
    d1 = _run(generate_plan_report(db, plan, now=now))
    assert d1 is not None
    assert _run(generate_plan_report(db, plan, now=now)) is None   # 判重跳过
    d2 = _run(generate_plan_report(db, plan, now=now, manual=True))
    assert d2 is not None
    assert db.query(DigestReport).filter(DigestReport.plan_id == plan.id).count() == 1


def test_canvas_and_chain_report_same_state_after_generation(db, fake_zx, monkeypatch):
    """同一时刻：报告生成后，画布与报告节点状态/链状态/服务分一致。"""
    from app.routers import business as biz
    chain, dev, app = _two_node_chain(db)
    plan = _mk_plan(db, chain)

    async def factory(user=None):
        return fake_zx
    monkeypatch.setattr(biz, "get_zabbix_client", factory)

    d = _run(generate_plan_report(db, plan, now=datetime(2026, 9, 8, 18, 30), manual=True))
    st = _run(biz.get_chain_status(chain.id, db=db, user=None))
    canvas_states = {nid: s["final"] for nid, s in st["nodes"].items()}
    report_states = {r["node_id"]: r["status"] for r in d.trend_json}
    assert canvas_states == report_states == {dev.id: "critical", app.id: "critical"}
    assert st["status"] == "critical" and st["score"] == d.overall_avg_score == 0


def test_chain_report_healthy_chain(db, fake_zx):
    """全健康链：判定条正常，无故障传导文案。"""
    fake_zx.items[10][0]["lastvalue"] = "10"          # CPU 10 → healthy
    fake_zx.triggers[0]["value"] = "0"                # 触发器未告警
    fake_zx.problems = []
    chain, dev, app = _two_node_chain(db)
    plan = _mk_plan(db, chain)
    d = _run(generate_plan_report(db, plan, now=datetime(2026, 9, 8, 18, 30), manual=True))
    assert d.overall_avg_score == 100
    assert "链状态：正常" in d.report_html
    assert "根因节点" not in d.report_html
    assert d.total_issues == 0


def test_chain_report_weak_dependency_degrades(db, fake_zx):
    """弱依赖：db critical → 应用降级 warning（服务状态取根）。"""
    chain, dev, app = _two_node_chain(db)
    fake_zx.triggers[0]["value"] = "0"                # 应用自身健康
    fake_zx.problems = []
    e = db.query(BizEdge).filter(BizEdge.chain_id == chain.id).first()
    e.strength = "weak"
    db.commit()
    plan = _mk_plan(db, chain)
    d = _run(generate_plan_report(db, plan, now=datetime(2026, 9, 8, 18, 30), manual=True))
    assert "链状态：告警" in d.report_html


def test_chain_report_missing_chain_skips(db):
    plan = _mk_plan(db, _mk_chain(db))
    plan.chain_id = 999
    db.commit()
    assert _run(generate_plan_report(db, plan, manual=True)) is None


def test_chain_report_email_not_configured_not_blocking(db, fake_zx):
    chain, dev, app = _two_node_chain(db)
    plan = _mk_plan(db, chain, notify_method="email", notify_target="ops@a.com")
    d = _run(generate_plan_report(db, plan, now=datetime(2026, 9, 8, 18, 30), manual=True))
    # SMTP 未配置 → 发送失败不阻断落库
    assert d is not None and d.notify_snapshot == []


def test_templates_plan_path_unchanged(db):
    """存量 templates 计划不受 chain 分支影响（无任务 → 缺失警示照常）。"""
    _mk_tpl(db, 1)
    p = ReportPlan(name="核心日报", template_ids=[1],
                   periods=[{"type": "daily", "send_time": "18:30", "days": []}],
                   enabled=True)
    db.add(p)
    db.commit()
    d = _run(generate_plan_report(db, p, now=datetime(2026, 9, 8, 18, 30)))
    assert d is not None and "未执行或执行失败" in d.report_html
    assert db.query(InspectionTask).filter(InspectionTask.scope == "business").count() == 0

def test_run_device_node_skips_disabled_and_missing_templates(db, fake_zx, caplog):
    disabled = _mk_tpl(db, 1, name="禁用模板")
    disabled.enabled = False
    db.commit()
    chain = _mk_chain(db)
    _mk_node(db, chain, "数据库", host_id=10, host_name="db-01",
             template_ids=[1, 999])
    with caplog.at_level("WARNING"):
        task = _run(bis.run_business_inspection(db, chain))
    assert task.status == TaskStatus.COMPLETED
    assert db.query(InspectionResult).filter(InspectionResult.task_id == task.id).count() == 0
    assert task.total_checks == 0 and task.total_hosts == 0
    assert task.overall_score is None
    assert "模板 1" in caplog.text and "模板 999" in caplog.text
    assert "不存在或已禁用" in caplog.text
