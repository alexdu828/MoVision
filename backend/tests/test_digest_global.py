"""v1.5.0 P3 全局综合报告（直聚、双轨、收件人并集）单元测试。"""

import asyncio
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.models import (
    DigestReport, InspectionResult, InspectionTask, ReportPlan, ScheduleJob,
    Severity, SystemSetting, TaskStatus,
)
from app.services import digest_service as ds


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


def _task(db, tid, tname, finished, score, warn=0, err=0, crit=0):
    t = InspectionTask(
        template_id=tid, template_name=tname, status=TaskStatus.COMPLETED,
        started_at=finished - timedelta(minutes=5), finished_at=finished,
        overall_score=score, total_hosts=3, warning_count=warn,
        error_count=err, critical_count=crit, healthy_count=7, total_checks=10,
    )
    db.add(t)
    db.commit()
    return t


# ─── 快照 ───────────────────────────────────────────────

def test_global_snapshot_latest_and_dedupe(db):
    now = datetime(2026, 9, 8, 23, 55)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    t1a = _task(db, 1, "交易", datetime(2026, 9, 8, 8, 0), 80)
    t1b = _task(db, 1, "交易", datetime(2026, 9, 8, 18, 0), 92, warn=1)
    t2 = _task(db, 2, "DB", datetime(2026, 9, 8, 19, 0), 70, err=1, crit=1)
    _task(db, 3, "昨天", datetime(2026, 9, 7, 18, 0), 60)   # 窗口外
    # 主机去重：t1b 与 t2 共享 h1
    for task, host_ids in ((t1a, [1, 2]), (t1b, [1, 2]), (t2, [1, 3])):
        for hid in host_ids:
            db.add(InspectionResult(task_id=task.id, host_id=hid, host_name=f"h{hid}",
                                    check_type="cpu_usage", check_name="CPU",
                                    current_value="90", unit="%",
                                    severity=Severity.HEALTHY if task is t1a else Severity.WARNING))
        db.commit()
    # 上周期（窗口前移一天）：模板1 有数据 → 环比可算
    _task(db, 1, "交易", datetime(2026, 9, 7, 20, 0), 85)

    snap = ds._global_snapshot(db, start, now)
    assert len(snap["rows"]) == 2                       # 模板1、2（昨天模板3不入选）
    r1 = next(r for r in snap["rows"] if r["name"] == "交易")
    assert r1["avg_score"] == 92                        # 取最近一次（18:00 那次）
    assert r1["score_delta"] == 7.0                     # 92 - 85
    assert snap["total_hosts"] == 3                     # h1/h2/h3 去重
    assert snap["total_issues"] == 4                    # t1b 2条warning + t2 结果warning*2? 见下
    assert snap["avg_score"] == round((92 + 70) / 2, 1)


# ─── 收件人并集 ─────────────────────────────────────────

def test_collect_recipients_union_dedupe(db):
    db.add(ReportPlan(name="A", template_ids=[1], period_type="daily",
                      send_time="18:00", enabled=True,
                      notify_method="email", notify_target="ops1@x.com, shared@x.com"))
    db.add(ReportPlan(name="B", template_ids=[2], period_type="daily",
                      send_time="19:00", enabled=True,
                      notify_method="email", notify_target="shared@x.com, ops2@x.com"))
    db.add(ReportPlan(name="C-禁用", template_ids=[3], period_type="daily",
                      send_time="19:00", enabled=False,
                      notify_method="email", notify_target="off@x.com"))
    db.add(ReportPlan(name="D-仅IM", template_ids=[4], period_type="daily",
                      send_time="19:00", enabled=True,
                      notify_method="wechat", notify_target="boss@x.com"))
    db.add(SystemSetting(key="global_digest_recipients", value="cto@x.com, shared@x.com"))
    db.commit()
    got = ds._collect_recipients(db)
    assert got == ["ops1@x.com", "shared@x.com", "ops2@x.com", "cto@x.com"]


# ─── 全局日报生成（判重/双轨互扰/无数据） ───────────────

def _run(db, manual=False):
    return asyncio.run(ds._run_daily(db, manual))


