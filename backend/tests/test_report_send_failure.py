"""评审 M3 回归：报告投递失败标记与告警触达（失败不静默）。

覆盖：
- _send_plan_report / _send_chain_plan_report 成败归类 (sent, failed)；
- generate_plan_report 端到端：全渠道失败 → send_failed + 告警；部分成功 →
  保持 success 但仍告警；SMTP 正常 → success + 零告警；
- run_digest_pipeline 全局轨：有收件人但一封未达 → send_failed + IM 告警；
  正常送达 → 零告警；未配置收件人 → 有意不发，不标记（与自愈门槛同口径）。
模式与 test_digest_global / test_send_mocks 一致：内存 SQLite + 直调函数。
业务链轨端到端依赖 fake_zx 机器（test_biz_inspection），此处只单测归类；
其标记代码与计划轨对称，由计划轨 e2e 覆盖。
"""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.models import (
    DigestReport, InspectionResult, InspectionTask, InspectionTemplate,
    ReportPlan, SystemSetting, TaskStatus,
)
from app.services import digest_service as ds
from app.services import plan_report_service as prs
from app.services.notify_service import NotifyService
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
        DigestReport.__table__, ReportPlan.__table__, SystemSetting.__table__,
        InspectionTask.__table__, InspectionResult.__table__,
        InspectionTemplate.__table__,
    ])
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


@pytest.fixture()
def alerts(monkeypatch):
    """拦截 NotifyService 三类发送：记录调用并默认返回成功（告警触达断言用）。"""
    calls: dict = {"email": [], "wechat": [], "dingtalk": []}

    async def _mail(self, title, body, to):
        calls["email"].append((title, to))
        return True

    async def _wechat(self, title, content, webhook=""):
        calls["wechat"].append((title, content))
        return True

    async def _dingtalk(self, title, content, webhook=""):
        calls["dingtalk"].append((title, content))
        return True

    monkeypatch.setattr(NotifyService, "send_mail", _mail)
    monkeypatch.setattr(NotifyService, "send_wechat", _wechat)
    monkeypatch.setattr(NotifyService, "send_dingtalk", _dingtalk)
    return calls


