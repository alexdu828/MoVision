"""巡检模板路由回归：CRUD 校验/主机组重算、删除引用规则、计划名填充、
预览主机约束、非巡检预览任务禁止发送预览通知。

TestClient + 内存 SQLite（ATTACH public）+ 桩 Zabbix，不触真实网络/数据库。
"""

import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models.models import (
    AuditLog, BizChain, BizNode, InspectionTask, InspectionTemplate,
    ReportPlan, ScheduleJob, TaskStatus,
)
from app.routers import templates as templates_router
from app.routers.auth import get_current_user
from app.schemas.schemas import TokenPayload


CPU_CHECK = {
    "type": "cpu_usage",
    "name": "CPU 使用率",
    "item_key": "system.cpu.util[,user]",
    "warning": {"operator": "gt", "value": 80},
    "error": {"operator": "gt", "value": 90},
    "enabled": True,
}


class FakeZabbix:
    """hostgroup.get / host.get（含 groupids AND 过滤）/ item.get 桩。"""

    def __init__(self):
        self.groups = {1: "生产组", 2: "数据库组", 3: "空组"}
        self.hosts = {
            10: {"hostid": "10", "host": "db-01", "name": "db-01", "status": "0",
                 "groups": [{"groupid": "1", "name": "生产组"}], "interfaces": []},
            11: {"hostid": "11", "host": "app-01", "name": "app-01", "status": "0",
                 "groups": [{"groupid": "1", "name": "生产组"},
                            {"groupid": "2", "name": "数据库组"}], "interfaces": []},
            20: {"hostid": "20", "host": "cache-01", "name": "cache-01", "status": "0",
                 "groups": [{"groupid": "2", "name": "数据库组"}], "interfaces": []},
        }
        self.items = {
            10: [
                {"itemid": "1001", "hostid": "10", "key_": "system.cpu.util[,user]",
                 "name": "CPU 使用率", "lastvalue": "42", "units": "%"},
                {"itemid": "1002", "hostid": "10", "key_": "vm.memory.size[pused]",
                 "name": "内存使用率", "lastvalue": "50", "units": "%"},
            ],
        }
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
        if method == "hostgroup.get":
            return [{"groupid": str(gid), "name": name} for gid, name in self.groups.items()]
        if method == "host.get":
            host_ids = params.get("hostids")
            id_set = {int(x) for x in host_ids} if host_ids is not None else None
            gid_set = {int(x) for x in (params.get("groupids") or [])}
            out = []
            for hid in sorted(self.hosts):
                h = self.hosts[hid]
                if id_set is not None and hid not in id_set:
                    continue
                if gid_set:
                    host_gids = {int(g["groupid"]) for g in h.get("groups", [])}
                    if not (host_gids & gid_set):
                        continue
                out.append(h)
            return out
        if method == "item.get":
            hid = int((params.get("hostids") or [0])[0])
            return list(self.items.get(hid, []))
        return []


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()
    Base.metadata.create_all(engine, tables=[
        InspectionTemplate.__table__, InspectionTask.__table__,
        ScheduleJob.__table__, ReportPlan.__table__, BizChain.__table__,
        BizNode.__table__, AuditLog.__table__,
    ])
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


@pytest.fixture()
def fake_zx(monkeypatch):
    fake = FakeZabbix()
    async def factory(user=None):
        return fake
    monkeypatch.setattr(templates_router, "get_zabbix_client", factory)
    return fake


@pytest.fixture()
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: TokenPayload(
        sub="tester", exp=int(time.time()) + 3600, role="admin")
    yield TestClient(app)
    app.dependency_overrides.clear()


def _payload(name="模板A", **kw):
    data = {
        "name": name,
        "business_group": "测试业务组",
        "description": "",
        "host_group_ids": [1],
        "host_ids": [],
        "checks": [CPU_CHECK],
    }
    data.update(kw)
    return data