def test_run_daily_create_skip_and_track_isolation(db):
    now = datetime(2026, 9, 8, 23, 55)
    t = _task(db, 1, "交易", now - timedelta(hours=1), 88, warn=2)
    for hid in (1, 2):
        db.add(InspectionResult(task_id=t.id, host_id=hid, host_name=f"h{hid}",
                                check_type="cpu_usage", check_name="CPU",
                                current_value="90", unit="%", severity=Severity.WARNING))
    db.commit()
    # 同 biz_date 已存在「计划报告」不应影响全局轨判重
    db.add(DigestReport(period_type="daily", plan_id=7, date_start=now.replace(hour=0),
                        date_end=now, biz_date=now.date(), status="success"))
    db.commit()

    import app.services.digest_service as m
    orig = m.datetime  # 模块用 datetime.now()：monkeypatch 到 models 的 datetime 不便，改为直接传 now
    # _run_daily 内部 datetime.now()：打补丁固定时钟
    class FrozenDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    import app.services.digest_service as ds_mod
    real_dt = ds_mod.datetime
    ds_mod.datetime = FrozenDT
    try:
        d = _run(db, False)
        assert d is not None and d.plan_id == 0 and d.biz_date == date(2026, 9, 8)
        assert d.total_issues == 2 and d.total_hosts == 2
        assert d.overall_avg_score == 88.0
        assert d.child_ids == []                      # 子日报体系已废除
        assert d.status == "success" and "AI 分析暂不可用" in d.ai_overview
        # 计划报告未被串轨
        assert db.query(DigestReport).filter(DigestReport.plan_id == 7).count() == 1
        # 调度重入：判重跳过，返回既有行
        again = _run(db, False)
        assert again.id == d.id
        assert db.query(DigestReport).filter(DigestReport.plan_id == 0).count() == 1
        # 手动：覆盖重建
        d2 = _run(db, True)
        assert db.query(DigestReport).filter(DigestReport.plan_id == 0).count() == 1
        assert d2.ai_overview
    finally:
        ds_mod.datetime = real_dt


def test_run_daily_no_data(db):
    assert _run(db) is None


# ─── 列表双轨过滤 ───────────────────────────────────────

def test_list_digests_scope_filter(db):
    from app.routers.periodic_reports import list_digests
    now = datetime(2026, 9, 8, 18, 0)
    db.add(DigestReport(period_type="daily", plan_id=0, date_start=now, date_end=now,
                        biz_date=now.date(), status="success"))
    db.add(DigestReport(period_type="daily", plan_id=3, date_start=now, date_end=now,
                        biz_date=now.date(), status="success"))
    db.commit()
    g = list_digests(None, None, None, "global", None, 50, 0, db=db, _user=None)
    p = list_digests(None, None, None, "plan", None, 50, 0, db=db, _user=None)
    p3 = list_digests(None, None, None, "plan", 3, 50, 0, db=db, _user=None)
    a = list_digests(None, None, None, "all", None, 50, 0, db=db, _user=None)
    assert [x["plan_id"] for x in g["items"]] == [0]
    assert [x["plan_id"] for x in p["items"]] == [3]
    assert [x["plan_id"] for x in p3["items"]] == [3]
    assert a["total"] == 2


# ─── v1.8.0 今日报告发送状态总览 ───

def test_digests_overview(db):
    from datetime import date, datetime
    from app.routers.periodic_reports import digests_overview
    today = date.today()
    dow = today.weekday()                       # 0=周一
    db.add(ReportPlan(name="每天发", template_ids=[1], period_type="daily",
                      send_time="18:30", enabled=True))
    db.add(ReportPlan(name="周头发", template_ids=[2], period_type="weekly",
                      send_time="09:00", day_of_week=[(dow + 1) % 7], enabled=True))   # 明天发，今天不应发
    db.add(ReportPlan(name="停用", template_ids=[3], period_type="daily",
                      send_time="10:00", enabled=False))
    db.add(ScheduleJob(name="j1", template_id=1, enabled=True))
    db.add(DigestReport(period_type="daily", plan_id=1, date_start=datetime.now(),
                        date_end=datetime.now(), biz_date=today, status="success"))
    db.commit()
    res = digests_overview(db=db, _user=None)
    assert res["plans_enabled"] == 2 and res["jobs_enabled"] == 1
    assert [e["name"] for e in res["expected_today"]] == ["每天发"]
    assert res["expected_today"][0]["sent"] is True
    assert res["sent_today"] == 1
    assert res["global_daily"] == {"generated": False, "digest_id": None, "time": "23:55"}