@pytest.fixture()
def smtp_down(monkeypatch):
    """模拟 SMTP 故障：mailer.deliver_html 抛异常（计划轨与全局轨共用出口）。"""
    from app.services import mailer

    def _boom(*args, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr(mailer, "deliver_html", _boom)


def _seed_smtp(db):
    for k, v in {
        "smtp_host": "smtp.test.local", "smtp_port": "587", "smtp_user": "u@test.local",
        "smtp_password": "pw", "smtp_from": "patrol@test.local",
    }.items():
        db.add(SystemSetting(key=k, value=v))
    db.commit()


def _plan(db, **kw):
    base = dict(name="核心日报", template_ids=[1],
                periods=[{"type": "daily", "send_time": "18:30", "days": []}],
                exec_lead_minutes=60, enabled=True,
                notify_method="email", notify_target="ops@x.com")
    base.update(kw)
    p = ReportPlan(**base)
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


def _digest(db, plan):
    now = datetime(2026, 9, 14, 18, 30)
    d = DigestReport(period_type=plan.periods[0]["type"], plan_id=plan.id,
                     date_start=now, date_end=now, biz_date=now.date(),
                     total_reports=1, status="success")
    db.add(d)
    db.commit()
    db.refresh(d)
    return d


def _snap():
    return {"totals": {"avg_score": 90.0, "covered": 1, "template_count": 1,
                       "total_hosts": 2, "total_issues": 0},
            "missing": [], "task_ids": [1], "rows": []}


# ─── 发送成败归类（单元级） ──────────────────────────────

def test_send_plan_report_no_channels(db):
    """未配置渠道 = 有意"仅生成不发送"，不计失败。"""
    plan = _plan(db, notify_method="", notify_target="")
    sent, failed = asyncio.run(prs._send_plan_report(db, plan, _digest(db, plan), _snap()))
    assert (sent, failed) == ([], [])


def test_send_plan_report_email_without_target(db):
    """email 渠道但未配置收件人 = 没人收到，计投递失败（评审 M3）。"""
    plan = _plan(db, notify_method="email", notify_target="")
    sent, failed = asyncio.run(prs._send_plan_report(db, plan, _digest(db, plan), _snap()))
    assert sent == []
    assert failed == ["email: 未配置收件人"]


def test_send_plan_report_partial_success(db, monkeypatch, alerts):
    """email 败 + wechat 成 → (触达, 失败) 并存，由调用方决定标记口径。"""
    async def _email_fail(db_, plan_, digest_, label_):
        return False

    monkeypatch.setattr(prs, "_send_plan_email", _email_fail)
    plan = _plan(db, notify_method="email,wechat", notify_target="ops@x.com")
    sent, failed = asyncio.run(prs._send_plan_report(db, plan, _digest(db, plan), _snap()))
    assert sent == ["wechat:ok"]
    assert len(failed) == 1 and failed[0].startswith("email:")


def test_send_plan_report_im_failure_recorded(db, monkeypatch, alerts):
    """IM 发送返回 False（Webhook 未配置/失败）→ 计入 failed，不静默。"""
    async def _wechat_fail(self, title, content, webhook=""):
        alerts["wechat"].append((title, content))
        return False

    monkeypatch.setattr(NotifyService, "send_wechat", _wechat_fail)
    plan = _plan(db, notify_method="wechat", notify_target="")
    sent, failed = asyncio.run(prs._send_plan_report(db, plan, _digest(db, plan), _snap()))
    assert sent == []
    assert len(failed) == 1 and failed[0].startswith("wechat:")


def test_chain_send_classifies_failures(db, monkeypatch):
    """业务链轨归类与计划轨一致（端到端标记对称，由计划轨 e2e 覆盖）。"""
    async def _email_fail(db_, plan_, digest_, label_):
        return False

    monkeypatch.setattr(prs, "_send_plan_email", _email_fail)
    plan = _plan(db, notify_method="email", notify_target="ops@x.com")
    digest = _digest(db, plan)
    data = {
        "status": {"status": "healthy", "score": 90},
        "totals": {"node_count": 2, "total_hosts": 2, "total_issues": 0},
        "node_rows": [{"node_id": 1, "name": "db"}, {"node_id": 2, "name": "app"}],
        "chain": SimpleNamespace(name="支付服务"),
        "impact": [],
    }
    sent, failed = asyncio.run(prs._send_chain_plan_report(db, plan, digest, data))
    assert sent == []
    assert len(failed) == 1 and failed[0].startswith("email:")


# ─── 计划轨端到端：标记与告警 ────────────────────────────

def test_plan_report_all_channels_failed_marks_send_failed(db, alerts, smtp_down):
    """SMTP 已配置但故障 + 仅 email 渠道 → send_failed + 失败告警经 email 触达。"""
    _seed_smtp(db)
    plan = _plan(db, notify_method="email", notify_target="ops@x.com")
    d = asyncio.run(generate_plan_report(db, plan, now=datetime(2026, 9, 14, 18, 30),
                                         manual=True))
    assert d is not None
    assert d.status == "send_failed"               # 评审 M3：不再假 success
    assert d.notify_snapshot == []
    assert len(alerts["email"]) == 1
    assert "投递失败" in alerts["email"][0][0]


def test_plan_report_partial_success_keeps_status(db, alerts, smtp_down):
    """email 败但 wechat 触达 → 保持 success（该期未丢失），但仍发告警。"""
    _seed_smtp(db)
    plan = _plan(db, notify_method="email,wechat", notify_target="ops@x.com")
    d = asyncio.run(generate_plan_report(db, plan, now=datetime(2026, 9, 14, 18, 30),
                                         manual=True))
    assert d.status == "success"
    assert d.notify_snapshot == ["wechat:ok"]
    assert any("投递失败" in title for title, _ in alerts["wechat"])


def test_plan_report_smtp_ok_no_alert(db, alerts, monkeypatch):
    """SMTP 正常 → success + 触达快照 + 零告警。"""
    from app.services import mailer
    monkeypatch.setattr(mailer, "deliver_html", lambda *a, **k: None)
    _seed_smtp(db)
    plan = _plan(db, notify_method="email", notify_target="ops@x.com")
    d = asyncio.run(generate_plan_report(db, plan, now=datetime(2026, 9, 14, 18, 30),
                                         manual=True))
    assert d.status == "success"
    assert d.notify_snapshot == ["email:ops@x.com"]
    assert alerts["email"] == [] and alerts["wechat"] == []


# ─── 全局轨端到端 ────────────────────────────────────────

def _seed_window_task(db, now):
    """在周窗口内造一个已完成任务（全局流水线有数据才生成）。"""
    start, _ = ds._trend_window("weekly", now)
    finished = (start + timedelta(days=1)).replace(hour=10)
    db.add(InspectionTask(
        template_id=1, template_name="交易", status=TaskStatus.COMPLETED,
        started_at=finished - timedelta(minutes=5), finished_at=finished,
        overall_score=88, total_hosts=3, warning_count=0,
        error_count=0, critical_count=0, healthy_count=3, total_checks=3,
    ))
    db.commit()


def _freeze_ds_dt(monkeypatch, now):
    class FrozenDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(ds, "datetime", FrozenDT)


def _seed_recipient_plan(db):
    """种一个启用 email 计划，使 _collect_recipients 非空。"""
    db.add(ReportPlan(name="运维日报", template_ids=[1],
                      periods=[{"type": "daily", "send_time": "08:00", "days": []}],
                      enabled=True,
                      notify_method="email", notify_target="ops@x.com"))
    db.commit()


def test_global_digest_undelivered_marks_and_alerts(db, alerts, monkeypatch):
    """有收件人但邮件一封未达 → send_failed + IM 告警（不依赖 SMTP）。"""
    now = datetime(2026, 9, 14, 0, 30)
    _freeze_ds_dt(monkeypatch, now)
    _seed_window_task(db, now)
    _seed_recipient_plan(db)
    monkeypatch.setattr(ds, "_send_digest_email", lambda db_, d_, to_list: [])
    d = asyncio.run(ds.run_digest_pipeline(db, "weekly"))
    assert d is not None and d.plan_id == 0
    assert d.status == "send_failed"
    assert d.notify_snapshot == []
    assert len(alerts["wechat"]) == 1 and "投递失败" in alerts["wechat"][0][0]


def test_global_digest_sent_no_alert(db, alerts, monkeypatch):
    """邮件正常送达 → success + 触达快照 + 零告警。"""
    now = datetime(2026, 9, 14, 0, 30)
    _freeze_ds_dt(monkeypatch, now)
    _seed_window_task(db, now)
    _seed_recipient_plan(db)
    monkeypatch.setattr(ds, "_send_digest_email", lambda db_, d_, to_list: list(to_list))
    d = asyncio.run(ds.run_digest_pipeline(db, "weekly"))
    assert d.status == "success"
    assert d.notify_snapshot == ["ops@x.com"]
    assert alerts["wechat"] == []


def test_global_digest_no_recipients_not_marked(db, alerts, monkeypatch):
    """未配置收件人 = 有意不发（与自愈门槛同口径），不标记失败。"""
    now = datetime(2026, 9, 14, 0, 30)
    _freeze_ds_dt(monkeypatch, now)
    _seed_window_task(db, now)
    monkeypatch.setattr(ds, "_send_digest_email", lambda db_, d_, to_list: [])
    d = asyncio.run(ds.run_digest_pipeline(db, "weekly"))
    assert d.status == "success"
    assert alerts["wechat"] == [] and alerts["email"] == []


# ─── M3② 方案1：下次触发补发 ─────────────────────────────────────────

def test_resend_chain_report_uses_chain_summary(db, alerts):
    """业务链报告补发按节点快照重建摘要，而非模板覆盖口径。"""
    plan = _plan(db, name="支付链路日报", target_type="chain", chain_id=1,
                 template_ids=[], notify_method="wechat")
    d = _digest(db, plan)
    d.status = "send_failed"
    d.overall_avg_score = 20
    d.total_hosts = 1
    d.total_issues = 1
    d.trend_json = [
        {"node_id": 1, "name": "支付网关", "host_name": "gw-01",
         "status": "critical", "score": 20, "issues": 1, "blame_path": [1, 2]},
        {"node_id": 2, "name": "核心数据库", "host_name": "db-01",
         "status": "critical", "score": 20, "issues": 1, "blame_path": [2]},
    ]
    db.commit()
    asyncio.run(prs._resend_failed_reports(db, plan))
    db.refresh(d)
    assert d.status == "success" and d.notify_snapshot == ["wechat:ok"]
    assert len(alerts["wechat"]) == 1
    assert "**节点**: 2 | **主机**: 1 | **问题**: 1" in alerts["wechat"][0][1]
    assert "**根因路径**: 支付网关 → 核心数据库" in alerts["wechat"][0][1]


def test_resend_chain_report_legacy_fallback_unknown_not_masked_by_healthy(db, alerts):
    """旧报告无快照回退节点行时，unknown 不可被 healthy 掩盖。"""
    plan = _plan(db, name="支付链路日报", target_type="chain", chain_id=1,
                 template_ids=[], notify_method="wechat")
    d = _digest(db, plan)
    d.status = "send_failed"
    d.overall_avg_score = 100
    d.total_hosts = 1
    d.total_issues = 0
    d.trend_json = [
        {"node_id": 1, "name": "支付网关", "host_name": "gw-01",
         "status": "healthy", "score": 100, "issues": 0},
        {"node_id": 2, "name": "核心数据库", "host_name": "db-01",
         "status": "unknown", "score": None, "issues": 0, "blame_path": [2]},
    ]
    db.commit()
    asyncio.run(prs._resend_failed_reports(db, plan))
    db.refresh(d)
    assert d.status == "success"
    assert len(alerts["wechat"]) == 1
    content = alerts["wechat"][0][1]
    assert "**链状态**: 未知" in content
    assert "**节点**: 2" in content


def test_resend_chain_report_prefers_saved_chain_snapshot(db, alerts):
    """补发优先使用落库链快照，节点明细与正式报告/快照口径保持一致。"""
    plan = _plan(db, name="支付链路日报", target_type="chain", chain_id=1,
                 template_ids=[], notify_method="wechat")
    d = _digest(db, plan)
    d.status = "send_failed"
    d.overall_avg_score = 100
    d.total_hosts = 2
    d.total_issues = 0
    d.category_json = {"chain_snapshot": {
        "version": 1,
        "status": {"status": "healthy", "score": 100,
                   "blame_node_id": None, "blame_path": []},
        "node_count": 2,
        "impact": [{"chain_id": 1, "chain_name": "支付服务"}],
        "snapshot_at": "2026-09-14T18:30:00",
    }}
    # 节点行本身可能含下游异常，但根节点健康时正式链状态为正常。
    d.trend_json = [
        {"node_id": 1, "name": "支付网关", "host_name": "gw-01",
         "status": "healthy", "score": 100, "issues": 0},
        {"node_id": 2, "name": "核心数据库", "host_name": "db-01",
         "status": "critical", "score": 0, "issues": 1},
    ]
    db.commit()
    asyncio.run(prs._resend_failed_reports(db, plan))
    db.refresh(d)
    assert d.status == "success" and d.notify_snapshot == ["wechat:ok"]
    content = alerts["wechat"][0][1]
    assert "**链状态**: 正常" in content
    assert "**服务分**: 100.0/100" in content
    assert "**根因路径**" not in content


def test_resend_previous_send_failed_on_next_trigger(db, alerts, smtp_down, monkeypatch):
    """SMTP 恢复后，下次自动触发补发上期 send_failed 并清标。"""
    from app.services import mailer
    _seed_smtp(db)
    plan = _plan(db)
    d1 = asyncio.run(generate_plan_report(db, plan, now=datetime(2026, 9, 14, 18, 30),
                                          manual=True))
    assert d1.status == "send_failed"
    monkeypatch.setattr(mailer, "deliver_html", lambda *a, **k: None)   # SMTP 恢复
    d2 = asyncio.run(generate_plan_report(db, plan, now=datetime(2026, 9, 15, 18, 30)))
    assert d2 is not None and d2.status == "success"       # 新期照常生成并送达
    db.refresh(d1)
    assert d1.status == "success"                          # 上期补发成功、清标
    assert d1.notify_snapshot == ["email:ops@x.com"]


def test_resend_failure_keeps_send_failed_no_repeat_alert(db, alerts, smtp_down):
    """补发仍失败 → 保持 send_failed 等下次触发；不重复告警（原始失败已告警）。"""
    _seed_smtp(db)
    plan = _plan(db)
    d1 = asyncio.run(generate_plan_report(db, plan, now=datetime(2026, 9, 14, 18, 30),
                                          manual=True))
    assert d1.status == "send_failed"
    alerts["email"].clear()                                # 清掉原始失败的告警记录
    d2 = asyncio.run(generate_plan_report(db, plan, now=datetime(2026, 9, 15, 18, 30)))
    assert d2 is not None and d2.status == "send_failed"  # 新期同样失败（并告警）
    db.refresh(d1)
    assert d1.status == "send_failed"                     # 上期保持标记
    assert len(alerts["email"]) == 1                      # 仅新期一条告警，补发失败不重复