def _seed_template(db, name="模板A", **kw):
    fields = dict(
        name=name, description="", host_group_ids=[1], host_group_names=["生产组"],
        host_ids=None, host_names=None, host_count=2, checks=[CPU_CHECK], enabled=True,
    )
    fields.update(kw)
    t = InspectionTemplate(**fields)
    db.add(t)
    db.commit()
    db.refresh(t)
    return t


# ─── 创建 / 更新校验 ────────────────────────────────────

def test_create_template_validates_and_reports_hosts(client, db, fake_zx):
    r = client.post("/api/v1/templates", json=_payload(
        name="  模板A  ", business_group="  测试业务组  ",
        host_group_ids=[1, 1], host_ids=[10, 10]))
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["name"] == "模板A"
    assert t["business_group"] == "测试业务组"
    assert t["host_group_ids"] == [1]
    assert t["host_group_names"] == ["生产组"]
    assert t["host_ids"] == [10]
    assert t["host_names"] == ["db-01"]
    assert t["host_count"] == 1
    assert t["schedule_names"] == []

    # 重复名称
    r = client.post("/api/v1/templates", json=_payload(name="模板A"))
    assert r.status_code == 400 and "已存在" in r.json()["detail"]

    # 不存在的主机组
    r = client.post("/api/v1/templates", json=_payload(name="模板B", host_group_ids=[99]))
    assert r.status_code == 400 and "主机组不存在" in r.json()["detail"]

    # 主机不属于所选主机组
    r = client.post("/api/v1/templates", json=_payload(
        name="模板C", host_group_ids=[2], host_ids=[10]))
    assert r.status_code == 400 and "不属于所选主机组" in r.json()["detail"]

    # host_ids=[] 回查组内实际主机数
    r = client.post("/api/v1/templates", json=_payload(name="模板D", host_ids=[]))
    assert r.status_code == 201
    assert r.json()["host_ids"] is None
    assert r.json()["host_count"] == 2

    # 空主机组被 schema 拒绝
    r = client.post("/api/v1/templates", json=_payload(name="模板E", host_group_ids=[]))
    assert r.status_code == 422

    actions = {row.action for row in db.query(AuditLog).all()}
    assert "template_create" in actions


def test_template_payload_threshold_and_weight_validation(client, fake_zx):
    r = client.post("/api/v1/templates", json=_payload(business_group="   "))
    assert r.status_code == 422

    bad_op = [dict(CPU_CHECK, warning={"operator": "around", "value": 80})]
    r = client.post("/api/v1/templates", json=_payload(name="坏运算符", checks=bad_op))
    assert r.status_code == 422

    bad_val = [dict(CPU_CHECK, warning={"operator": "gt", "value": "80"})]
    r = client.post("/api/v1/templates", json=_payload(name="坏阈值", checks=bad_val))
    assert r.status_code == 422

    bad_total = {"dimensions": {
        "infra": {"weight": 50}, "service": {"weight": 40}, "capacity": {"weight": 20}}}
    r = client.post("/api/v1/templates", json=_payload(name="坏权重", weight_config=bad_total))
    assert r.status_code == 422

    bad_negative = {"dimensions": {
        "infra": {"weight": -10}, "service": {"weight": 90}, "capacity": {"weight": 20}}}
    r = client.post("/api/v1/templates", json=_payload(
        name="负权重", weight_config=bad_negative))
    assert r.status_code == 422

    bad_dims = {"dimensions": {"infra": {"weight": 100}, "service": {"weight": 0}}}
    r = client.post("/api/v1/templates", json=_payload(name="缺维度", weight_config=bad_dims))
    assert r.status_code == 422


@pytest.mark.parametrize("field", ["name", "business_group", "host_group_ids", "checks", "enabled"])
def test_update_rejects_explicit_null(client, fake_zx, field):
    client.post("/api/v1/templates", json=_payload(name="模板A"))
    r = client.put("/api/v1/templates/1", json={field: None})
    assert r.status_code == 422


