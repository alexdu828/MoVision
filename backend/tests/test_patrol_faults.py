"""巡检故障单生命周期、处置与已处理历史分页测试。"""
import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.database import Base
from app.models.models import (
    InspectionResult, PatrolFaultCase, PatrolFaultLog, Severity,
    ZabbixRecoveryEvent, ZabbixSyncState,
)
from app.routers import faults as faults_router
from app.services import patrol_fault_service as svc
from app.services import zabbix_recovery_service as zsvc


def _session():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _result(sev, checked=None, host_id=1, host="web-01", check="CPU",
            item_key="system.cpu.util", instance="", val="95", unit="%"):
    return SimpleNamespace(
        id=1, host_id=host_id, host_name=host, check_name=check,
        item_key=item_key, instance=instance, severity=sev,
        current_value=val, unit=unit, checked_at=checked or datetime.now(),
    )


def test_sync_results_create_dispose_and_close():
    db = _session()
    try:
        t0 = datetime.now() - timedelta(hours=2)
        svc.sync_results(db, [_result(Severity.WARNING, t0)])
        db.commit()
        case = db.query(PatrolFaultCase).one()
        assert case.status == "pending"
        assert case.source_key == "1:system.cpu.util:"

        payload = {
            "source_key": case.source_key, "title": case.title,
            "host_id": 1, "host_name": "web-01", "check_name": "CPU",
            "item_key": "system.cpu.util", "severity": "warning",
            "action": "清理缓存并观察", "root_cause": "缓存未回收", "completed": True,
        }
        svc.dispose_case(db, payload, "op1")
        db.commit()
        case = db.query(PatrolFaultCase).one()
        assert case.status == "pending_recovery"
        assert case.action == "清理缓存并观察"

        t1 = datetime.now()
        svc.sync_results(db, [_result(Severity.HEALTHY, t1)])
        db.commit()
        case = db.query(PatrolFaultCase).one()
        assert case.status == "handled"
        assert case.recovered_at == t1
        assert case.closed_at == t1
        assert db.query(PatrolFaultLog).count() >= 3
    finally:
        db.close()


def test_sync_results_auto_recovered_unhandled_and_recurrence_link():
    db = _session()
    try:
        t0 = datetime.now() - timedelta(hours=3)
        svc.sync_results(db, [_result(Severity.ERROR, t0)])
        db.commit()
        first = db.query(PatrolFaultCase).one()

        t1 = datetime.now() - timedelta(hours=2)
        svc.sync_results(db, [_result(Severity.HEALTHY, t1)])
        db.commit()
        first = db.query(PatrolFaultCase).one()
        assert first.status == "recovered_unhandled"
        assert first.closed_at == t1

        # 补录处置：状态转 handled，恢复/结单时间保持不变
        svc.update_case(db, first, {"action": "补录措施", "root_cause": "未知"}, "op2")
        db.commit()
        first = db.query(PatrolFaultCase).one()
        assert first.status == "handled"
        assert first.closed_at == t1

        t2 = datetime.now()
        svc.sync_results(db, [_result(Severity.CRITICAL, t2)])
        db.commit()
        cases = db.query(PatrolFaultCase).order_by(PatrolFaultCase.id).all()
        assert len(cases) == 2
        assert cases[1].prev_case_id == cases[0].id
        assert cases[1].status == "pending"
    finally:
        db.close()


def test_sync_results_ignores_healthy_without_active_case():
    db = _session()
    try:
        svc.sync_results(db, [_result(Severity.HEALTHY, datetime.now())])
        db.commit()
        assert db.query(PatrolFaultCase).count() == 0
    finally:
        db.close()


def test_dismiss_requires_reason_and_admin_service():
    db = _session()
    try:
        svc.sync_results(db, [_result(Severity.WARNING, datetime.now())])
        db.commit()
        case = db.query(PatrolFaultCase).one()
        svc.dismiss_case(db, case, "误报", "admin")
        db.commit()
        case = db.query(PatrolFaultCase).one()
        assert case.status == "dismissed"
        assert case.closed_at is not None
        try:
            svc.dismiss_case(db, case, "again", "admin")
            assert False, "已结单不能再次忽略"
        except ValueError:
            pass
    finally:
        db.close()


