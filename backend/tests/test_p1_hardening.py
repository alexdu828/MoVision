"""P1 加固项单元测试：敏感配置加密、审计清理、AI 用量、N7 漏检对账。"""
import asyncio
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.models import AICallLog, AuditLog, ScheduleJob, SystemSetting
from app.services import secret_box
from app.services.ai_usage_service import record_ai_call, usage_summary
from app.services.audit_service import cleanup_old_audit_logs


def _session():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine, tables=[
        SystemSetting.__table__, AuditLog.__table__,
        AICallLog.__table__, ScheduleJob.__table__,
    ])
    return sessionmaker(bind=engine)()


def test_secret_box_roundtrip_tamper_and_idempotent():
    raw = "p@ssw0rd-中文-密钥"
    enc = secret_box.encrypt_text(raw)
    assert enc.startswith(secret_box.PREFIX) and raw not in enc
    assert secret_box.decrypt_text(enc) == raw
    # 历史明文兼容
    assert secret_box.decrypt_text("legacy-plain") == "legacy-plain"
    # 篡改密文必须校验失败返回空串
    tampered = enc[:-4] + ("AAAA" if not enc.endswith("AAAA") else "BBBB")
    assert secret_box.decrypt_text(tampered) == ""
    # 仅敏感键加密，幂等不二次加密
    assert secret_box.encrypt_setting("other_key", "plain") == "plain"
    once = secret_box.encrypt_setting("smtp_password", raw)
    assert secret_box.is_encrypted(once)
    assert secret_box.encrypt_setting("smtp_password", once) == once


def test_encrypt_existing_settings_is_idempotent():
    db = _session()
    try:
        db.add(SystemSetting(key="ai_api_key", value="sk-plain"))
        db.add(SystemSetting(key="ai_model", value="deepseek-chat"))
        db.commit()
        assert secret_box.encrypt_existing_settings(db) == 1
        assert secret_box.encrypt_existing_settings(db) == 0
        values = {r.key: r.value for r in db.query(SystemSetting).all()}
        assert secret_box.is_encrypted(values["ai_api_key"])
        assert secret_box.decrypt_setting("ai_api_key", values["ai_api_key"]) == "sk-plain"
        assert values["ai_model"] == "deepseek-chat"
    finally:
        db.close()


def test_audit_log_retention_cleanup():
    db = _session()
    try:
        db.add(AuditLog(action="old", operator="u", target="t", detail="",
                        created_at=datetime.now() - timedelta(days=200)))
        db.add(AuditLog(action="new", operator="u", target="t", detail=""))
        db.commit()
        cleanup_old_audit_logs(db, days=180)
        actions = [r.action for r in db.query(AuditLog).all()]
        assert actions == ["new"]
    finally:
        db.close()


def test_ai_usage_record_and_summary():
    db = _session()
    try:
        record_ai_call(db, scene="digest", model="m", success=True,
                       usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                       duration_ms=120)
        record_ai_call(db, scene="trend", model="m", success=False,
                       degrade_reason="AI 总开关未启用")
        db.commit()
        s = usage_summary(db, days=30)
        assert s["summary"]["calls"] == 2
        assert s["summary"]["success"] == 1 and s["summary"]["failed"] == 1
        assert s["summary"]["total_tokens"] == 15
        assert s["month"]["total_tokens"] == 15
        assert s["recent_degraded"][0]["reason"] == "AI 总开关未启用"
        assert s["over_budget"] is False
    finally:
        db.close()


def test_reconcile_missed_jobs_detects_only_gaps(monkeypatch):
    from app.services import scheduler_service as ss
    db = _session()
    now = datetime.now()
    try:
        db.add(ScheduleJob(name="missed", template_id=None, kind="inspection",
                           enabled=True, next_run_at=now - timedelta(minutes=30)))
        db.add(ScheduleJob(name="ran", template_id=None, kind="inspection",
                           enabled=True, next_run_at=now - timedelta(minutes=30),
                           last_run_at=now - timedelta(minutes=29)))
        db.add(ScheduleJob(name="future", template_id=None, kind="inspection",
                           enabled=True, next_run_at=now + timedelta(minutes=30)))
        db.commit()
        send = AsyncMock(return_value={"wechat": False, "dingtalk": False})
        monkeypatch.setattr(
            "app.services.notify_service.NotifyService.send_delivery_failure", send)
        missed = asyncio.run(ss.reconcile_missed_jobs(db))
        assert len(missed) == 1 and "missed" in missed[0]
        assert send.await_count == 1
    finally:
        db.close()
