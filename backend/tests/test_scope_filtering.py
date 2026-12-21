"""报告/聚合查询统一 scope 过滤口径回归测试。

设备聚合查询只允许 scope=device + completed + 非 test；
业务链报告只允许 scope=business + 指定 chain_id + completed + 非 test。
"""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.models import (
    DigestReport, InspectionResult, InspectionSuggestion, InspectionTask,
    InspectionTemplate, ReportPlan, ScheduleJob, Severity, SystemSetting, TaskStatus,
)
from app.routers.inspections import list_tasks
from app.routers.reports.export import get_health_score
from app.services import digest_service as ds
from app.services.issue_service import build_recent_issues
from app.services.plan_report_service import _latest_tasks


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine, tables=[
        DigestReport.__table__, ReportPlan.__table__, ScheduleJob.__table__,
        InspectionTask.__table__, InspectionResult.__table__,
        InspectionSuggestion.__table__, InspectionTemplate.__table__,
        SystemSetting.__table__,
    ])
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


def _run(coro):
    return asyncio.run(coro)


def _mk_task(db, *, scope="device", score=90, finished=None, template_id=1,
             template_name="设备模板", trigger_type="manual",
             healthy_count=1, warning_count=0, error_count=0, critical_count=0,
             total_checks=1, total_hosts=1):
    finished = finished or datetime.now()
    t = InspectionTask(
        scope=scope,
        template_id=template_id,
        template_name=template_name,
        status=TaskStatus.COMPLETED,
        trigger_type=trigger_type,
        started_at=finished - timedelta(minutes=1),
        finished_at=finished,
        overall_score=score,
        total_hosts=total_hosts,
        total_checks=total_checks,
        warning_count=warning_count,
        error_count=error_count,
        critical_count=critical_count,
        healthy_count=healthy_count,
    )
    db.add(t)
    db.commit()
    db.refresh(t)
    return t


def test_health_score_excludes_business_tasks(db):
    dev = _mk_task(db, scope="device", score=88, finished=datetime.now() - timedelta(hours=2))
    _mk_task(db, scope="business", score=10, finished=datetime.now() - timedelta(hours=1),
             template_id=None, template_name="核心业务链")
    res = _run(get_health_score(days=7, db=db, user=SimpleNamespace()))
    assert res["latest_task_id"] == dev.id
    assert res["overall_score"] == 88.0
    assert res["template_count"] == 1
    assert res["total_hosts"] == 1
    assert [r["id"] for r in res["trend"]] == [dev.id]


def test_health_score_aggregates_latest_per_template(db):
    now = datetime.now()
    old_t1 = _mk_task(
        db, score=60, finished=now - timedelta(hours=4), template_id=1,
        template_name="模板A", healthy_count=1, total_checks=5, total_hosts=2,
    )
    latest_t1 = _mk_task(
        db, score=90, finished=now - timedelta(hours=1), template_id=1,
        template_name="模板A", healthy_count=8, warning_count=1,
        total_checks=10, total_hosts=2,
    )
    old_t2 = _mk_task(
        db, score=50, finished=now - timedelta(hours=3), template_id=2,
        template_name="模板B", healthy_count=3, total_checks=5, total_hosts=2,
    )
    latest_t2 = _mk_task(
        db, score=70, finished=now - timedelta(hours=2), template_id=2,
        template_name="模板B", healthy_count=6, warning_count=1,
        error_count=1, critical_count=1, total_checks=10, total_hosts=2,
    )
    _mk_task(
        db, score=10, finished=now, template_id=1, template_name="巡检预览",
        trigger_type="test",
    )
    _mk_task(
        db, scope="business", score=10, finished=now, template_id=None,
        template_name="核心业务链",
    )
    db.add_all([
        InspectionResult(
            task_id=latest_t1.id, host_id=1, host_name="h1",
            check_type="cpu_usage", check_name="CPU", severity=Severity.HEALTHY,
        ),
        InspectionResult(
            task_id=latest_t1.id, host_id=2, host_name="h2",
            check_type="cpu_usage", check_name="CPU", severity=Severity.HEALTHY,
        ),
        InspectionResult(
            task_id=latest_t2.id, host_id=2, host_name="h2",
            check_type="cpu_usage", check_name="CPU", severity=Severity.HEALTHY,
        ),
        InspectionResult(
            task_id=latest_t2.id, host_id=3, host_name="h3",
            check_type="cpu_usage", check_name="CPU", severity=Severity.HEALTHY,
        ),
    ])
    db.commit()

    res = _run(get_health_score(days=7, db=db, user=SimpleNamespace()))
    assert res["template_count"] == 2
    assert res["overall_score"] == 80.0  # (90 + 70) / 2，各模板最新任务等权平均
    assert res["healthy_count"] == 14
    assert res["warning_count"] == 2
    assert res["error_count"] == 1
    assert res["critical_count"] == 1
    assert res["total_checks"] == 20
    assert res["total_hosts"] == 3  # host 2 跨模板去重
    assert res["latest_task_id"] == latest_t1.id
    assert res["latest_time"] == latest_t1.finished_at
    assert [r["id"] for r in res["trend"]] == [
        old_t1.id, old_t2.id, latest_t2.id, latest_t1.id,
    ]