class _FakeSyncClient:
    def __init__(self, recoveries, problems, triggers, hosts, fail=None):
        self.recoveries = recoveries
        self.problems = problems
        self.triggers = triggers
        self.hosts = hosts
        self.fail = fail
        self.calls = []
        self._client = SimpleNamespace(aclose=self._aclose)

    async def _aclose(self):
        pass

    async def call(self, method, params):
        self.calls.append((method, params))
        if self.fail:
            raise RuntimeError(self.fail)
        if method == "event.get":
            return self.recoveries if str(params.get("value")) == "0" else self.problems
        if method == "trigger.get":
            return self.triggers
        if method == "host.get":
            return self.hosts
        return []


def test_zabbix_recovery_sync_persists_and_dedupes():
    db = _session()
    try:
        now = int(datetime.now().timestamp())
        rec = [
            {"eventid": "R1", "objectid": "T1", "clock": str(now - 100), "name": "CPU 高"},
            {"eventid": "R2", "objectid": "T1", "clock": str(now - 3600), "name": "CPU 高"},
        ]
        problems = [
            {"eventid": "P1", "objectid": "T1", "clock": str(now - 600), "name": "CPU 高",
             "severity": "4", "acknowledged": "1", "r_eventid": "R1"},
            {"eventid": "P2", "objectid": "T1", "clock": str(now - 7200), "name": "CPU 高",
             "severity": "3", "acknowledged": "0", "r_eventid": "R2"},
        ]
        triggers = [{"triggerid": "T1", "hosts": [{"hostid": "100", "name": "web-01", "status": "0"}]}]
        hosts = [{"hostid": "100", "hostgroups": [{"groupid": "5", "name": "核心"}]}]
        fake = _FakeSyncClient(rec, problems, triggers, hosts)
        res = asyncio.run(zsvc.sync_recovery_history(db, client=fake, now_ts=now))
        assert res["synced"] is True
        rows = db.query(ZabbixRecoveryEvent).order_by(ZabbixRecoveryEvent.recovery_eventid).all()
        assert len(rows) == 2
        r1 = next(r for r in rows if r.recovery_eventid == "R1")
        assert r1.problem_eventid == "P1"
        assert r1.duration_seconds == 500
        assert r1.severity == 4
        assert r1.acknowledged is True
        assert r1.hosts == [{"hostid": "100", "name": "web-01"}]
        assert r1.host_group_ids == ["5"]
        state = db.get(ZabbixSyncState, 1)
        assert state.backfill_done is True and state.cursor_clock == now

        # 再同步一次（重叠窗口）不产生重复
        res2 = asyncio.run(zsvc.sync_recovery_history(db, client=fake, now_ts=now + 60))
        assert res2["synced"] is True
        assert db.query(ZabbixRecoveryEvent).count() == 2
    finally:
        db.close()


def test_zabbix_recovery_sync_failure_keeps_cursor():
    db = _session()
    try:
        now = int(datetime.now().timestamp())
        state = ZabbixSyncState(id=1, cursor_clock=now - 1000, backfill_done=True, status="idle")
        db.add(state)
        db.commit()
        fake = _FakeSyncClient([], [], [], [], fail="zabbix down")
        try:
            asyncio.run(zsvc.sync_recovery_history(db, client=fake, now_ts=now))
            assert False, "应抛错"
        except RuntimeError:
            pass
        db.expire_all()
        state = db.get(ZabbixSyncState, 1)
        assert state.status == "error"
        assert state.cursor_clock == now - 1000
        assert "zabbix down" in state.last_error
    finally:
        db.close()


def _epoch(dt):
    return int(dt.replace(tzinfo=ZoneInfo(settings.APP_TIMEZONE)).timestamp())


