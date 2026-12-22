"""业务巡检与业务链报告测试（统一主机+监控项+健康触发器节点模型）。

覆盖：
- run_business_inspection：任务归属、监控项明细由所选触发器判级、
  未覆盖触发器额外落结果、同主机多节点隔离、单节点失败隔离、
  凭据失败 FAILED、空链无数据；
- chain 计划报告：手动/调度现场执行、渲染（判定条/节点明细/根因路径/影响面）、
  根因传导、判重与手动覆盖、AI 静态降级、链删除跳过、业务画布与报告同状态。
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
from app.services.biz_group import trigger_signature_token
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
MEM_KEY = "vm.memory.size[pused]"
DISK_KEY = "vfs.fs.size[/,pused]"
SVC_KEY = "net.tcp.listen[8080]"

M_CPU = {"itemid": "1001", "key_": CPU_KEY, "name": "CPU 使用率", "unit": "%"}
M_MEM = {"itemid": "1002", "key_": MEM_KEY, "name": "内存使用率", "unit": "%"}
M_DISK = {"itemid": "1003", "key_": DISK_KEY, "name": "磁盘使用率", "unit": "%"}
M_SVC = {"itemid": "2001", "key_": SVC_KEY, "name": "端口监听", "unit": ""}

T_CPU = {"triggerid": "9001", "description": "CPU 过高", "priority": 4,
         "itemids": ["1001"]}
T_MEM = {"triggerid": "9002", "description": "内存过高", "priority": 3,
         "itemids": ["1002"]}
T_DISK = {"triggerid": "9003", "description": "磁盘过高", "priority": 4,
          "itemids": ["1003"]}
T_SVC = {"triggerid": "9004", "description": "端口异常", "priority": 4,
         "itemids": ["2001"]}


def _run(coro):
    return asyncio.run(coro)


def _mk_chain(db, name="支付服务", root_ids=None):
    c = BizChain(name=name, root_node_ids=root_ids or [])
    db.add(c)
    db.commit()
    return c


def _mk_node(db, chain, name, host_id=10, host_name="", metrics=None, triggers=None):
    n = BizNode(chain_id=chain.id, name=name, host_id=host_id, host_name=host_name,
                metrics=metrics or [], triggers=triggers or [])
    db.add(n)
    db.commit()
    return n


def _group_trigger(description, item_keys, priority=4):
    return {
        "triggerid": "9100", "description": description, "priority": priority,
        "itemids": [], "item_keys": list(item_keys),
        "signature": trigger_signature_token(description, item_keys),
    }


def _mk_group_node(db, chain, name="数据库集群", group_id=1, group_name="数据库集群",
                   host_id=10, host_name="db-01", metrics=None, triggers=None):
    n = BizNode(
        chain_id=chain.id, name=name, target_type="host_group",
        host_id=host_id, host_name=host_name,
        host_group_id=group_id, host_group_name=group_name,
        metrics=[dict(M_CPU)] if metrics is None else metrics,
        triggers=[_group_trigger("CPU 过高", [CPU_KEY])] if triggers is None else triggers,
    )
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
        self.hosts = hosts or {}
        self.items = items or {}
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
            group_ids = {str(g) for g in (params.get("groupids") or [])}
            out = []
            for hid, h in self.hosts.items():
                if ids is not None and hid not in ids:
                    continue
                if group_ids:
                    groups = {str(g.get("groupid")) for g in (h.get("groups") or [])}
                    if not (groups & group_ids):
                        continue
                out.append(h)
            return out
        if method == "item.get":
            hid = int(params.get("hostids", [0])[0])
            items = self.items.get(hid, [])
            keys = (params.get("filter") or {}).get("key_")
            if keys:
                items = [i for i in items if i.get("key_") in keys]
            return items
        if method == "trigger.get":
            ids = set(params.get("triggerids") or [])
            host_ids = {str(h) for h in (params.get("hostids") or [])}
            select_items = params.get("selectItems") or []
            select_hosts = params.get("selectHosts") or []
            out = []
            for t in self.triggers:
                if ids and str(t.get("triggerid")) not in ids:
                    continue
                t_hosts = [str(h) for h in (t.get("hosts") or [])]
                if host_ids and t_hosts and not (host_ids & set(t_hosts)):
                    continue
                t2 = dict(t)
                item_ids = t.get("itemids") or []
                item_keys = t.get("item_keys") or []
                items = []
                for idx, iid in enumerate(item_ids):
                    item = {"itemid": iid}
                    if "key_" in select_items:
                        item["key_"] = item_keys[idx] if idx < len(item_keys) else ""
                    items.append(item)
                if not item_ids and "key_" in select_items:
                    items = [{"key_": key} for key in item_keys]
                t2["items"] = items
                if "hostid" in select_hosts:
                    t2["hosts"] = [{"hostid": h} for h in t_hosts]
                out.append(t2)
            return out
        if method == "problem.get":
            ids = set(params.get("objectids") or [])
            return [p for p in self.problems
                    if not ids or str(p.get("objectid")) in ids]
        return []


@pytest.fixture()
def fake_zx(monkeypatch):
    """默认桩：主机 10（db-01）与 20（app-01），setup() 可配置触发器状态。"""
    fake = FakeZabbix(
        hosts={
            10: {"hostid": "10", "host": "db-01", "name": "db-01",
                 "groups": [{"groupid": "1", "name": "数据库集群"}],
                 "interfaces": [{"ip": "10.0.0.10"}]},
            20: {"hostid": "20", "host": "app-01", "name": "app-01",
                 "groups": [{"groupid": "2", "name": "应用集群"}],
                 "interfaces": [{"ip": "10.0.0.20"}]},
        },
        items={
            10: [
                {"itemid": "1001", "hostid": "10", "key_": CPU_KEY,
                 "name": "CPU utilization", "lastvalue": "95", "units": "%"},
                {"itemid": "1002", "hostid": "10", "key_": MEM_KEY,
                 "name": "Memory", "lastvalue": "50", "units": "%"},
                {"itemid": "1003", "hostid": "10", "key_": DISK_KEY,
                 "name": "Disk", "lastvalue": "95", "units": "%"},
            ],
            20: [
                {"itemid": "2001", "hostid": "20", "key_": SVC_KEY,
                 "name": "端口监听", "lastvalue": "1", "units": ""},
            ],
        },
        triggers=[
            {"triggerid": "9001", "value": "0", "priority": "4",
             "itemids": ["1001"]},
            {"triggerid": "9002", "value": "0", "priority": "3",
             "itemids": ["1002"]},
            {"triggerid": "9003", "value": "0", "priority": "4",
             "itemids": ["1003"]},
            {"triggerid": "9004", "value": "0", "priority": "4",
             "itemids": ["2001"]},
        ],
        problems=[],
    )

    async def factory(user=None):
        return fake

    monkeypatch.setattr(bis, "get_zabbix_client", factory)
    monkeypatch.setattr(bis, "ZabbixClient", lambda **kw: fake)
    return fake


def _set_trigger(fake: FakeZabbix, triggerid: str, value: str = "1",
                 severity: int | None = None):
    for t in fake.triggers:
        if t["triggerid"] == triggerid:
            t["value"] = value
            if value == "1" and severity is not None:
                fake.problems = [p for p in fake.problems
                                 if str(p.get("objectid")) != triggerid]
                fake.problems.append({"objectid": triggerid, "severity": severity})


def _two_node_chain(db):
    """支付网关(20) 强依赖 数据库主机(10)；根=支付网关节点。"""
    chain = _mk_chain(db)
    dev = _mk_node(db, chain, "数据库主机", host_id=10, host_name="db-01",
                   metrics=[dict(M_DISK)], triggers=[dict(T_DISK)])
    app = _mk_node(db, chain, "支付网关", host_id=20, host_name="app-01",
                   metrics=[dict(M_SVC)], triggers=[dict(T_SVC)])
    _mk_edge(db, chain, app, dev)
    chain.root_node_ids = [app.id]
    db.commit()
    return chain, dev, app


# ─── 业务巡检执行 ───────────────────────────────────────

def test_run_business_inspection_task_and_node_results(db, fake_zx):
    _set_trigger(fake_zx, "9003", "1", 4)
    _set_trigger(fake_zx, "9004", "1", 4)
    chain, dev, app = _two_node_chain(db)
    task = _run(bis.run_business_inspection(db, chain))
    assert task.scope == "business" and task.chain_id == chain.id
    assert task.template_id is None and task.template_name == "支付服务"
    assert task.status == TaskStatus.COMPLETED and task.trigger_type == "manual"
    assert task.finished_at is not None

    rs = db.query(InspectionResult).filter(InspectionResult.task_id == task.id).all()
    assert len(rs) == 2
    dev_r = next(r for r in rs if r.node_id == dev.id)
    assert dev_r.host_id == 10 and dev_r.check_type == "zabbix_item"
    assert dev_r.check_name == "磁盘使用率" and dev_r.item_key == DISK_KEY
    assert dev_r.severity == Severity.CRITICAL and dev_r.current_value == "95"
    app_r = next(r for r in rs if r.node_id == app.id)
    assert app_r.host_id == 20 and app_r.item_id == 2001
    assert app_r.check_type == "zabbix_item" and app_r.item_key == SVC_KEY
    assert app_r.severity == Severity.CRITICAL and app_r.current_value == "1"

    assert task.total_hosts == 2 and task.total_checks == 2
    assert task.critical_count == 2 and task.overall_score == 0


def test_run_node_metrics_graded_by_selected_triggers(db, fake_zx):
    """同一节点的多个监控项：各自按关联触发器判级，未覆盖指标为 unknown。"""
    _set_trigger(fake_zx, "9002", "1", 2)
    chain = _mk_chain(db)
    node = _mk_node(db, chain, "数据库", host_id=10, host_name="db-01",
                    metrics=[dict(M_CPU), dict(M_MEM), dict(M_DISK)],
                    triggers=[dict(T_CPU), dict(T_MEM)])
    task = _run(bis.run_business_inspection(db, chain))
    rs = db.query(InspectionResult).filter(InspectionResult.task_id == task.id).all()
    assert len(rs) == 3 and all(r.node_id == node.id for r in rs)
    by_key = {r.item_key: r for r in rs}
    assert by_key[CPU_KEY].severity == Severity.HEALTHY
    assert by_key[MEM_KEY].severity == Severity.WARNING
    assert by_key[DISK_KEY].severity == Severity.UNKNOWN
    # 节点分 = 已关联监控项平均：(100 + 60) / 2，unknown 不参与
    assert task.overall_score == 80.0


def test_run_uncovered_trigger_extra_result(db, fake_zx):
    """未被任何所选监控项覆盖的触发器额外落 zabbix_trigger 结果。"""
    _set_trigger(fake_zx, "9003", "1", 4)  # 磁盘触发器 item 1103 不在 metrics
    chain = _mk_chain(db)
    node = _mk_node(db, chain, "数据库", host_id=10, host_name="db-01",
                    metrics=[dict(M_CPU)], triggers=[dict(T_CPU), dict(T_DISK)])
    task = _run(bis.run_business_inspection(db, chain))
    rs = db.query(InspectionResult).filter(InspectionResult.task_id == task.id).all()
    assert len(rs) == 2 and all(r.node_id == node.id for r in rs)
    item_r = next(r for r in rs if r.check_type == "zabbix_item")
    trig_r = next(r for r in rs if r.check_type == "zabbix_trigger")
    assert item_r.item_key == CPU_KEY and item_r.severity == Severity.HEALTHY
    assert trig_r.check_name == "磁盘过高" and trig_r.severity == Severity.CRITICAL
    # 关联监控项 100 分 + 未覆盖触发器 0 分，节点平均 50
    assert task.overall_score == 50.0


def test_run_trigger_linked_by_item_key_covers_metric(db, fake_zx):
    """仅带 item_keys 的触发器也应覆盖同 key 监控项，不重复落触发器结果。"""
    chain = _mk_chain(db)
    node = _mk_node(db, chain, "数据库", host_id=10, host_name="db-01",
                    metrics=[dict(M_CPU)],
                    triggers=[{"triggerid": "9001", "description": "CPU 过高",
                               "priority": 4, "itemids": [], "item_keys": [CPU_KEY]}])
    task = _run(bis.run_business_inspection(db, chain))
    rs = db.query(InspectionResult).filter(InspectionResult.task_id == task.id).all()
    assert len(rs) == 1 and rs[0].node_id == node.id
    assert rs[0].check_type == "zabbix_item" and rs[0].item_key == CPU_KEY
    assert rs[0].severity == Severity.HEALTHY
    assert task.overall_score == 100.0


def test_run_same_host_multiple_nodes_isolated(db, fake_zx):
    _set_trigger(fake_zx, "9001", "1", 4)
    chain = _mk_chain(db)
    a = _mk_node(db, chain, "CPU节点", host_id=10, host_name="db-01",
                 metrics=[dict(M_CPU)], triggers=[dict(T_CPU)])
    b = _mk_node(db, chain, "内存节点", host_id=10, host_name="db-01",
                 metrics=[dict(M_MEM)], triggers=[dict(T_MEM)])
    task = _run(bis.run_business_inspection(db, chain))
    rs = db.query(InspectionResult).filter(InspectionResult.task_id == task.id).all()
    by_node = {r.node_id: r for r in rs}
    assert by_node[a.id].severity == Severity.CRITICAL
    assert by_node[b.id].severity == Severity.HEALTHY


def test_run_trigger_fetch_failure_marks_failed(db, fake_zx, monkeypatch):
    """trigger.get 失败时巡检任务 FAILED，不能静默完成成全 unknown。"""
    orig = fake_zx.call

    async def boom(method, params=None):
        if method == "trigger.get":
            raise RuntimeError("trigger.get down")
        return await orig(method, params)

    monkeypatch.setattr(fake_zx, "call", boom)
    chain = _mk_chain(db)
    _mk_node(db, chain, "数据库", host_id=10, host_name="db-01",
             metrics=[dict(M_CPU)], triggers=[dict(T_CPU)])
    task = _run(bis.run_business_inspection(db, chain))
    assert task.status == TaskStatus.FAILED
    assert task.error_message and "trigger.get down" in task.error_message


def test_run_node_failure_isolated(db, fake_zx, monkeypatch):
    chain, dev, app = _two_node_chain(db)
    orig = bis._run_node

    async def boom(node, *a, **kw):
        if node.id == app.id:
            raise RuntimeError("app node boom")
        return await orig(node, *a, **kw)

    monkeypatch.setattr(bis, "_run_node", boom)
    task = _run(bis.run_business_inspection(db, chain))
    assert task.status == TaskStatus.COMPLETED
    rs = db.query(InspectionResult).filter(InspectionResult.task_id == task.id).all()
    assert len(rs) == 1 and rs[0].node_id == dev.id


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
    assert len(alerts) == 1
    db.expire_all()
    remain = db.query(DigestReport).filter(DigestReport.plan_id == plan.id).all()
    assert [x.id for x in remain] == [old.id]


def test_run_empty_chain_no_data(db, fake_zx):
    chain = _mk_chain(db)
    task = _run(bis.run_business_inspection(db, chain))
    assert task.status == TaskStatus.COMPLETED
    assert task.overall_score is None and task.total_checks == 0


def test_run_missing_host_isolated(db, fake_zx):
    chain = _mk_chain(db)
    _mk_node(db, chain, "幽灵主机", host_id=999, host_name="ghost",
             metrics=[dict(M_CPU)], triggers=[dict(T_CPU)])
    task = _run(bis.run_business_inspection(db, chain))
    assert task.status == TaskStatus.COMPLETED and task.total_checks == 0


# ─── chain 计划报告 ─────────────────────────────────────

def test_chain_report_manual_executes_and_renders(db, fake_zx):
    _set_trigger(fake_zx, "9003", "1", 4)  # DB critical；应用自身 healthy
    chain, dev, app = _two_node_chain(db)
    plan = _mk_plan(db, chain)
    now = datetime(2026, 9, 8, 18, 30)
    d = _run(generate_plan_report(db, plan, now=now, manual=True))
    assert d is not None and d.plan_id == plan.id and d.biz_date == date(2026, 9, 8)
    assert d.status == "success"

    tasks = db.query(InspectionTask).filter(InspectionTask.scope == "business").all()
    assert len(tasks) == 1 and tasks[0].chain_id == chain.id
    assert d.detail_task_id == tasks[0].id

    assert d.overall_avg_score == 50.0  # DB 0 分 + 应用 100 分，节点加权平均
    assert d.total_issues == 1 and d.total_hosts == 2
    html = d.report_html
    assert html.lstrip().startswith("<!DOCTYPE html>")
    assert "链状态：严重" in html
    assert "节点明细" in html and "数据库主机" in html and "支付网关" in html
    assert "根因路径" in html and "传导路径：支付网关 → 数据库主机" in html
    assert "影响面" in html
    assert "AI 分析暂不可用" in d.ai_overview
    assert {r["node_id"] for r in d.trend_json} == {dev.id, app.id}
    assert all(r["status"] == "critical" for r in d.trend_json)
    assert d.notify_snapshot == []
    assert "业务巡检任务 #" not in html


def test_chain_report_impact_shared_hosts(db, fake_zx):
    """影响面：其他链绑定相同主机 → 报告列出链名与主机名。"""
    chain, dev, app = _two_node_chain(db)
    other = _mk_chain(db, name="清算服务")
    _mk_node(db, other, "清算库", host_id=10, host_name="db-01",
             metrics=[dict(M_CPU)], triggers=[dict(T_CPU)])
    plan = _mk_plan(db, chain)
    d = _run(generate_plan_report(db, plan, now=datetime(2026, 9, 8, 18, 30), manual=True))
    assert "清算服务" in d.report_html
    assert "db-01" in d.report_html
    assert "清算服务" in d.ai_overview


def test_chain_report_scheduled_executes_fresh_task(db, fake_zx):
    """调度触发：现场执行业务巡检形成当前快照，不复用窗口旧任务。"""
    _set_trigger(fake_zx, "9003", "1", 4)
    chain, dev, app = _two_node_chain(db)
    plan = _mk_plan(db, chain)
    finished = datetime(2026, 9, 7, 17, 30)
    old = InspectionTask(template_name=chain.name, scope="business", chain_id=chain.id,
                         status=TaskStatus.COMPLETED, trigger_type="manual",
                         started_at=finished - timedelta(minutes=1), finished_at=finished)
    db.add(old)
    db.commit()
    d = _run(generate_plan_report(db, plan, now=datetime(2026, 9, 8, 18, 30)))
    tasks = (db.query(InspectionTask)
             .filter(InspectionTask.scope == "business").order_by(InspectionTask.id).all())
    assert len(tasks) == 2 and tasks[-1].id > old.id
    assert tasks[-1].trigger_type == "scheduled"
    assert d is not None and d.overall_avg_score == 50.0
    assert "业务巡检快照" in d.report_html and "画布展示 Zabbix 实时触发器状态" in d.report_html
    assert "业务巡检任务 #" not in d.report_html


def test_chain_report_scheduled_no_task_executes(db, fake_zx):
    _set_trigger(fake_zx, "9003", "1", 4)
    chain, dev, app = _two_node_chain(db)
    plan = _mk_plan(db, chain)
    d = _run(generate_plan_report(db, plan, now=datetime(2026, 9, 8, 18, 30)))
    assert d is not None
    assert db.query(InspectionTask).filter(InspectionTask.scope == "business").count() == 1
    assert "链状态：严重" in d.report_html


def test_chain_report_ignores_device_scope_task_with_same_chain(db, fake_zx):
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
    assert _run(generate_plan_report(db, plan, now=now)) is None
    d2 = _run(generate_plan_report(db, plan, now=now, manual=True))
    assert d2 is not None
    assert db.query(DigestReport).filter(DigestReport.plan_id == plan.id).count() == 1


def test_canvas_and_chain_report_same_state_after_generation(db, fake_zx, monkeypatch):
    """同一时刻：报告生成后，画布与报告节点状态/链状态/服务分一致。"""
    from app.routers import business as biz
    _set_trigger(fake_zx, "9003", "1", 4)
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
    assert st["status"] == "critical" and st["score"] == d.overall_avg_score == 50.0


def test_group_node_expands_hosts_signature_and_report(db, fake_zx, monkeypatch):
    """群组节点逐主机展开：按签名匹配触发器，画布与报告展示主机数/异常主机。"""
    from app.routers import business as biz
    fake_zx.hosts[30] = {
        "hostid": "30", "host": "db-02", "name": "db-02",
        "groups": [{"groupid": "1", "name": "数据库集群"}],
        "interfaces": [{"ip": "10.0.0.30"}],
    }
    fake_zx.items[30] = [
        {"itemid": "3001", "hostid": "30", "key_": CPU_KEY,
         "name": "CPU utilization", "lastvalue": "50", "units": "%"},
    ]
    fake_zx.triggers.extend([
        {"triggerid": "9101", "description": "CPU 过高", "value": "0",
         "priority": "4", "itemids": ["1001"], "item_keys": [CPU_KEY],
         "hosts": ["10"]},
        {"triggerid": "9102", "description": "CPU 过高", "value": "1",
         "priority": "4", "itemids": ["3001"], "item_keys": [CPU_KEY],
         "hosts": ["30"]},
    ])
    fake_zx.problems = [{"objectid": "9102", "severity": 4}]

    chain = _mk_chain(db)
    node = _mk_group_node(db, chain)
    task = _run(bis.run_business_inspection(db, chain))
    rows = (db.query(InspectionResult)
            .filter(InspectionResult.task_id == task.id,
                    InspectionResult.node_id == node.id)
            .order_by(InspectionResult.host_id).all())
    assert [(r.host_id, r.severity) for r in rows] == [
        (10, Severity.HEALTHY), (30, Severity.CRITICAL)]
    assert task.total_hosts == 2 and task.total_checks == 2
    assert task.healthy_count == 1 and task.critical_count == 1

    async def factory(user=None):
        return fake_zx
    monkeypatch.setattr(biz, "get_zabbix_client", factory)
    st = _run(biz.get_chain_status(chain.id, db=db, user=None))
    ns = st["nodes"][node.id]
    assert ns["final"] == "critical"
    assert ns["group_host_count"] == 2
    assert ns["group_abnormal_hosts"] == ["db-02"]
    assert ns["group_unknown_hosts"] == []

    plan = _mk_plan(db, chain)
    d = _run(generate_plan_report(db, plan, now=datetime(2026, 9, 8, 18, 30), manual=True))
    html = d.report_html
    assert "群组主机明细" in html and "评分节点检查结果" in html
    assert "群组主机巡检结果" not in html
    assert "数据库集群（2 台主机；异常：db-02）" in html
    assert "db-01" in html and "db-02" in html
    node_row = next(r for r in d.trend_json if r["node_id"] == node.id)
    assert node_row["target_type"] == "host_group"
    assert node_row["host_count"] == 2 and node_row["abnormal_hosts"] == ["db-02"]


def test_chain_report_focuses_scored_nodes_and_collapses_unscored(db, fake_zx):
    """报告主表仅展开参与评分节点，不参与评分节点折叠到 details 汇总。"""
    chain, dev, app = _two_node_chain(db)
    dev.score_enabled = False
    db.commit()
    plan = _mk_plan(db, chain)
    d = _run(generate_plan_report(db, plan, now=datetime(2026, 9, 8, 18, 30), manual=True))
    html = d.report_html
    assert "评分节点明细（1 个）" in html
    assert "评分节点检查结果（1 条）" in html
    assert "不参与评分节点（1 个）" in html
    assert "群组主机巡检结果" not in html
    details_at = html.index("<details")
    assert "支付网关" in html[:details_at]
    assert "数据库主机" in html[details_at:]
    assert "未启用评分" in html[details_at:]
    assert "完整结果见明细 Excel 的「非评分明细」" in html[details_at:]
    scored_row = next(r for r in d.trend_json if r["node_id"] == app.id)
    unscored_row = next(r for r in d.trend_json if r["node_id"] == dev.id)
    assert scored_row["score_participates"] is True
    assert scored_row["score_checks"] == 1
    assert unscored_row["score_participates"] is False
    assert unscored_row["score_checks"] == 1


def test_group_node_skips_disabled_hosts(db, fake_zx, monkeypatch):
    """群组内禁用主机（status=1）不参与巡检与画布状态。"""
    from app.routers import business as biz
    fake_zx.hosts[30] = {
        "hostid": "30", "host": "db-02", "name": "db-02", "status": "1",
        "groups": [{"groupid": "1", "name": "数据库集群"}],
        "interfaces": [{"ip": "10.0.0.30"}],
    }
    fake_zx.items[30] = [
        {"itemid": "3001", "hostid": "30", "key_": CPU_KEY,
         "name": "CPU utilization", "lastvalue": "99", "units": "%"},
    ]
    fake_zx.triggers.extend([
        {"triggerid": "9101", "description": "CPU 过高", "value": "0",
         "priority": "4", "itemids": ["1001"], "item_keys": [CPU_KEY],
         "hosts": ["10"]},
        {"triggerid": "9102", "description": "CPU 过高", "value": "1",
         "priority": "4", "itemids": ["3001"], "item_keys": [CPU_KEY],
         "hosts": ["30"]},
    ])
    fake_zx.problems = [{"objectid": "9102", "severity": 4}]

    chain = _mk_chain(db)
    node = _mk_group_node(db, chain)
    task = _run(bis.run_business_inspection(db, chain))
    rows = db.query(InspectionResult).filter(InspectionResult.task_id == task.id).all()
    assert [(r.host_id, r.severity) for r in rows] == [(10, Severity.HEALTHY)]
    assert task.total_hosts == 1

    async def factory(user=None):
        return fake_zx
    monkeypatch.setattr(biz, "get_zabbix_client", factory)
    st = _run(biz.get_chain_status(chain.id, db=db, user=None))
    assert st["nodes"][node.id]["final"] == "healthy"
    assert st["nodes"][node.id]["group_host_count"] == 1


def test_report_node_state_ignores_unlinked_metric_unknown(db, fake_zx):
    """未关联任何选中触发器监控项的 unknown 明细不污染节点与报告状态。"""
    chain = _mk_chain(db)
    node = _mk_node(db, chain, "数据库", host_id=10, host_name="db-01",
                    metrics=[dict(M_CPU), dict(M_MEM), dict(M_DISK)],
                    triggers=[dict(T_CPU), dict(T_MEM)])
    task = _run(bis.run_business_inspection(db, chain))
    rows = (db.query(InspectionResult)
            .filter(InspectionResult.task_id == task.id,
                    InspectionResult.node_id == node.id)
            .order_by(InspectionResult.id).all())
    by_key = {r.item_key: r.severity for r in rows}
    assert by_key[DISK_KEY] == Severity.UNKNOWN
    assert by_key[CPU_KEY] == Severity.HEALTHY

    plan = _mk_plan(db, chain)
    d = _run(generate_plan_report(db, plan, now=datetime(2026, 9, 8, 18, 30), manual=True))
    node_row = next(r for r in d.trend_json if r["node_id"] == node.id)
    assert node_row["status"] == "healthy"
    assert "链状态：正常" in d.report_html


def test_group_node_missing_host_trigger_is_unknown(db, fake_zx, monkeypatch):
    """群组内主机缺监控项/触发器签名时落 unknown，不被同组健康主机掩盖。"""
    from app.routers import business as biz
    fake_zx.hosts[30] = {
        "hostid": "30", "host": "db-02", "name": "db-02",
        "groups": [{"groupid": "1", "name": "数据库集群"}],
        "interfaces": [{"ip": "10.0.0.30"}],
    }
    fake_zx.items[30] = []
    fake_zx.triggers.append({
        "triggerid": "9101", "description": "CPU 过高", "value": "0",
        "priority": "4", "itemids": ["1001"], "item_keys": [CPU_KEY],
        "hosts": ["10"],
    })
    chain = _mk_chain(db)
    node = _mk_group_node(db, chain)
    task = _run(bis.run_business_inspection(db, chain))
    rows = (db.query(InspectionResult)
            .filter(InspectionResult.task_id == task.id,
                    InspectionResult.node_id == node.id)
            .order_by(InspectionResult.host_id).all())
    assert [(r.host_id, r.severity) for r in rows] == [
        (10, Severity.HEALTHY), (30, Severity.UNKNOWN)]

    async def factory(user=None):
        return fake_zx
    monkeypatch.setattr(biz, "get_zabbix_client", factory)
    st = _run(biz.get_chain_status(chain.id, db=db, user=None))
    ns = st["nodes"][node.id]
    assert ns["final"] == "unknown"
    assert ns["group_host_count"] == 2
    assert ns["group_abnormal_hosts"] == []
    assert ns["group_unknown_hosts"] == ["db-02"]
def test_chain_report_healthy_chain(db, fake_zx):
    chain, dev, app = _two_node_chain(db)
    plan = _mk_plan(db, chain)
    d = _run(generate_plan_report(db, plan, now=datetime(2026, 9, 8, 18, 30), manual=True))
    assert d.overall_avg_score == 100
    assert "链状态：正常" in d.report_html
    assert "根因节点" not in d.report_html
    assert d.total_issues == 0
    snapshot = d.category_json["chain_snapshot"]
    assert snapshot["status"]["status"] == "healthy"
    assert snapshot["node_count"] == 2


def test_chain_report_weak_dependency_degrades(db, fake_zx):
    _set_trigger(fake_zx, "9003", "1", 4)
    chain, dev, app = _two_node_chain(db)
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
    assert d is not None and d.notify_snapshot == []


def test_templates_plan_path_unchanged(db):
    _mk_tpl(db, 1)
    p = ReportPlan(name="核心日报", template_ids=[1],
                   periods=[{"type": "daily", "send_time": "18:30", "days": []}],
                   enabled=True)
    db.add(p)
    db.commit()
    d = _run(generate_plan_report(db, p, now=datetime(2026, 9, 8, 18, 30)))
    assert d is not None and "未执行或执行失败" in d.report_html
    assert db.query(InspectionTask).filter(InspectionTask.scope == "business").count() == 0