def test_recent_issues_excludes_business_tasks(db):
    now = datetime.now()
    dev = _mk_task(db, scope="device", finished=now - timedelta(hours=1))
    biz = _mk_task(db, scope="business", finished=now - timedelta(minutes=30),
                   template_id=None, template_name="核心业务链")
    db.add_all([
        InspectionResult(
            task_id=dev.id, host_id=1, host_name="dev-host", check_type="cpu_usage",
            check_name="CPU", current_value="95", unit="%", severity=Severity.ERROR,
            checked_at=now - timedelta(hours=1),
        ),
        InspectionResult(
            task_id=biz.id, host_id=2, host_name="biz-host", check_type="zabbix_item",
            check_name="订单延迟", current_value="down", unit="", severity=Severity.CRITICAL,
            checked_at=now - timedelta(minutes=30),
        ),
    ])
    db.commit()

    issues = _run(build_recent_issues(db, SimpleNamespace(), 20))
    hosts = {i["host_name"] for i in issues}
    assert "dev-host" in hosts
    assert "biz-host" not in hosts


def test_task_list_scope_filter(db):
    dev = _mk_task(db, scope="device", score=88)
    biz = _mk_task(db, scope="business", score=20, template_id=None,
                   template_name="核心业务链")
    base = dict(template_id=None, schedule_job_id=None, status=None, trigger_type=None,
                template_name=None, start_date=None, end_date=None, include_test=False,
                limit=20, offset=0, db=db, user=SimpleNamespace())
    res = _run(list_tasks(scope="device", **base))
    assert [t.id for t in res["items"]] == [dev.id]
    assert res["total"] == 1
    res_all = _run(list_tasks(scope=None, **base))
    assert {t.id for t in res_all["items"]} == {dev.id, biz.id}


def test_task_list_date_field_finished_matches_digest_window(db):
    """报告明细按 finished_at 对齐统计窗口；默认仍按 started_at。"""
    finished = datetime(2026, 9, 8, 0, 0, 30)
    task = _mk_task(db, finished=finished)
    base = dict(template_id=None, schedule_job_id=None, status=None, trigger_type=None,
                template_name=None, scope="device", include_test=False,
                limit=20, offset=0, db=db, user=SimpleNamespace())
    window = dict(start_date="2026-09-08", end_date="2026-09-08", **base)
    by_finished = _run(list_tasks(date_field="finished", **window))
    assert [t.id for t in by_finished["items"]] == [task.id]
    by_started = _run(list_tasks(date_field=None, **window))
    assert by_started["items"] == []


def test_plan_latest_tasks_excludes_business_tasks(db):
    tpl = InspectionTemplate(id=1, name="设备模板", host_group_ids=[1], checks=[])
    db.add(tpl)
    db.commit()
    start = datetime(2026, 9, 8, 0, 0)
    end = datetime(2026, 9, 8, 23, 59)
    dev = _mk_task(db, scope="device", score=90, template_id=1,
                   finished=datetime(2026, 9, 8, 10, 0))
    _mk_task(db, scope="business", score=20, template_id=1, template_name="业务链",
             finished=datetime(2026, 9, 8, 12, 0))

    latest = _latest_tasks(db, [1], start, end)
    assert latest[1].id == dev.id


def test_global_digest_capacity_excludes_business_tasks(db):
    now = datetime(2026, 9, 14, 0, 30)
    real = ds.datetime

    class FrozenDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    ds.datetime = FrozenDT
    try:
        start, _ = ds._trend_window("weekly", now)
        dev = _mk_task(db, scope="device", score=91,
                       finished=(start + timedelta(days=1)).replace(hour=9),
                       template_id=1, template_name="交易")
        biz = _mk_task(db, scope="business", score=20,
                       finished=(start + timedelta(days=1)).replace(hour=10),
                       template_id=None, template_name="核心业务链")
        db.add(InspectionResult(
            task_id=dev.id, host_id=1, host_name="dev-host", check_type="cpu_usage",
            check_name="CPU", current_value="40", unit="%", severity=Severity.HEALTHY,
            checked_at=dev.finished_at,
        ))
        db.add(InspectionResult(
            task_id=biz.id, host_id=2, host_name="biz-cap-host",
            check_type="disk_usage", check_name="磁盘", current_value="91", unit="%",
            severity=Severity.WARNING, checked_at=biz.finished_at,
            detail={"capacity_forecast": {
                "current": 91, "slope_per_day": 1.8, "r2": 0.92, "days_left": 5,
                "exhaust_date": "2026-09-18", "data_days": 7, "level": "critical",
            }},
        ))
        db.commit()

        d = _run(ds.run_digest_pipeline(db, "weekly"))
        assert d is not None
        assert "容量风险预警" not in d.report_html
        assert "biz-cap-host" not in d.report_html
    finally:
        ds.datetime = real