def test_update_rejects_duplicate_name_and_bad_group_list(client, fake_zx):
    client.post("/api/v1/templates", json=_payload(name="模板A"))
    client.post("/api/v1/templates", json=_payload(name="模板B"))
    r = client.put("/api/v1/templates/1", json={"name": "模板B"})
    assert r.status_code == 400 and "已存在" in r.json()["detail"]
    r = client.put("/api/v1/templates/1", json={"host_group_ids": []})
    assert r.status_code == 422
    r = client.put("/api/v1/templates/1", json={"business_group": "  核心业务  "})
    assert r.status_code == 200 and r.json()["business_group"] == "核心业务"
    r = client.put("/api/v1/templates/1", json={"business_group": "   "})
    assert r.status_code == 422


def test_update_template_recalculates_group_and_hosts(client, db, fake_zx):
    t = _seed_template(db, name="模板A", host_group_ids=[1], host_ids=[10, 11],
                       host_names=["db-01", "app-01"], host_count=2)

    # 仅改主机组：保留新组内旧主机（host 11）
    r = client.put(f"/api/v1/templates/{t.id}", json={"host_group_ids": [2]})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["host_group_ids"] == [2]
    assert out["host_group_names"] == ["数据库组"]
    assert out["host_ids"] == [11]
    assert out["host_names"] == ["app-01"]
    assert out["host_count"] == 1

    # 显式主机不属于所选组
    r = client.put(f"/api/v1/templates/{t.id}", json={
        "host_group_ids": [2], "host_ids": [10]})
    assert r.status_code == 400 and "不属于所选主机组" in r.json()["detail"]

    # 显式 host_ids=[] 回退全组语义并回查实际主机数（组2：11/20）
    r = client.put(f"/api/v1/templates/{t.id}", json={
        "host_group_ids": [2], "host_ids": []})
    assert r.status_code == 200
    assert r.json()["host_ids"] is None
    assert r.json()["host_count"] == 2

    # 显式主机去重并回填主机名
    r = client.put(f"/api/v1/templates/{t.id}", json={"host_ids": [20, 11, 20]})
    assert r.status_code == 200
    assert r.json()["host_ids"] == [20, 11]
    assert r.json()["host_names"] == ["cache-01", "app-01"]
    assert r.json()["host_count"] == 2

    # 旧主机集合与新组无交集 → 回落全组（组1：10/11）
    r = client.put(f"/api/v1/templates/{t.id}", json={
        "host_group_ids": [1], "host_ids": [20]})
    assert r.status_code == 400
    r = client.put(f"/api/v1/templates/{t.id}", json={"host_group_ids": [1]})
    assert r.status_code == 200
    assert r.json()["host_ids"] == [11]  # 仍与新组交集 11
    # 手工把 host_ids 改为仅 20 后再换组，回落全组
    t.host_ids = [20]
    db.commit()
    r = client.put(f"/api/v1/templates/{t.id}", json={"host_group_ids": [1]})
    assert r.status_code == 200
    assert r.json()["host_ids"] is None
    assert r.json()["host_count"] == 2


# ─── 列表/计划名 ────────────────────────────────────────

def _mk_plan(db, name, target_type="templates", template_ids=None):
    p = ReportPlan(name=name, description="", target_type=target_type,
                   template_ids=template_ids or [], periods=[],
                   notify_method="", notify_target="", enabled=True)
    db.add(p)
    db.commit()
    return p


def test_schedule_names_skip_stale_and_detail_matches_list(client, db):
    t = _seed_template(db)
    p1 = _mk_plan(db, "计划一", template_ids=[t.id])
    p2 = _mk_plan(db, "计划二", template_ids=[])
    p3 = _mk_plan(db, "链计划", target_type="chain")
    db.add_all([
        ScheduleJob(name="每日计划", template_id=t.id, plan_id=p1.id, enabled=True),
        ScheduleJob(name="已移除残留", template_id=t.id, plan_id=p2.id, enabled=False),
        ScheduleJob(name="链计划任务", template_id=t.id, plan_id=p3.id, enabled=False),
        ScheduleJob(name="无效计划任务", template_id=t.id, plan_id=9999, enabled=False),
        ScheduleJob(name="手工任务", template_id=t.id, plan_id=None, enabled=False),
    ])
    db.commit()

    listed = client.get("/api/v1/templates").json()
    detail = client.get(f"/api/v1/templates/{t.id}").json()
    assert sorted(listed[0]["schedule_names"]) == ["手工任务", "每日计划"]
    assert detail["schedule_names"] == listed[0]["schedule_names"]