def test_resolved_query_merges_paginates_and_filters():
    db = _session()
    try:
        now = datetime.now()
        c1 = PatrolFaultCase(
            source_key="1:cpu:", host_id=1, host_name="web-01", check_name="CPU",
            title="web-01 — CPU：95%", severity="error", status="handled",
            first_seen_at=now - timedelta(hours=2), last_seen_at=now - timedelta(hours=1),
            recovered_at=now - timedelta(hours=1), closed_at=now - timedelta(hours=1),
            owner="op1", action="扩容", close_reason="auto_handled",
        )
        c2 = PatrolFaultCase(
            source_key="2:disk:", host_id=2, host_name="db-01", check_name="磁盘",
            title="db-01 — 磁盘：92%", severity="warning", status="recovered_unhandled",
            first_seen_at=now - timedelta(hours=5), last_seen_at=now - timedelta(hours=4),
            recovered_at=now - timedelta(hours=4), closed_at=now - timedelta(hours=4),
        )
        c3 = PatrolFaultCase(
            source_key="3:mem:", host_id=3, host_name="x", check_name="内存",
            title="忽略项", severity="warning", status="dismissed",
            first_seen_at=now, last_seen_at=now, closed_at=now,
        )
        db.add_all([c1, c2, c3])
        db.add_all([
            ZabbixRecoveryEvent(
                recovery_eventid="R1", problem_eventid="P1", triggerid="T1",
                name="磁盘空间不足", severity=3,
                problem_clock=int(now.timestamp()) - 7200,
                recovery_clock=int(now.timestamp()) - 3600,
                duration_seconds=3600, acknowledged=True,
                hosts=[{"hostid": "10", "name": "zbx-01"}], host_group_ids=["5"],
            ),
            ZabbixRecoveryEvent(
                recovery_eventid="R2", problem_eventid="P2", triggerid="T2",
                name="网络不可达", severity=4,
                problem_clock=int(now.timestamp()) - 5000,
                recovery_clock=int(now.timestamp()) - 2000,
                duration_seconds=3000, acknowledged=False,
                hosts=[{"hostid": "11", "name": "zbx-02"}], host_group_ids=["9"],
            ),
        ])
        db.commit()

        res = faults_router.get_resolved_faults(
            days=7, page=1, page_size=2, source="all", keyword="", level="all",
            host_group_ids=None, include_dismissed=False, db=db,
            user=SimpleNamespace(role="viewer"),
        )
        assert res["total"] == 4  # c1+c2+R1+R2，不包含 dismissed
        assert len(res["items"]) == 2
        assert res["page_size"] == 2
        # 第 2 页余下 2 条
        res2 = faults_router.get_resolved_faults(
            days=7, page=2, page_size=2, source="all", keyword="", level="all",
            host_group_ids=None, include_dismissed=False, db=db,
            user=SimpleNamespace(role="viewer"),
        )
        assert len(res2["items"]) == 2
        keys = {i["key"] for i in res["items"]} | {i["key"] for i in res2["items"]}
        assert len(keys) == 4

        # 来源筛选
        only_patrol = faults_router.get_resolved_faults(
            days=7, page=1, page_size=50, source="patrol", keyword="", level="all",
            host_group_ids=None, include_dismissed=False, db=db,
            user=SimpleNamespace(role="viewer"),
        )
        assert only_patrol["total"] == 2
        assert all(i["source"] == "patrol" for i in only_patrol["items"])

        # 主机组过滤仅作用于 Zabbix
        grp = faults_router.get_resolved_faults(
            days=7, page=1, page_size=50, source="all", keyword="", level="all",
            host_group_ids="5", include_dismissed=False, db=db,
            user=SimpleNamespace(role="viewer"),
        )
        z_items = [i for i in grp["items"] if i["source"] == "zabbix"]
        assert [i["recovery_eventid"] for i in z_items] == ["R1"]

        # 关键词 + 级别
        kw = faults_router.get_resolved_faults(
            days=7, page=1, page_size=50, source="all", keyword="CPU", level="all",
            host_group_ids=None, include_dismissed=False, db=db,
            user=SimpleNamespace(role="viewer"),
        )
        assert kw["total"] == 1 and kw["items"][0]["case_id"] == c1.id
        crit = faults_router.get_resolved_faults(
            days=7, page=1, page_size=50, source="zabbix", keyword="", level="crit",
            host_group_ids=None, include_dismissed=False, db=db,
            user=SimpleNamespace(role="viewer"),
        )
        assert crit["total"] == 1 and crit["items"][0]["recovery_eventid"] == "R2"
        assert grp["stats"]["total"] == 4
        assert grp["stats"]["mttr_seconds"] is not None
    finally:
        db.close()


