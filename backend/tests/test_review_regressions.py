"""v1.9.1 评审修复回归测试（口径/时序/值处理）。

覆盖评审批次关键行为：
1. 全局周/月报手动覆盖在「窗口无数据」时不再删除既有报告；
2. _format_value 值映射精确匹配（防 "1" 子串误配 "10"）与 0/NaN 值处理；
3. 阈值允许显式 0（丢包 gt 0 等）生效。
"""

import asyncio
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.models import (
    DigestReport, InspectionResult, InspectionTask, ReportPlan, ScheduleJob,
    Severity, SystemSetting, TaskStatus,
)
from app.services import digest_service as ds
from app.services.inspector import InspectionEngine


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine, tables=[
        DigestReport.__table__, ReportPlan.__table__,
        InspectionTask.__table__, InspectionResult.__table__,
        SystemSetting.__table__, ScheduleJob.__table__,
    ])
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


def _frozen_now(now: datetime):
    """冻结 digest_service.datetime.now()，返回真实 datetime 类以便恢复。"""
    import app.services.digest_service as m

    class FrozenDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    real = m.datetime
    m.datetime = FrozenDT
    return real


def _task(db, tid, tname, finished, score):
    t = InspectionTask(
        template_id=tid, template_name=tname, status=TaskStatus.COMPLETED,
        started_at=finished - timedelta(minutes=5), finished_at=finished,
        overall_score=score, total_hosts=3, healthy_count=7, total_checks=10,
    )
    db.add(t)
    db.commit()
    return t


# ─── 1) 手动覆盖 + 空窗口：保留既有报告 ─────────────────────────────

def test_manual_rebuild_keeps_existing_when_window_empty(db):
    now = datetime(2026, 9, 14, 0, 30)
    real = _frozen_now(now)
    try:
        start, _end = ds._trend_window("weekly", now)
        _task(db, 1, "交易", (start + timedelta(days=1)).replace(hour=10), 88)
        d = asyncio.run(ds.run_digest_pipeline(db, "weekly", manual=True))
        assert d is not None and d.overall_avg_score == 88.0

        # 窗口内任务被清掉（模拟历史清理/回滚）后手动覆盖：
        db.query(InspectionTask).delete()
        db.commit()
        again = asyncio.run(ds.run_digest_pipeline(db, "weekly", manual=True))
        assert again is None                      # 不再生成新报告
        rows = db.query(DigestReport).filter(
            DigestReport.plan_id == 0).all()
        assert len(rows) == 1 and rows[0].id == d.id   # 既有报告未被删除
    finally:
        ds.datetime = real


# ─── 2) _format_value：精确映射 / 0 值 / NaN ─────────────────────────

def test_format_value_exact_mapping_not_substring(db):
    eng = InspectionEngine("dummy-token")
    check = {"value_map": [
        {"value": "1", "label": "单机"},
        {"value": "10", "label": "十"},
        {"value": "0", "label": "关闭"},
    ]}
    # 旧实现 "1" in "10" 子串误配 → 现在精确匹配 "10"
    assert eng._format_value(check, "10", 10.0, "") == "十"
    assert eng._format_value(check, "1", 1.0, "") == "单机"
    # 0 值可映射（旧实现因空串/真值判断跳过）
    assert eng._format_value(check, "0", 0.0, "") == "关闭"


def test_format_value_nan_does_not_crash():
    eng = InspectionEngine("dummy-token")
    # Zabbix 偶发 nan/inf 文本：旧实现 int(nan) 抛异常拖垮整轮
    assert eng._format_value({}, "nan", float("nan"), "") == "nan"
    assert eng._format_value({}, "inf", float("inf"), "") == "inf"


# ─── 3) 阈值显式 0 生效 ──────────────────────────────────────────────

def test_threshold_zero_value_active():
    eng = InspectionEngine("dummy-token")
    # ping_loss：任何丢包（>0）即告警 —— 阈值 0 必须生效
    assert eng._evaluate_threshold(1.0, {"warning": {"operator": "gt", "value": 0}}) == "warning"
    assert eng._evaluate_threshold(0.0, {"warning": {"operator": "gt", "value": 0}}) == "healthy"
    # 未配置 value 时仍视为未启用
    assert eng._evaluate_threshold(99.0, {"warning": {"operator": "gt"}}) == "healthy"


# ─── 4) 发送失败自愈：未送达旧行在下次自动触发时重建重发 ─────────────

def test_digest_auto_resend_when_previous_email_failed(db, monkeypatch):
    now = datetime(2026, 9, 14, 0, 30)
    real = _frozen_now(now)
    try:
        import app.services.digest_service as m
        # 模拟邮件发送失败（SMTP 已配置但发送失败 → notify_snapshot 空），并统计调用次数
        sent_calls = {"n": 0}

        def _fake_send(_db, _digest, _to):
            sent_calls["n"] += 1
            return []
        monkeypatch.setattr(m, "_send_digest_email", _fake_send)
        # SMTP 已配置 + 有收件人（启用 email 计划）
        for k, v in {"smtp_host": "smtp.test", "smtp_user": "u@test", "smtp_password": "p"}.items():
            db.add(SystemSetting(key=k, value=v))
        db.add(ReportPlan(name="A", template_ids=[1],
                          periods=[{"type": "daily", "send_time": "18:00", "days": []}],
                          enabled=True,
                          notify_method="email", notify_target="a@x.com"))
        db.commit()
        start, _e = ds._trend_window("weekly", now)
        _task(db, 1, "交易", (start + timedelta(days=1)).replace(hour=10), 88)

        d1 = asyncio.run(ds.run_digest_pipeline(db, "weekly", manual=False))
        assert d1 is not None and not d1.notify_snapshot and sent_calls["n"] == 1
        # 下一次自动触发：发送失败自愈 → 重建重发（发送再次尝试，行仍仅一份）
        d2 = asyncio.run(ds.run_digest_pipeline(db, "weekly", manual=False))
        assert d2 is not None and sent_calls["n"] == 2
        assert db.query(DigestReport).filter(DigestReport.plan_id == 0).count() == 1

        # 无收件人场景：不满足自愈条件 → 跳过（返回既有行，不再尝试发送）
        db.query(ReportPlan).delete()
        db.commit()
        d3 = asyncio.run(ds.run_digest_pipeline(db, "weekly", manual=False))
        assert d3 is not None and not d3.notify_snapshot and sent_calls["n"] == 2
        assert db.query(DigestReport).filter(DigestReport.plan_id == 0).count() == 1
    finally:
        ds.datetime = real
