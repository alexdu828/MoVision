"""v1.9.0 全局综合报告（仅周/月报，逐日直聚趋势）单元测试。

v1.9.0 决策：全局日报下线（日报职责由计划轨承担），全局仅保留周/月报，
直接聚合窗口内已完成巡检任务生成逐日统计序列，不再依赖每日全局日报落库。
"""

import asyncio
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.models import (
    AuditLog, DigestReport, InspectionResult, InspectionTask, ReportPlan, ScheduleJob,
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
        SystemSetting.__table__, ScheduleJob.__table__, AuditLog.__table__,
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


def _add_results(db, task, rows, sev=Severity.WARNING):
    """为任务补充结果行（驱动问题数 / 去重主机数统计，与任务计数字段无关）。"""
    for host_id, host_name in rows:
        db.add(InspectionResult(task_id=task.id, host_id=host_id, host_name=host_name,
                                check_type="cpu_usage", check_name="CPU",
                                current_value="90", unit="%", severity=sev))
    db.commit()


def _frozen_module_dt(now: datetime):
    """冻结 digest_service.datetime.now()：返回 (patch_ctx, real_dt)。"""
    import app.services.digest_service as m

    class FrozenDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    real = m.datetime
    m.datetime = FrozenDT
    return real


# ─── 逐日直聚序列 ───────────────────────────────────────

def test_period_entries_day_latest_and_aggregates(db):
    """每日取模板最近一次：均分=最近任务分；问题/主机按当日全部任务结果集。"""
    start, end = ds._trend_window("weekly", datetime(2026, 9, 14, 0, 30))
    d1 = start + timedelta(days=1)          # 第一个自然日
    d2 = start + timedelta(days=2)
    t1a = _task(db, 1, "交易", d1.replace(hour=8), 80)
    t1b = _task(db, 1, "交易", d1.replace(hour=18), 92, warn=2)
    t2 = _task(db, 2, "DB", d2.replace(hour=10), 70, err=1, crit=1)
    _add_results(db, t1b, [(1, "h1"), (2, "h2")])           # 2 个 WARNING 问题
    _add_results(db, t2, [(3, "h3")], sev=Severity.ERROR)    # 1 个 ERROR 问题
    db.commit()

    entries = ds._period_entries(db, start, end)
    assert [e["date"] for e in entries] == [
        d1.date().strftime("%Y-%m-%d"), d2.date().strftime("%Y-%m-%d"),
    ]
    assert entries[0]["avg_score"] == 92.0      # 取当天最近一次（18:00 那次）
    assert entries[0]["total_issues"] == 2
    assert entries[0]["total_hosts"] == 2
    assert entries[0]["total_reports"] == 1
    assert entries[1]["avg_score"] == 70.0
    assert entries[1]["total_issues"] == 1
    assert entries[1]["total_hosts"] == 1


def test_period_entries_excludes_business_scope(db):
    """M11：业务链任务（scope=business）不污染全局聚合口径——量纲不同、无模板归属。"""
    start, end = datetime(2026, 9, 7, 0, 0), datetime(2026, 9, 9, 0, 0)
    t1 = _task(db, 1, "交易", datetime(2026, 9, 8, 10, 0), 90, warn=1)
    _add_results(db, t1, [(1, "h1")])
    # 业务链任务：同窗口同自然日，得分 30（业务量纲），结果行归 host 9
    biz = InspectionTask(
        template_id=None, template_name="核心业务链", scope="business",
        status=TaskStatus.COMPLETED, started_at=datetime(2026, 9, 8, 10, 55),
        finished_at=datetime(2026, 9, 8, 11, 0), overall_score=30,
    )
    db.add(biz)
    db.commit()
    db.refresh(biz)
    _add_results(db, biz, [(9, "h9")], sev=Severity.ERROR)

    entries = ds._period_entries(db, start, end)
    assert len(entries) == 1                        # 业务任务不另立逐日项
    e = entries[0]
    assert e["avg_score"] == 90.0                   # 业务分 30 不混入均值
    assert e["total_reports"] == 1                  # 仅计有模板归属的任务
    assert e["total_issues"] == 1                   # 业务 ERROR 结果不计
    assert e["total_hosts"] == 1                    # 业务结果主机不计


def test_category_aggregation_excludes_business_tasks(db):
    """M11：分类分析同源过滤——业务巡检结果不得混入设备分类统计。"""
    from app.services.category_aggregator import aggregate_by_category

    t1 = _task(db, 1, "交易", datetime(2026, 9, 8, 10, 0), 90)
    _add_results(db, t1, [(1, "web-01")], sev=Severity.ERROR)   # cpu_usage → performance
    biz = InspectionTask(
        template_id=None, template_name="核心业务链", scope="business",
        status=TaskStatus.COMPLETED, started_at=datetime(2026, 9, 8, 10, 55),
        finished_at=datetime(2026, 9, 8, 11, 0), overall_score=30,
    )
    db.add(biz)
    db.commit()
    db.refresh(biz)
    db.add(InspectionResult(
        task_id=biz.id, host_id=9, host_name="biz-node-01",
        check_type="zabbix_item", check_name="订单延迟",
        current_value="unavailable", unit="", severity=Severity.CRITICAL,
    ))
    db.commit()

    cats = aggregate_by_category(db, datetime(2026, 9, 7), datetime(2026, 9, 9))
    assert cats["performance"]["total_checks"] == 1       # 仅设备结果
    assert cats["performance"]["error"] == 1
    assert cats["performance"]["score"] == 30.0           # SEV_SCORE[error]，业务分不混入
    svc = cats["availability"]
    assert svc["total_checks"] == 0                 # 业务 zabbix_item 不混入 service
    assert svc["host_stats"] == [] and svc["top_issues"] == []


# ─── 收件人并集 ─────────────────────────────────────────

def test_collect_recipients_union_dedupe(db):
    db.add(ReportPlan(name="A", template_ids=[1],
                      periods=[{"type": "daily", "send_time": "18:00", "days": []}],
                      enabled=True,
                      notify_method="email", notify_target="ops1@x.com, shared@x.com"))
    db.add(ReportPlan(name="B", template_ids=[2],
                      periods=[{"type": "daily", "send_time": "19:00", "days": []}],
                      enabled=True,
                      notify_method="email", notify_target="shared@x.com, ops2@x.com"))
    db.add(ReportPlan(name="C-禁用", template_ids=[3],
                      periods=[{"type": "daily", "send_time": "19:00", "days": []}],
                      enabled=False,
                      notify_method="email", notify_target="off@x.com"))
    db.add(ReportPlan(name="D-仅IM", template_ids=[4],
                      periods=[{"type": "daily", "send_time": "19:00", "days": []}],
                      enabled=True,
                      notify_method="wechat", notify_target="boss@x.com"))
    db.add(SystemSetting(key="global_digest_recipients", value="cto@x.com, shared@x.com"))
    db.commit()
    got = ds._collect_recipients(db)
    assert got == ["ops1@x.com", "shared@x.com", "ops2@x.com", "cto@x.com"]


# ─── 周报直聚生成（判重/覆盖重建/无数据） ───────────────

async def _run_period(db, period: str, manual: bool = False):
    return await ds.run_digest_pipeline(db, period, manual=manual)


def test_run_weekly_create_skip_and_rebuild(db):
    now = datetime(2026, 9, 14, 0, 30)                       # 周一
    real = _frozen_module_dt(now)
    try:
        start, _ = ds._trend_window("weekly", now)
        t1 = _task(db, 1, "交易", (start + timedelta(days=1)).replace(hour=10), 88, warn=2)
        _add_results(db, t1, [(1, "h1"), (2, "h2")])
        # 上周同期任务：环比输入用（不影响本期逐日序列）
        _task(db, 1, "交易", (start - timedelta(days=1)).replace(hour=10), 90)
        db.commit()

        d = asyncio.run(_run_period(db, "weekly"))
        assert d is not None and d.plan_id == 0
        assert d.period_type == "weekly" and d.biz_date == start.date()
        assert d.total_reports == 1                       # 1 个有数据的天
        assert d.total_issues == 2 and d.total_hosts == 2
        assert d.overall_avg_score == 88.0
        assert d.child_ids == []                          # 逐日不再落库子报告
        assert d.status == "success" and "AI 分析暂不可用" in d.ai_overview
        assert len(d.trend_json) == 1 and d.trend_json[0]["avg_score"] == 88.0
        assert "综合巡检周报" in d.report_html and "统计天数" in d.report_html

        # 调度重入：判重跳过，返回既有行
        again = asyncio.run(_run_period(db, "weekly"))
        assert again.id == d.id
        assert db.query(DigestReport).filter(DigestReport.plan_id == 0).count() == 1

        # 手动：覆盖重建，仍只有一份（SQLite 无 AUTOINCREMENT 时主键可能复用，
        # 以「库内仅一份 + 仍归属同业务日」为判定）
        d2 = asyncio.run(_run_period(db, "weekly", manual=True))
        assert d2 is not None and d2.biz_date == start.date()
        assert db.query(DigestReport).filter(DigestReport.plan_id == 0).count() == 1
    finally:
        ds.datetime = real


def test_run_monthly_generates_from_previous_month(db):
    now = datetime(2026, 9, 14, 0, 30)
    real = _frozen_module_dt(now)
    try:
        start, _ = ds._trend_window("monthly", now)   # 2026-08-01 ~ 2026-09-01
        assert start.month == 8
        t1 = _task(db, 1, "交易", (start + timedelta(days=2)).replace(hour=9), 81, warn=1)
        _add_results(db, t1, [(1, "h1")])
        t2 = _task(db, 2, "DB", (start + timedelta(days=20)).replace(hour=9), 66)
        _add_results(db, t2, [(2, "h2"), (3, "h3")])
        # 窗口外（9 月任务）不入选
        _task(db, 1, "交易", now - timedelta(hours=1), 99)
        db.commit()

        d = asyncio.run(_run_period(db, "monthly"))
        assert d is not None and d.period_type == "monthly"
        assert d.biz_date == date(2026, 8, 1)
        assert d.total_reports == 2                       # 2 个有数据的天
        assert d.total_issues == 3
        assert len(d.trend_json) == 2
    finally:
        ds.datetime = real


def test_run_period_no_data_returns_none(db):
    now = datetime(2026, 9, 14, 0, 30)
    real = _frozen_module_dt(now)
    try:
        assert asyncio.run(_run_period(db, "weekly")) is None
        assert asyncio.run(_run_period(db, "monthly")) is None
    finally:
        ds.datetime = real


def test_pipeline_rejects_daily(db):
    with pytest.raises(ValueError, match="全局日报已下线"):
        asyncio.run(_run_period(db, "daily"))


# ─── 列表双轨过滤（v1.9.0：全局日报行默认隐藏，可显式查存量） ───

def test_list_digests_scope_and_daily_hidden(db):
    from app.routers.periodic_reports import list_digests
    now = datetime(2026, 9, 8, 18, 0)
    db.add(DigestReport(period_type="weekly", plan_id=0, date_start=now, date_end=now,
                        biz_date=now.date(), status="success"))
    db.add(DigestReport(period_type="daily", plan_id=0, date_start=now, date_end=now,
                        biz_date=now.date(), status="success"))          # 存量全局日报
    db.add(DigestReport(period_type="daily", plan_id=3, plan_name="历史任务",
                        date_start=now, date_end=now,
                        biz_date=now.date(), status="success"))          # 计划日报
    db.commit()
    g = list_digests(None, None, None, "global", None, 50, 0, db=db, _user=None)
    assert [x["period_type"] for x in g["items"]] == ["weekly"]          # 全局日报行隐藏
    gd = list_digests("daily", None, None, "global", None, 50, 0, db=db, _user=None)
    assert [x["period_type"] for x in gd["items"]] == ["daily"]          # 显式过滤仍可查存量
    assert gd["items"][0]["plan_id"] == 0
    p = list_digests(None, None, None, "plan", None, 50, 0, db=db, _user=None)
    assert [x["plan_id"] for x in p["items"]] == [3]                     # 计划日报不受影响
    assert p["items"][0]["plan_name"] == "历史任务"                      # 计划删除后仍返回名称快照
    p3 = list_digests(None, None, None, "plan", 3, 50, 0, db=db, _user=None)
    assert [x["plan_id"] for x in p3["items"]] == [3]
    a = list_digests(None, None, None, "all", None, 50, 0, db=db, _user=None)
    assert a["total"] == 2                                               # all 也隐藏全局日报行


def test_list_digests_date_filter_uses_inclusive_report_window(db):
    from app.routers.periodic_reports import list_digests
    db.add_all([
        DigestReport(
            period_type="daily", plan_id=3, plan_name="日任务",
            date_start=datetime(2026, 9, 8, 0, 0),
            date_end=datetime(2026, 9, 9, 0, 0),
            biz_date=date(2026, 9, 8), status="success",
        ),
        DigestReport(
            period_type="weekly", plan_id=0, plan_name="",
            date_start=datetime(2026, 9, 7, 0, 0),
            date_end=datetime(2026, 9, 14, 0, 0),
            biz_date=date(2026, 9, 7), status="success",
        ),
        DigestReport(
            period_type="monthly", plan_id=0, plan_name="",
            date_start=datetime(2026, 8, 1, 0, 0),
            date_end=datetime(2026, 9, 1, 0, 0),
            biz_date=date(2026, 8, 1), status="success",
        ),
    ])
    db.commit()

    def _types(start, end):
        res = list_digests(
            None, start, end, "all", None, 50, 0, db=db, _user=None)
        return sorted(x["period_type"] for x in res["items"])

    # 按报告包含末日（report day）过滤：周日命中周报，排他边界周一不命中。
    assert _types("2026-09-13", "2026-09-13") == ["weekly"]
    assert _types("2026-09-14", "2026-09-14") == []
    assert _types("2026-09-07", "2026-09-13") == ["daily", "weekly"]
    # 日报按 report day 命中，排他边界 09-09 不命中。
    assert _types("2026-09-08", "2026-09-08") == ["daily"]
    assert _types("2026-09-09", "2026-09-09") == []
    # 月报覆盖 08-31，不覆盖 09-01。
    assert _types("2026-08-31", "2026-08-31") == ["monthly"]
    assert _types("2026-09-01", "2026-09-01") == []


def test_list_digests_marks_chain_node_count(db):
    """业务链报告返回 chain + 节点数，列表列头/数值不再按模板覆盖数展示。"""
    from app.routers.periodic_reports import list_digests
    now = datetime(2026, 9, 8, 18, 0)
    plan = ReportPlan(name="支付链路日报", target_type="chain", chain_id=1,
                      template_ids=[], periods=[])
    db.add(plan)
    db.commit()
    db.add(DigestReport(
        period_type="daily", plan_id=plan.id, plan_name=plan.name,
        date_start=now, date_end=now, biz_date=now.date(), status="success",
        total_reports=1, total_hosts=2, total_issues=1,
        trend_json=[{"node_id": 1, "name": "支付网关", "host_name": "gw-01", "status": "critical"},
                    {"node_id": 2, "name": "数据库主机", "host_name": "db-01", "status": "healthy"}],
    ))
    db.commit()
    items = list_digests(None, None, None, "plan", plan.id, 50, 0, db=db, _user=None)["items"]
    assert items[0]["target_type"] == "chain" and items[0]["object_count"] == 2


def test_list_plan_report_groups(db):
    from app.routers.periodic_reports import list_plan_report_groups
    now = datetime(2026, 9, 8, 18, 0)
    plan = ReportPlan(name="当前计划", template_ids=[], periods=[])
    db.add(plan)
    db.commit()
    # 已删除计划的历史报告先插入，使当前计划成为最近有报告的分组
    for period_type in ("weekly", "daily"):
        db.add(DigestReport(period_type=period_type, plan_id=99, plan_name="已删除计划",
                            date_start=now, date_end=now, biz_date=now.date(),
                            status="success"))
    db.flush()
    for i in range(7):
        biz = now.date() - timedelta(days=i)
        db.add(DigestReport(period_type="daily", plan_id=plan.id, plan_name="旧快照名",
                            date_start=now, date_end=now, biz_date=biz,
                            status="success", overall_avg_score=80 + i,
                            total_reports=2, total_issues=i, total_hosts=4))
    db.add(DigestReport(period_type="weekly", plan_id=0, date_start=now, date_end=now,
                        biz_date=now.date(), status="success"))
    db.commit()

    res = list_plan_report_groups(plan_id=None, per_plan=3, db=db, _user=None)
    assert res["total"] == 2 and res["per_plan"] == 3
    assert [g["plan_id"] for g in res["items"]] == [plan.id, 99]
    cur = res["items"][0]
    assert cur["plan_name"] == "当前计划" and cur["is_deleted"] is False
    assert cur["total"] == 7 and len(cur["recent"]) == 3
    ids = [r["id"] for r in cur["recent"]]
    assert ids == sorted(ids, reverse=True)
    assert cur["latest"]["id"] == ids[0] and cur["latest"]["overall_avg_score"] == 86
    old = res["items"][1]
    assert old["plan_name"] == "已删除计划" and old["is_deleted"] is True
    assert old["total"] == 2

    only_old = list_plan_report_groups(plan_id=99, per_plan=1, db=db, _user=None)
    assert [g["plan_id"] for g in only_old["items"]] == [99]
    assert len(only_old["items"][0]["recent"]) == 1


def test_delete_plan_reports_single_and_batch(db):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from app.routers.periodic_reports import (
        BatchDeleteRequest, batch_delete_digests, delete_digest,
    )
    now = datetime(2026, 9, 8, 18, 0)
    for i in range(3):
        db.add(DigestReport(period_type="daily", plan_id=11, plan_name="计划A",
                            date_start=now, date_end=now,
                            biz_date=now.date() - timedelta(days=i), status="success"))
    db.add(DigestReport(period_type="weekly", plan_id=0, plan_name="全局",
                        date_start=now, date_end=now, biz_date=now.date(), status="success"))
    db.commit()
    rows = db.query(DigestReport).filter(DigestReport.plan_id == 11).order_by(DigestReport.id).all()
    user = SimpleNamespace(sub="tester")

    assert delete_digest(rows[0].id, db=db, _user=user, _r=None) == {"success": True}
    assert db.query(DigestReport).filter(DigestReport.id == rows[0].id).first() is None
    with pytest.raises(HTTPException) as exc:
        delete_digest(999999, db=db, _user=user, _r=None)
    assert exc.value.status_code == 404

    res = batch_delete_digests(
        BatchDeleteRequest(ids=[rows[1].id, rows[2].id, 999999]),
        db=db, _user=user, _r=None,
    )
    assert res == {"deleted": 2}
    assert db.query(DigestReport).filter(DigestReport.plan_id == 11).count() == 0
    assert db.query(DigestReport).filter(DigestReport.plan_id == 0).count() == 1
    assert batch_delete_digests(BatchDeleteRequest(ids=[]), db=db, _user=user, _r=None) == {"deleted": 0}
    assert db.query(AuditLog).filter(AuditLog.action == "digest_delete").count() == 1
    assert db.query(AuditLog).filter(AuditLog.action == "digest_batch_delete").count() == 1
# ─── v1.8.0 今日报告发送状态总览（v1.9.0 起仅计划轨） ───

def test_digests_overview_no_global_daily(db, monkeypatch):
    # v1.9.1：冻结概览时钟（_today），消除午夜跨天执行导致的间歇性翻转
    from app.routers import periodic_reports
    fixed = __import__("datetime").date(2026, 9, 9)   # 周三
    monkeypatch.setattr(periodic_reports, "_today", lambda: fixed)
    from app.routers.periodic_reports import digests_overview
    today = periodic_reports._today()
    assert today == fixed
    dow = today.weekday()                       # 0=周一
    db.add(ReportPlan(name="每天发", template_ids=[1],
                      periods=[{"type": "daily", "send_time": "18:30", "days": []}],
                      enabled=True))
    db.add(ReportPlan(name="周头发", template_ids=[2],
                      periods=[{"type": "weekly", "send_time": "09:00",
                                "days": [(dow + 1) % 7]}], enabled=True))   # 明天发，今天不应发
    db.add(ReportPlan(name="停用", template_ids=[3],
                      periods=[{"type": "daily", "send_time": "10:00", "days": []}],
                      enabled=False))
    db.add(ScheduleJob(name="j1", template_id=1, enabled=True))
    db.add(DigestReport(period_type="daily", plan_id=1, date_start=datetime.now(),
                        date_end=datetime.now(), biz_date=today, status="success"))
    db.commit()
    res = digests_overview(db=db, _user=None)
    assert res["plans_enabled"] == 2 and res["jobs_enabled"] == 1
    assert [e["name"] for e in res["expected_today"]] == ["每天发"]
    assert res["expected_today"][0]["sent"] is True
    assert res["sent_today"] == 1
    assert "global_daily" not in res              # 全局日报已下线，概览不再含该状态


def test_digests_overview_marks_send_failed(db, monkeypatch):
    from app.routers import periodic_reports
    fixed = date(2026, 9, 9)
    monkeypatch.setattr(periodic_reports, "_today", lambda: fixed)
    plan = ReportPlan(
        name="失败计划", template_ids=[1],
        periods=[{"type": "daily", "send_time": "18:30", "days": []}],
        enabled=True,
    )
    db.add(plan)
    db.flush()
    db.add(DigestReport(
        period_type="daily", plan_id=plan.id,
        date_start=datetime(2026, 9, 9), date_end=datetime(2026, 9, 10),
        biz_date=fixed, status="send_failed",
    ))
    db.commit()
    res = periodic_reports.digests_overview(db=db, _user=None)
    assert res["expected_today"][0]["sent"] is False
    assert res["expected_today"][0]["failed"] is True
    assert res["sent_today"] == 0 and res["failed_today"] == 1


def test_category_aggregation_unknown_and_threshold(db):
    """未知结果保留为独立分类计数；异常 Top 项携带格式化阈值。"""
    from app.services.category_aggregator import aggregate_by_category

    t = _task(db, 1, "交易", datetime(2026, 9, 8, 10, 0), 60, warn=1)
    db.add(InspectionResult(
        task_id=t.id, host_id=1, host_name="h1", check_type="cpu_usage",
        check_name="CPU 使用率", current_value="82", unit="%",
        warning_threshold="gt 80", error_threshold="gt 90",
        severity=Severity.WARNING,
    ))
    db.add(InspectionResult(
        task_id=t.id, host_id=2, host_name="h2", check_type="memory_usage",
        check_name="内存使用率", current_value="stale", unit="%",
        severity=Severity.UNKNOWN,
    ))
    db.commit()

    cats = aggregate_by_category(db, datetime(2026, 9, 7), datetime(2026, 9, 9))
    infra = cats["performance"]
    assert infra["unknown"] == 1 and infra["healthy"] == 0
    assert infra["score"] == 55.0            # (60 + 50) / 2，未知不按健康计
    assert infra["top_issues"][0]["threshold"] == "gt 80%"