# ─── 删除引用规则 ────────────────────────────────────────

def test_delete_template_reference_rules_and_history(client, db):
    t = _seed_template(db)
    job = ScheduleJob(name="启用任务", template_id=t.id, enabled=True)
    db.add(job)
    db.commit()
    r = client.delete(f"/api/v1/templates/{t.id}")
    assert r.status_code == 400 and "调度任务" in r.json()["detail"]

    job.enabled = False
    db.commit()
    plan = _mk_plan(db, "关联计划", template_ids=[t.id])
    r = client.delete(f"/api/v1/templates/{t.id}")
    assert r.status_code == 400 and "巡检计划" in r.json()["detail"]

    db.delete(plan)
    db.commit()
    chain = BizChain(name="业务链", root_node_ids=[])
    db.add(chain)
    db.commit()
    node = BizNode(chain_id=chain.id, name="业务节点", host_id=10, host_name="host10",
                   metrics=[{"itemid": "1001", "key_": "system.cpu.util",
                             "name": "CPU 使用率", "unit": "%"}],
                   triggers=[{"triggerid": "9001", "description": "CPU 过高",
                              "priority": 4, "itemids": ["1001"]}])
    db.add(node)
    history = InspectionTask(template_id=t.id, template_name=t.name, status=TaskStatus.COMPLETED)
    db.add(history)
    db.commit()
    # 业务节点已与巡检模板解耦：存在统一节点不阻止模板删除
    r = client.delete(f"/api/v1/templates/{t.id}")
    assert r.status_code == 200, r.text
    assert "历史 1 条" in r.json()["message"]
    db.refresh(job)
    assert job.template_id is None  # 禁用任务摘除引用但保留行
    assert db.query(InspectionTask).filter(InspectionTask.id == history.id).first() is not None
    assert db.query(InspectionTemplate).filter(InspectionTemplate.id == t.id).first() is None
    assert db.query(AuditLog).filter(AuditLog.action == "template_delete").first() is not None


# ─── 预览主机约束 ────────────────────────────────────────

def test_preview_match_host_and_group_constraints(client, fake_zx):
    base = {"check_type": "cpu_usage", "item_key": "system.cpu.util[,user]"}
    r = client.get("/api/v1/templates/preview-match", params=base)
    assert r.status_code == 400 and "请指定样例主机或主机组" in r.json()["detail"]

    r = client.get("/api/v1/templates/preview-match", params={
        **base, "host_id": 10, "host_group_ids": "2"})
    assert r.status_code == 400 and "不属于所选主机组" in r.json()["detail"]

    r = client.get("/api/v1/templates/preview-match", params={
        **base, "host_id": 999, "host_group_ids": "1"})
    assert r.status_code == 400

    r = client.get("/api/v1/templates/preview-match", params={
        **base, "host_id": 10, "host_group_ids": "1"})
    assert r.status_code == 200
    out = r.json()
    assert out["host_id"] == 10 and len(out["items"]) == 1
    assert out["items"][0]["normalized_value"] == 42.0

    # 未指定样例主机时取所选组第一台主机
    r = client.get("/api/v1/templates/preview-match", params={
        **base, "host_group_ids": "1"})
    assert r.status_code == 200 and r.json()["host_id"] == 10


# ─── 预览通知发送限制 ────────────────────────────────────

def test_test_send_rejects_non_preview_task(client, db):
    task = InspectionTask(template_id=None, template_name="手工巡检",
                          trigger_type="manual", status=TaskStatus.COMPLETED)
    db.add(task)
    db.commit()
    r = client.post(f"/api/v1/inspections/tasks/{task.id}/test-send", json={
        "channel": "email", "to_addr": "ops@example.com"})
    assert r.status_code == 400
    assert "仅巡检预览任务" in r.json()["detail"]
