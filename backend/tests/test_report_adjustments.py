"""需求 2.2–2.7 回归：报告快照/导出、Top5、提示词、计划 Webhook 与测试接口。"""
import asyncio
import io
import json
import time
import zipfile
from datetime import date, datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models.models import (
    AuditLog, BizChain, DigestReport, InspectionTemplate, ReportPlan, SystemSetting,
)
from app.routers.auth import get_current_user
from app.schemas.auth import TokenPayload
from app.services import plan_service
from app.services.ai.digest import _build_prompt
from app.services.host_resource_top import build_host_resource_top, render_host_resource_top_html
from app.services.notify_service import NotifyService
from app.services.plan_report_service import _send_chain_plan_report, _send_plan_report
from app.services.report_export_service import report_json_for


@pytest.fixture()
def db():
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

    Base.metadata.create_all(engine, tables=[
        SystemSetting.__table__, DigestReport.__table__, ReportPlan.__table__,
        InspectionTemplate.__table__, BizChain.__table__, AuditLog.__table__,
    ])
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


def _plan(db, **kw):
    base = dict(
        name="核心日报", target_type="templates", template_ids=[1],
        periods=[{"type": "daily", "send_time": "18:30", "days": []}],
        exec_lead_minutes=60, enabled=True,
        notify_method="wechat", notify_target="",
        wechat_webhook="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=plan",
        dingtalk_webhook="https://oapi.dingtalk.com/robot/send?access_token=plan",
    )
    base.update(kw)
    p = ReportPlan(**base)
    db.add(p)
    db.commit()
    return p


def _digest(db, **kw):
    base = dict(
        period_type="daily", plan_id=0, date_start=datetime(2026, 9, 14),
        date_end=datetime(2026, 9, 15), biz_date=date(2026, 9, 14),
        status="success", total_reports=1, total_hosts=1, total_issues=0,
        overall_avg_score=90.0, trend_json=[], category_json=None,
        ai_overview="", report_html="<html>ok</html>", report_json=None,
    )
    base.update(kw)
    d = DigestReport(**base)
    db.add(d)
    db.commit()
    return d


def test_plan_webhook_masked_preserved_and_cleared(db, client, monkeypatch):
    async def _noop(*a, **k):
        return None

    monkeypatch.setattr(plan_service, "reschedule_plan", _noop)
    monkeypatch.setattr(plan_service, "register_plan_send_job", lambda plan: None)
    monkeypatch.setattr(plan_service, "unregister_plan_send_job", lambda pid: None)
    plan = _plan(db)

    detail = client.get(f"/api/v1/report-plans/{plan.id}")
    assert detail.status_code == 200
    assert detail.json()["wechat_webhook"] == "******"
    assert detail.json()["dingtalk_webhook"] == "******"

    # 占位符不覆盖已存目标；显式空串才清空。
    resp = client.put(f"/api/v1/report-plans/{plan.id}", json={
        "wechat_webhook": "******", "dingtalk_webhook": ""})
    assert resp.status_code == 200
    db.refresh(plan)
    assert plan.wechat_webhook.endswith("key=plan")
    assert plan.dingtalk_webhook == ""


def test_plan_send_uses_plan_webhooks_and_exec_failure_alert(db, monkeypatch):
    calls = []

    async def _wechat(self, title, content, webhook=""):
        calls.append(("wechat", webhook))
        return True

    async def _dingtalk(self, title, content, webhook=""):
        calls.append(("dingtalk", webhook))
        return True

    monkeypatch.setattr(NotifyService, "send_wechat", _wechat)
    monkeypatch.setattr(NotifyService, "send_dingtalk", _dingtalk)
    plan = _plan(db)
    notify = NotifyService()

    results = asyncio.run(notify.send_exec_failure(plan, "job", "boom"))
    assert results == {"wechat": True}
    assert calls == [("wechat", plan.wechat_webhook)]

    calls.clear()
    results = asyncio.run(notify.send_delivery_failure(
        "失败", "内容", ["wechat", "dingtalk"],
        wechat_webhook=plan.wechat_webhook, dingtalk_webhook=plan.dingtalk_webhook))
    assert results == {"wechat": True, "dingtalk": True}
    assert calls == [("wechat", plan.wechat_webhook), ("dingtalk", plan.dingtalk_webhook)]


def test_plan_report_send_paths_use_plan_webhooks(db, monkeypatch):
    calls = []

    async def _wechat(self, title, content, webhook=""):
        calls.append(("wechat", webhook))
        return True

    async def _dingtalk(self, title, content, webhook=""):
        calls.append(("dingtalk", webhook))
        return True

    monkeypatch.setattr(NotifyService, "send_wechat", _wechat)
    monkeypatch.setattr(NotifyService, "send_dingtalk", _dingtalk)
    plan = _plan(db, notify_method="wechat,dingtalk")
    digest = _digest(db, plan_id=plan.id)

    snap = {"totals": {"avg_score": 90.0, "covered": 1, "template_count": 1,
                       "total_hosts": 1, "total_issues": 0}, "missing": []}
    sent, failed = asyncio.run(_send_plan_report(db, plan, digest, snap))
    assert sent == ["wechat:ok", "dingtalk:ok"] and failed == []
    assert calls == [("wechat", plan.wechat_webhook), ("dingtalk", plan.dingtalk_webhook)]

    calls.clear()
    data = {
        "status": {"status": "healthy", "score": 90},
        "totals": {"node_count": 1, "total_hosts": 1, "total_issues": 0},
        "node_rows": [], "chain": SimpleNamespace(name="核心链"),
        "task": None, "impact": [],
    }
    sent, failed = asyncio.run(_send_chain_plan_report(db, plan, digest, data))
    assert sent == ["wechat:ok", "dingtalk:ok"] and failed == []
    assert calls == [("wechat", plan.wechat_webhook), ("dingtalk", plan.dingtalk_webhook)]


