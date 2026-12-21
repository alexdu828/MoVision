"""手动重试发送计划报告（send_failed）接口回归测试。"""

import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.models import AuditLog, DigestReport, ReportPlan
from app.routers.periodic_reports import resend_digest
from app.services import plan_report_service as prs


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine, tables=[
        DigestReport.__table__, ReportPlan.__table__, AuditLog.__table__,
    ])
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


def _plan(db, **kw):
    base = dict(
        name="核心日报",
        template_ids=[1],
        periods=[{"type": "daily", "send_time": "18:30", "days": []}],
        exec_lead_minutes=60,
        enabled=True,
        notify_method="email",
        notify_target="ops@x.com",
    )
    base.update(kw)
    p = ReportPlan(**base)
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


def _digest(db, plan, *, status="send_failed", plan_id=None):
    now = datetime(2026, 9, 14, 18, 30)
    d = DigestReport(
        period_type="daily",
        plan_id=plan.id if plan_id is None else plan_id,
        plan_name=plan.name if plan else "历史计划",
        date_start=now,
        date_end=now,
        biz_date=now.date(),
        total_reports=1,
        status=status,
        notify_snapshot=[],
    )
    db.add(d)
    db.commit()
    db.refresh(d)
    return d


def _call_resend(db, digest_id):
    return asyncio.run(resend_digest(
        digest_id, db=db, user=SimpleNamespace(sub="tester"), _r=None,
    ))


def test_manual_resend_success_clears_failed_status(db, monkeypatch):
    plan = _plan(db)
    d = _digest(db, plan)
    seen_targets = []

    async def _email(db_, plan_, digest_, label_):
        seen_targets.append(plan_.notify_target)
        return True

    monkeypatch.setattr(prs, "_send_plan_email", _email)
    res = _call_resend(db, d.id)

    assert res["success"] is True
    assert res["status"] == "success"
    assert res["sent"] == ["email:ops@x.com"]
    assert res["failed"] == []
    assert seen_targets == ["ops@x.com"]
    db.refresh(d)
    assert d.status == "success"
    assert d.notify_snapshot == ["email:ops@x.com"]
    log = db.query(AuditLog).filter(AuditLog.action == "digest_resend").first()
    assert log is not None and log.target == str(d.id)


def test_manual_resend_uses_current_recipient_config(db, monkeypatch):
    plan = _plan(db, notify_target="ops@x.com")
    d = _digest(db, plan)
    plan.notify_target = "new@x.com"
    db.commit()
    seen_targets = []

    async def _email(db_, plan_, digest_, label_):
        seen_targets.append(plan_.notify_target)
        return True

    monkeypatch.setattr(prs, "_send_plan_email", _email)
    res = _call_resend(db, d.id)

    assert res["success"] is True
    assert seen_targets == ["new@x.com"]
    assert res["sent"] == ["email:new@x.com"]


def test_manual_resend_failure_keeps_send_failed(db, monkeypatch):
    plan = _plan(db)
    d = _digest(db, plan)

    async def _email_fail(db_, plan_, digest_, label_):
        return False

    monkeypatch.setattr(prs, "_send_plan_email", _email_fail)
    res = _call_resend(db, d.id)

    assert res["success"] is False
    assert res["status"] == "send_failed"
    assert res["sent"] == []
    assert res["failed"] and res["failed"][0].startswith("email:")
    db.refresh(d)
    assert d.status == "send_failed"
    assert d.notify_snapshot == []


def test_manual_resend_without_channels_reports_reason(db):
    plan = _plan(db, notify_method="", notify_target="")
    d = _digest(db, plan)
    res = _call_resend(db, d.id)
    assert res["success"] is False
    assert res["failed"] == ["未配置通知渠道"]
    db.refresh(d)
    assert d.status == "send_failed"


def test_manual_resend_rejects_invalid_targets(db):
    plan = _plan(db)
    ok = _digest(db, plan, status="success")
    with pytest.raises(HTTPException) as exc:
        _call_resend(db, ok.id)
    assert exc.value.status_code == 400

    global_digest = _digest(db, plan, status="send_failed", plan_id=0)
    with pytest.raises(HTTPException) as exc:
        _call_resend(db, global_digest.id)
    assert exc.value.status_code == 400

    missing_plan = _digest(db, plan, status="send_failed", plan_id=999)
    with pytest.raises(HTTPException) as exc:
        _call_resend(db, missing_plan.id)
    assert exc.value.status_code == 400

    with pytest.raises(HTTPException) as exc:
        _call_resend(db, 99999)
    assert exc.value.status_code == 404
