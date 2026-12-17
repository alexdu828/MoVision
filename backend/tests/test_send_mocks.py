"""v1.9.1 评审补充：SMTP 发送成功路径 mock 测试 + generate 路由 400。"""

import asyncio
from datetime import datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.models import (
    DigestReport, ReportPlan, SystemSetting,
)
from app.services import digest_service as ds
from app.services.plan_report_service import _send_plan_email


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine, tables=[
        DigestReport.__table__, ReportPlan.__table__, SystemSetting.__table__,
    ])
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


def _seed_smtp(db):
    for k, v in {
        "smtp_host": "smtp.test.local", "smtp_port": "587", "smtp_user": "u@test.local",
        "smtp_password": "pw", "smtp_from": "patrol@test.local",
    }.items():
        db.add(SystemSetting(key=k, value=v))
    db.commit()


def _digest_row(db, plan_id=0):
    now = datetime(2026, 9, 14, 10, 0)
    d = DigestReport(
        period_type="weekly", plan_id=plan_id, date_start=now, date_end=now,
        biz_date=now.date(), total_reports=5, status="success",
    )
    d.report_html = "<html><body>test</body></html>"
    db.add(d)
    db.commit()
    db.refresh(d)
    return d


class _FakeSMTP:
    """记录式假 SMTP：465 用 SMTP_SSL 构造，其余用 SMTP 构造并调用 starttls。"""

    instances = []

    def __init__(self, host, port, timeout=30, context=None, *, ssl=False):
        self.host, self.port, self.ssl, self.context = host, port, ssl, context
        self.sent = []
        _FakeSMTP.instances.append(self)

    @classmethod
    def _reset(cls):
        cls.instances = []

    def starttls(self, context=None):
        self.tls = True
        self.context = context

    def login(self, user, password):
        self.login_args = (user, password)

    def sendmail(self, frm, to_list, msg):
        self.sent.append((frm, to_list, msg))
        return {}

    def quit(self):
        pass




def _parse_mail(raw: str):
    """解析 MIME 邮件文本，返回 (subject, to_header, html_body)。"""
    from email import policy
    from email.parser import BytesParser
    m = BytesParser(policy=policy.default).parsebytes(raw.encode("utf-8"))
    body = ""
    part = m.get_body(preferencelist=("html", "plain"))
    if part is not None:
        body = part.get_content() or ""
    return (str(m.get("Subject", "")), str(m.get("To", "")), body)


def test_digest_email_success_path(db, monkeypatch):
    """周报邮件成功路径：主题含周期、正文为内联后 HTML、收件人解析正确。"""
    from app.services import mailer as mod
    monkeypatch.setattr(mod.smtplib, "SMTP_SSL", lambda *a, **k: _FakeSMTP(*a, **k, ssl=True))
    monkeypatch.setattr(mod.smtplib, "SMTP", lambda *a, **k: _FakeSMTP(*a, **k))
    _seed_smtp(db)
    _FakeSMTP._reset()
    digest = _digest_row(db)

    sent = ds._send_digest_email(db, digest, ["ops@x.com", "cto@x.com"])
    assert sent == ["ops@x.com", "cto@x.com"]
    inst = _FakeSMTP.instances[0]
    assert inst.port == 587 and not inst.ssl and getattr(inst, "tls", False)
    assert inst.login_args == ("u@test.local", "pw")
    _frm, _to, msg = inst.sent[0]
    subject, to_hdr, html_body = _parse_mail(msg)
    assert "综合巡检周报" in subject and "ops@x.com" in to_hdr
    assert "<body>test</body>" in html_body


def test_digest_email_ssl_465(db, monkeypatch):
    from app.services import mailer as mod
    db.query(SystemSetting).delete()
    db.add(SystemSetting(key="smtp_host", value="smtp.test.local"))
    db.add(SystemSetting(key="smtp_port", value="465"))
    db.add(SystemSetting(key="smtp_user", value="u@test.local"))
    db.add(SystemSetting(key="smtp_password", value="pw"))
    db.add(SystemSetting(key="smtp_from", value="patrol@test.local"))
    db.commit()
    monkeypatch.setattr(mod.smtplib, "SMTP_SSL", lambda *a, **k: _FakeSMTP(*a, **k, ssl=True))
    monkeypatch.setattr(mod.smtplib, "SMTP", lambda *a, **k: _FakeSMTP(*a, **k))
    _FakeSMTP._reset()
    assert ds._send_digest_email(db, _digest_row(db), ["a@x.com"]) == ["a@x.com"]
    assert _FakeSMTP.instances[0].ssl and _FakeSMTP.instances[0].port == 465