def test_dispose_api_endpoint_upserts_case():
    db = _session()
    try:
        payload = faults_router.DispositionPayload(
            source_key="1:system.cpu.util:", title="web-01 — CPU：95%",
            host_id=1, host_name="web-01", check_name="CPU",
            item_key="system.cpu.util", severity="warning", action="重启服务",
        )
        res = faults_router.create_or_update_case(payload, db=db, user=SimpleNamespace(sub="op1", role="operator"))
        assert res["status"] == "disposing"
        assert res["owner"] == "op1"
        res2 = faults_router.create_or_update_case(
            payload.model_copy(update={"action": "重启服务并观察", "completed": True}),
            db=db, user=SimpleNamespace(sub="op2", role="operator"),
        )
        assert res2["id"] == res["id"]
        assert res2["status"] == "pending_recovery"
        assert len(res2["logs"]) >= 2
    finally:
        db.close()


def test_batch_dispose_endpoint_applies_shared_fields():
    db = _session()
    try:
        items = [
            faults_router.BatchCaseItem(
                source_key="1:cpu:", title="web-01 — CPU：95%",
                host_id=1, host_name="web-01", check_name="CPU",
                item_key="cpu", severity="warning",
            ),
            faults_router.BatchCaseItem(
                source_key="2:cpu:", title="web-02 — CPU：96%",
                host_id=2, host_name="web-02", check_name="CPU",
                item_key="cpu", severity="error",
            ),
        ]
        payload = faults_router.BatchDispositionPayload(
            items=items, root_cause="CPU 负载高", action="扩容并观察", verify_note="观察 10 分钟", completed=True,
        )
        res = faults_router.batch_dispose_cases(payload, db=db, user=SimpleNamespace(sub="op1", role="operator"))
        assert res["saved"] == 2
        cases = db.query(PatrolFaultCase).order_by(PatrolFaultCase.id).all()
        assert len(cases) == 2
        assert all(c.status == "pending_recovery" for c in cases)
        assert all(c.action == "扩容并观察" for c in cases)
        assert all(c.owner == "op1" for c in cases)

        # 再次批量登记同一批 source_key → 更新原故障单，不新增
        payload2 = faults_router.BatchDispositionPayload(
            items=items, action="调整阈值", completed=False,
        )
        res2 = faults_router.batch_dispose_cases(payload2, db=db, user=SimpleNamespace(sub="op2", role="operator"))
        assert res2["saved"] == 2
        cases = db.query(PatrolFaultCase).all()
        assert len(cases) == 2
        assert all(c.status == "disposing" for c in cases)
        assert all(c.action == "调整阈值" for c in cases)
    finally:
        db.close()


def test_batch_dispose_rolls_back_on_invalid_item():
    db = _session()
    try:
        items = [
            faults_router.BatchCaseItem(source_key="1:cpu:", title="a", check_name="CPU"),
            faults_router.BatchCaseItem(source_key="2:cpu:", title="b", check_name="CPU"),
        ]
        payload = faults_router.BatchDispositionPayload(items=items, action="   ")
        from fastapi import HTTPException
        try:
            faults_router.batch_dispose_cases(payload, db=db, user=SimpleNamespace(sub="op1", role="operator"))
            assert False, "纯空白措施应失败"
        except HTTPException as e:
            assert e.status_code == 400
        db.rollback()
        assert db.query(PatrolFaultCase).count() == 0
    finally:
        db.close()