def test_report_json_prefers_snapshot_and_legacy_compatible(db):
    plan = _plan(db, target_type="templates")
    snapshot = {"version": 1, "scope": "plan", "report": {"status": "send_failed"},
                "totals": {"run_count": 2}}
    d = _digest(db, plan_id=plan.id, report_json=snapshot, status="send_failed")
    data = report_json_for(d, plan)
    assert data["totals"] == {"run_count": 2}
    assert data["report"]["status"] == "send_failed"
    assert "legacy" not in data

    legacy = _digest(db, plan_id=plan.id, biz_date=date(2026, 9, 15),
                     report_json=None, trend_json=[{"date": "09-14"}])
    data = report_json_for(legacy, plan)
    assert data["legacy"] is True
    assert data["scope"] == "plan"
    assert data["trend"] == [{"date": "09-14"}]


def test_batch_export_zip_and_export_json_endpoint(db, client):
    d1 = _digest(db, report_json={"version": 1, "scope": "global", "trend": [1]},
                 report_html="<html>one</html>")
    d2 = _digest(db, biz_date=date(2026, 9, 15), report_json=None, report_html="")
    resp = client.get(f"/api/v1/digests/batch-export?ids={d1.id},{d2.id}&format=both")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/zip")
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        names = set(zf.namelist())
        assert len([n for n in names if n.endswith(".json")]) == 2
        assert len([n for n in names if n.endswith(".html")]) == 1
        json_names = [n for n in names if n.endswith(".json")]
        payloads = [json.loads(zf.read(n)) for n in json_names]
        assert any(p.get("legacy") is True for p in payloads)
        assert any(p.get("trend") == [1] for p in payloads)

    single = client.get(f"/api/v1/digests/{d1.id}/export-json")
    assert single.status_code == 200
    assert json.loads(single.content)["trend"] == [1]


def test_host_resource_top_aggregates_and_sorts():
    results = [
        {"host_id": 1, "host_name": "web-01", "check_type": "cpu_usage",
         "raw_value": 40, "unit": "%", "instance": "cpu0"},
        {"host_id": 1, "host_name": "web-01", "check_type": "cpu_usage",
         "raw_value": 91, "unit": "%", "instance": "cpu1"},
        {"host_id": 2, "host_name": "web-02", "check_type": "cpu_usage",
         "raw_value": 70, "unit": "%"},
        {"host_id": 1, "host_name": "web-01", "check_type": "memory_available",
         "raw_value": 2048, "unit": "MB"},
        {"host_id": 2, "host_name": "web-02", "check_type": "memory_available",
         "raw_value": 512, "unit": "MB"},
    ]
    top = build_host_resource_top(results, limit=5)
    cpu = next(g for g in top if g["check_type"] == "cpu_usage")
    assert cpu["items"][0]["host_name"] == "web-01"
    assert cpu["items"][0]["value"] == 91.0 and cpu["items"][0]["samples"] == 2
    mem = next(g for g in top if g["check_type"] == "memory_available")
    assert [i["host_name"] for i in mem["items"]] == ["web-02", "web-01"]
    html = render_host_resource_top_html(top)
    assert "CPU 使用率" in html and "可用内存" in html


def test_prompt_defaults_and_legacy_fallback(db):
    db.add(SystemSetting(key="ai_prompt_digest_trend", value="旧全局 {period_label} {score_boundary_text} {digest_input}"))
    db.commit()
    prompt = _build_prompt(db, "ai_prompt_digest_global_weekly", "DEFAULT", {"x": 1}, "周报")
    assert prompt.startswith("旧全局 周报")
    assert "80" in prompt and "60" in prompt and '"x": 1' in prompt

    db.add(SystemSetting(key="ai_prompt_digest_global_weekly", value="新全局 {period_label}"))
    db.commit()
    assert _build_prompt(db, "ai_prompt_digest_global_weekly", "DEFAULT", {"x": 1}, "周报") == "新全局 周报"


def test_test_notify_validation_masking_and_responses(db, client, monkeypatch):
    db.add(SystemSetting(key="wechat_webhook",
                         value="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=global"))
    db.commit()

    bad = client.post("/api/v1/settings/test-notify",
                      json={"channel": "wechat", "webhook": "https://evil.example/x"})
    assert bad.json()["success"] is False

    posted = []

    class _Resp:
        status_code = 200

        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

    class _Client:
        payload = {"errcode": 0}
        error = None

        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None):
            posted.append((url, json))
            if self.error:
                raise self.error
            return _Resp(self.payload)

    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    ok = client.post("/api/v1/settings/test-notify",
                     json={"channel": "wechat", "webhook": "******"})
    assert ok.json()["success"] is True
    assert posted[0][0].endswith("key=global")

    _Client.payload = {"errcode": 93000, "errmsg": "invalid webhook"}
    fail = client.post("/api/v1/settings/test-notify",
                       json={"channel": "wechat", "webhook": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=bad"})
    assert fail.json()["success"] is False and "invalid webhook" in fail.json()["message"]

    _Client.payload = {"errcode": 0}
    _Client.error = httpx.TimeoutException("slow")
    timeout = client.post("/api/v1/settings/test-notify",
                          json={"channel": "wechat", "webhook": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=bad"})
    assert timeout.json()["success"] is False and "超时" in timeout.json()["message"]


def test_test_notify_requires_admin(client):
    app.dependency_overrides[get_current_user] = lambda: TokenPayload(
        sub="viewer", exp=int(time.time()) + 3600, role="viewer")
    resp = client.post("/api/v1/settings/test-notify",
                       json={"channel": "wechat", "webhook": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=x"})
    assert resp.status_code == 403