def test_plan_email_success_path(db, monkeypatch):
    from app.services import mailer as smtp_mod
    monkeypatch.setattr(smtp_mod.smtplib, "SMTP_SSL", lambda *a, **k: _FakeSMTP(*a, **k, ssl=True))
    monkeypatch.setattr(smtp_mod.smtplib, "SMTP", lambda *a, **k: _FakeSMTP(*a, **k))
    _seed_smtp(db)
    _FakeSMTP._reset()
    plan = ReportPlan(name="核心日报", template_ids=[1],
                      periods=[{"type": "daily", "send_time": "18:30", "days": []}],
                      enabled=True, notify_method="email",
                      notify_target="team@x.com")
    db.add(plan)
    db.commit()
    db.refresh(plan)
    digest = _digest_row(db, plan_id=plan.id)
    # _send_plan_email 为 async（SMTP 投递走 to_thread），同步测试用 asyncio.run 驱动
    ok = asyncio.run(_send_plan_email(db, plan, digest, "日报"))
    assert ok is True
    _frm, _to, msg = _FakeSMTP.instances[0].sent[0]
    subject, to_hdr, html_body = _parse_mail(msg)
    assert "核心日报" in subject and "team@x.com" in to_hdr
    assert "<body>test</body>" in html_body


def test_digest_email_without_smtp_user(db, monkeypatch):
    """无认证 SMTP（仅 host+from，无 user）应与测试邮件同样可发送。"""
    from app.services import mailer as mod
    monkeypatch.setattr(mod.smtplib, "SMTP_SSL", lambda *a, **k: _FakeSMTP(*a, **k, ssl=True))
    monkeypatch.setattr(mod.smtplib, "SMTP", lambda *a, **k: _FakeSMTP(*a, **k))
    _seed_smtp(db)
    db.query(SystemSetting).filter(
        SystemSetting.key.in_(["smtp_user", "smtp_password"])).delete(synchronize_session=False)
    db.commit()
    _FakeSMTP._reset()
    assert ds._smtp_ready(db) is True
    assert ds._send_digest_email(db, _digest_row(db), ["ops@x.com"]) == ["ops@x.com"]
    assert not hasattr(_FakeSMTP.instances[0], "login_args")


def test_plan_email_without_smtp_user(db, monkeypatch):
    from app.services import mailer as mod
    monkeypatch.setattr(mod.smtplib, "SMTP_SSL", lambda *a, **k: _FakeSMTP(*a, **k, ssl=True))
    monkeypatch.setattr(mod.smtplib, "SMTP", lambda *a, **k: _FakeSMTP(*a, **k))
    _seed_smtp(db)
    db.query(SystemSetting).filter(
        SystemSetting.key.in_(["smtp_user", "smtp_password"])).delete(synchronize_session=False)
    db.commit()
    _FakeSMTP._reset()
    plan = ReportPlan(name="无认证日报", template_ids=[1],
                      periods=[{"type": "daily", "send_time": "18:30", "days": []}],
                      enabled=True, notify_method="email", notify_target="team@x.com")
    db.add(plan)
    db.commit()
    db.refresh(plan)
    assert asyncio.run(_send_plan_email(db, plan, _digest_row(db, plan_id=plan.id), "日报")) is True
    assert not hasattr(_FakeSMTP.instances[0], "login_args")


def test_test_smtp_explicit_tls_overrides_saved_off(db, monkeypatch):
    """页面切换 TLS 未保存时点测试：显式 required 必须优先于库里的 off。"""
    from app.routers import settings as settings_router
    from app.services import mailer

    db.add(SystemSetting(key="smtp_tls_mode", value="off"))
    db.commit()
    seen = []
    monkeypatch.setattr(mailer, "deliver_plain", lambda *a, **k: seen.append(a))
    base = {"host": "smtp.test.local", "port": 587, "from_addr": "patrol@x.com",
            "user": "", "password": "", "to_addr": "ops@x.com"}
    r = asyncio.run(settings_router.test_smtp({**base, "tls_mode": "required"},
                                               user=None, db=db, _r=None))
    assert r["success"] is True and seen[-1][8] is False
    r2 = asyncio.run(settings_router.test_smtp(base, user=None, db=db, _r=None))
    assert r2["success"] is True and seen[-1][8] is True


def test_generate_rejects_daily_and_bad_period(db):
    """generate 路由：daily 已下线 400；其它非法周期同样 400（不触发 AI/落库）。"""
    from app.routers.periodic_reports import generate_digest, GenerateRequest

    with pytest.raises(HTTPException) as e1:
        asyncio.run(generate_digest(GenerateRequest(period_type="daily"), db=db, _user=None, _r=None))
    assert e1.value.status_code == 400 and "日报已下线" in e1.value.detail
    with pytest.raises(HTTPException) as e2:
        asyncio.run(generate_digest(GenerateRequest(period_type="yearly"), db=db, _user=None, _r=None))
    assert e2.value.status_code == 400
