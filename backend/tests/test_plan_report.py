"""v1.5.0 P2 计划报告管线单元测试。

覆盖：cron 错峰编排、统计窗口、ensure_plan_jobs 幂等与禁用、
采集（最近一次 completed / 缺失 / 环比 / Top 异常）、生成管线
（判重跳过 / 手动覆盖 / AI 降级 / 无渠道只生成不发）。

与全仓风格一致：内存 SQLite（ATTACH public）+ 直调函数，不触真实调度器/AI/SMTP。
"""

import asyncio
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.models import (
    DigestReport, InspectionResult, InspectionTask, InspectionTemplate,
    ReportPlan, ScheduleJob, Severity, SystemSetting, TaskStatus,
)
from app.services import plan_report_service as prs
from app.services.plan_service import exec_cron_for, ensure_plan_jobs
from app.services.plan_report_service import window_for, _collect, generate_plan_report


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine, tables=[
        InspectionTemplate.__table__, ReportPlan.__table__, DigestReport.__table__,
        ScheduleJob.__table__, InspectionTask.__table__, InspectionResult.__table__,
        SystemSetting.__table__,
    ])
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


def _p(ptype, t="18:30", days=None):
    """周期配置便捷构造：weekly/monthly 缺省 days 时由 normalize_periods 回落默认 [0]/[1]。"""
    return {"type": ptype, "send_time": t, "days": days or []}


def _plan(**kw):
    base = dict(name="核心日报", template_ids=[1], periods=[_p("daily")],
                exec_lead_minutes=60, enabled=True,
                notify_method="", notify_target="")
    base.update(kw)
    return ReportPlan(**base)


def _tpl(db, tid):
    t = InspectionTemplate(id=tid, name=f"模板{tid}", host_group_ids=[1], checks=[])
    db.add(t)
    db.commit()


def _task(db, tid, finished, score=90, status=TaskStatus.COMPLETED, warn=0, err=0, crit=0):
    t = InspectionTask(
        template_id=tid, template_name=f"模板{tid}", status=status,
        started_at=finished - timedelta(minutes=5), finished_at=finished,
        overall_score=score, total_hosts=5,
        warning_count=warn, error_count=err, critical_count=crit,
        healthy_count=10, total_checks=10 + warn + err + crit,
    )
    db.add(t)
    db.commit()
    return t


# ─── cron / 窗口 ────────────────────────────────────────

def test_manual_run_failure_marks_schedule_failed(db):
    """手动执行返回 FAILED 时必须回写调度失败，不能沿用旧逻辑标 success。"""
    from datetime import datetime as now_dt
    from app.services.inspection_service import run_inspection_with_notify

    job = ScheduleJob(name="计划执行·模板1", template_id=1,
                      schedule_type="cron", cron_expression="0 8 * * *", enabled=True)
    db.add(job)
    db.commit()
    db.refresh(job)

    failed = _task(db, 1, now_dt.now() - timedelta(minutes=1),
                   status=TaskStatus.FAILED)
    failed.error_message = "zabbix timeout"
    db.commit()
    asyncio.run(run_inspection_with_notify(db, None, None, failed, job.id))
    db.refresh(job)
    assert job.last_run_status == "failed"
    assert job.last_run_error == "zabbix timeout"
    assert failed.schedule_job_id == job.id and failed.trigger_type == "scheduled"

    ok = _task(db, 1, now_dt.now())
    asyncio.run(run_inspection_with_notify(db, None, None, ok, job.id))
    db.refresh(job)
    assert job.last_run_status == "success"
    assert job.last_run_error is None


def test_exec_cron_lead_and_stagger():
    p = _plan(periods=[_p("daily", "18:30")], exec_lead_minutes=60)
    assert exec_cron_for(p, 0) == "30 17 * * *"
    assert exec_cron_for(p, 1) == "32 17 * * *"
    assert exec_cron_for(p, 2) == "34 17 * * *"
    # 跨零点回绕：00:30 发送、提前 60 分钟 → 前一日 23:30（daily 无星期概念，仅取时刻）
    p2 = _plan(periods=[_p("daily", "00:30")], exec_lead_minutes=60)
    assert exec_cron_for(p2, 0) == "30 23 * * *"


def test_exec_cron_stagger_never_after_send():
    """模板多/提前量小时，错峰偏移封顶到发送前 1 分钟，不能排到发送之后。"""
    p = _plan(periods=[_p("daily", "18:30")], exec_lead_minutes=5)
    assert exec_cron_for(p, 0) == "25 18 * * *"
    assert exec_cron_for(p, 1) == "27 18 * * *"
    assert exec_cron_for(p, 2) == "29 18 * * *"
    assert exec_cron_for(p, 3) == "29 18 * * *"
    # 跨零点：封顶偏移落在发送日当天零点后，仍在发送前；未封顶的前序模板仍前移一天
    w = _plan(periods=[_p("weekly", "00:02", [0])], exec_lead_minutes=5)
    assert exec_cron_for(w, 0) == "57 23 * * sun"
    assert exec_cron_for(w, 2) == "1 0 * * mon"


def test_exec_cron_weekly_monthly():
    w = _plan(periods=[_p("weekly")])                # days 缺省 → 回落 [0] 周一
    assert exec_cron_for(w, 0).endswith("* * mon")
    m = _plan(periods=[_p("monthly", days=[5])])
    assert exec_cron_for(m, 0).startswith("30 17 5 * *")


def test_exec_cron_cross_midnight_shifts_day():
    """评审 M2：跨零点执行落在前一日——weekly 星期前移一天、monthly 日期前移一天。"""
    lead = dict(exec_lead_minutes=60)
    w = _plan(periods=[_p("weekly", "00:30")], **lead)        # 周一发送 → 周日 23:30 执行
    assert exec_cron_for(w, 0) == "30 23 * * sun"
    w2 = _plan(periods=[_p("weekly", "00:30", [6])], **lead)  # 周日发送 → 周六 23:30 执行
    assert exec_cron_for(w2, 0) == "30 23 * * sat"
    m = _plan(periods=[_p("monthly", "00:30", [5])], **lead)  # 5 号发送 → 4 号 23:30 执行
    assert exec_cron_for(m, 0) == "30 23 4 * *"
    # 不回绕不移位
    w3 = _plan(periods=[_p("weekly", "18:30", [2])], **lead)
    assert exec_cron_for(w3, 0) == "30 17 * * wed"


def test_validate_plan_schedule_rejects_unschedulable():
    """评审 M2：monthly 1 号 + 跨零点需执行于上月最后一天，cron 无法表达 → 保存拒绝。"""
    from app.services.plan_service import validate_plan_schedule
    v = lambda periods, target="templates", lead=60: validate_plan_schedule(periods, target, lead)
    err = v([_p("monthly", "00:30", [1, 15])])
    assert err and "跨零点" in err
    assert v([_p("monthly", "00:30", [2, 15])]) is None
    # days 缺省 → monthly 回落默认 [1] → 同样拒绝
    assert v([_p("monthly", "00:30")])
    # daily/weekly 跨零点已被窗口与 cron 正确处理 → 放行
    assert v([_p("daily", "00:30")]) is None
    assert v([_p("weekly", "00:30", [0])]) is None
    # 不回绕 → 放行
    assert v([_p("monthly", "08:00", [1])]) is None
    # chain 无独立执行任务（巡检内联触发）→ 不受限
    assert v([_p("monthly", "00:30", [1])], target="chain") is None
    # v1.11.0 多周期：逐个已选 monthly 周期检查（daily 放行不豁免 monthly）
    assert v([_p("daily", "08:00"), _p("monthly", "00:30", [1])])


def test_window_for_periods():
    now = datetime(2026, 9, 8, 18, 30)          # 周二
    # daily=当前自然日（日报使用当天数据），biz_date 仍=发送日
    s, e, b = window_for(_plan(periods=[_p("daily")]), now)
    assert (s, e, b) == (datetime(2026, 9, 7, 0, 0), datetime(2026, 9, 8, 0, 0), date(2026, 9, 8))
    # M1：计划周/月报与全局轨统一为“上一完整自然周期”，biz_date 仍=发送日
    s, e, b = window_for(_plan(periods=[_p("weekly")]), now)
    assert (s, e, b) == (datetime(2026, 8, 31, 0, 0), datetime(2026, 9, 7, 0, 0), date(2026, 9, 8))
    s, e, b = window_for(_plan(periods=[_p("monthly")]), now)
    assert (s, e, b) == (datetime(2026, 8, 1, 0, 0), datetime(2026, 9, 1, 0, 0), date(2026, 9, 8))


def test_window_for_cross_midnight():
    """评审 M2：跨零点执行（00:30 发送 / lead 60 → 前一日 23:30 执行）窗口锚定执行所属周期。"""
    # weekly：周一 00:30 发送 → 锚点周日 23:30 属上周 → 完整周期 [上周一, 本周一)
    s, e, b = window_for(_plan(periods=[_p("weekly")]), datetime(2026, 9, 14, 0, 30))
    assert (s, e, b) == (datetime(2026, 9, 7, 0, 0), datetime(2026, 9, 14, 0, 0), date(2026, 9, 14))
    # monthly：1 号 00:30 发送 → 锚点上月末 → 完整上月
    s, e, b = window_for(_plan(periods=[_p("monthly")]), datetime(2026, 10, 1, 0, 30))
    assert (s, e, b) == (datetime(2026, 9, 1, 0, 0), datetime(2026, 10, 1, 0, 0), date(2026, 10, 1))
    # daily：取报告日前一完整自然日（[D-1, D)）
    s, e, b = window_for(_plan(periods=[_p("daily")]), datetime(2026, 9, 15, 0, 30))
    assert (s, e) == (datetime(2026, 9, 14, 0, 0), datetime(2026, 9, 15, 0, 0))


def test_exec_cron_multi_send_days():
    """v1.6.0 多发送日：每周三、五 → cron dow=wed,fri。"""
    from app.services.plan_service import cycle_send_trigger
    w = _plan(periods=[_p("weekly", days=[2, 4])])
    assert exec_cron_for(w, 0) == "30 17 * * wed,fri"
    trig = cycle_send_trigger({"type": "weekly", "send_time": "18:30", "days": [2, 4]})
    assert "wed,fri" in str(trig)
    m = _plan(periods=[_p("monthly", days=[1, 15])])
    assert exec_cron_for(m, 1) == "32 17 1,15 * *"


def test_multi_day_same_period_two_reports(db):
    """同一周期内两个发送日各发一份：判重键=发送日，互不冲突且为周期累计口径。"""
    _tpl(db, 1)
    now_wed = datetime(2026, 9, 9, 18, 30)      # 周三
    now_fri = datetime(2026, 9, 11, 18, 30)     # 周五（同周）
    # M1：周报固定取上一完整自然周（8/31~9/7），数据落在该完整周内
    _task(db, 1, datetime(2026, 9, 2, 17, 30), score=90)
    _task(db, 1, datetime(2026, 9, 4, 17, 30), score=85)
    p = _plan(periods=[_p("weekly", days=[2, 4])])
    db.add(p); db.commit()
    d1 = asyncio.run(generate_plan_report(db, p, now=now_wed))
    d2 = asyncio.run(generate_plan_report(db, p, now=now_fri))
    assert d1 is not None and d2 is not None
    assert d1.biz_date == date(2026, 9, 9) and d2.biz_date == date(2026, 9, 11)
    # 均为上一完整自然周窗口
    assert d1.date_start == datetime(2026, 8, 31, 0, 0) and d2.date_start == datetime(2026, 8, 31, 0, 0)
    # 第二份取窗口内最近一次（85）
    assert d2.overall_avg_score == 85


# ─── 执行任务编排 ───────────────────────────────────────

def test_ensure_plan_jobs_create_update_disable(db):
    _tpl(db, 1); _tpl(db, 2); _tpl(db, 3)
    p = _plan(template_ids=[1, 2])
    jobs = ensure_plan_jobs(db, p)
    assert len(jobs) == 2 and all(j.plan_id == p.id and j.enabled for j in jobs)
    assert {j.template_id for j in jobs} == {1, 2}
    # 幂等：再次编排不新建
    ids = [j.id for j in jobs]
    jobs2 = ensure_plan_jobs(db, p)
    assert sorted(j.id for j in jobs2) == sorted(ids)
    # 模板变更：3 加入 → 1 移除（旧任务标记 retire_pending 再跑一个周期，3 新建）
    p.template_ids = [2, 3]
    db.commit()
    jobs3 = ensure_plan_jobs(db, p)
    assert {j.template_id for j in jobs3} == {2, 3}
    removed = db.query(ScheduleJob).filter(ScheduleJob.template_id == 1).first()
    assert removed is not None and removed.enabled and removed.retire_pending


# ─── 采集 ───────────────────────────────────────────────

def test_collect_latest_missing_delta(db):
    _tpl(db, 1); _tpl(db, 2)
    noon = datetime(2026, 9, 8, 12, 0)
    _task(db, 1, datetime(2026, 9, 8, 9, 0), score=80)      # 早间
    _task(db, 1, datetime(2026, 9, 8, 10, 0), score=92)     # 取最近一次
    _task(db, 1, datetime(2026, 9, 8, 10, 30), score=92, status=TaskStatus.FAILED)  # 失败不算
    # 上周期（当天窗口前置 12h）：模板1 有 08-31 22:00 数据
    _task(db, 1, datetime(2026, 9, 7, 23, 0), score=85)
    p = _plan(template_ids=[1, 2])
    snap = _collect(db, p, datetime(2026, 9, 8, 0, 0), noon)
    assert snap["missing"] == ["模板2"]                      # 模板2 当天没跑 → 缺失
    r = snap["rows"][0]
    assert r["score"] == 92 and r["run_at"].endswith("10:00")
    assert r["delta"] == 7.0                                 # 92 - 85
    assert snap["totals"]["avg_score"] == 92.0
    assert snap["totals"]["total_hosts"] == 5


def test_collect_weekly_and_monthly_period_series(db):
    """周/月报采集补充逐日/按周走势、执行次数与自然周期上期对照。"""
    _tpl(db, 1)
    _task(db, 1, datetime(2026, 8, 31, 10, 0), score=86)
    _task(db, 1, datetime(2026, 9, 7, 10, 0), score=80, warn=1)
    _task(db, 1, datetime(2026, 9, 8, 10, 0), score=90)
    p = _plan(template_ids=[1])

    weekly = _collect(db, p, datetime(2026, 9, 7), datetime(2026, 9, 14), "weekly")
    assert weekly["run_count"] == 2
    assert weekly["rows"][0]["runs"] == 2
    assert [e["date"] for e in weekly["daily_series"]] == ["2026-09-07", "2026-09-08"]
    assert weekly["daily_series"][0]["runs"] == 1
    assert weekly["daily_series"][0]["total_issues"] == 1
    assert weekly["prev_period"]["avg_score"] == 86.0
    assert weekly["totals"]["run_count"] == 2

    monthly = _collect(db, p, datetime(2026, 9, 1), datetime(2026, 10, 1), "monthly")
    assert monthly["weekly_series"] == [{
        "week_start": "2026-09-07", "date": "2026-09-07", "days": 2,
        "avg_score": 85.0, "total_issues": 1, "critical": 0,
        "covered_templates": 1, "runs": 2,
    }]
    # 月报上期取上一自然月（8 月），而非等长 30 天窗口
    assert monthly["prev_period"]["avg_score"] == 86.0
    assert monthly["prev_period"]["covered"] == 1


def test_top_issues_severity_order(db):
    _tpl(db, 1)
    t = _task(db, 1, datetime(2026, 9, 8, 10, 0), warn=2)
    for sev, host in ((Severity.WARNING, "h1"), (Severity.CRITICAL, "h2"), (Severity.ERROR, "h3")):
        db.add(InspectionResult(task_id=t.id, host_id=1, host_name=host,
                                check_type="cpu_usage", check_name="CPU 使用率",
                                current_value="95", unit="%",
                                warning_threshold="gt 80", error_threshold="gt 90",
                                severity=sev))
    db.commit()
    tops = prs._top_issues(db, [t.id])
    assert [x["host"] for x in tops] == ["h2", "h3", "h1"]
    assert tops[0]["value"] == "95%"
    assert tops[0]["threshold"] == "gt 90%"
    assert next(x for x in tops if x["host"] == "h1")["threshold"] == "gt 80%"


# ─── 生成管线（端到端）──────────────────────────────────

def _gen(db, p, now=None, manual=False):
    return asyncio.run(generate_plan_report(db, p, now=now, manual=manual))


def test_generate_skip_duplicate_and_manual_override(db):
    _tpl(db, 1)
    # daily 窗口=前一日 → 任务种在 9/7（now=9/8 18:30 发送）
    _task(db, 1, datetime(2026, 9, 7, 10, 0), score=88, warn=1, crit=1)
    p = _plan()
    db.add(p); db.commit(); db.refresh(p)
    now = datetime(2026, 9, 8, 18, 30)

    d1 = _gen(db, p, now)
    assert d1 is not None and d1.plan_id == p.id and d1.biz_date == date(2026, 9, 8)
    assert d1.plan_name == "核心日报"
    assert d1.status == "success" and d1.overall_avg_score == 88
    # 调度重入：同日判重跳过
    assert _gen(db, p, now) is None
    # 手动：覆盖重建，旧行删除（id 可能复用，断言仅存一份且内容新鲜）
    d2 = _gen(db, p, now, manual=True)
    assert d2 is not None
    assert db.query(DigestReport).filter(DigestReport.plan_id == p.id).count() == 1


def test_generate_fallback_ai_and_no_channel(db):
    _tpl(db, 1)
    _task(db, 1, datetime(2026, 9, 8, 10, 0))
    p = _plan()
    db.add(p); db.commit()
    d = _gen(db, p, datetime(2026, 9, 8, 18, 30))
    # 未配置 AI（ai_enabled != true）→ 静态降级文案；未配置渠道 → 不发不 snapshot
    assert "AI 分析暂不可用" in d.ai_overview
    assert d.notify_snapshot == []
    assert "核心日报" in d.report_html
    # v1.6.4 乱码修复：导出文件必须自带完整文档头与 charset 声明（本地打开无 HTTP 头）
    assert d.report_html.lstrip().startswith("<!DOCTYPE html>")
    assert '<meta charset="utf-8">' in d.report_html


def test_generate_all_missing_still_produces(db):
    _tpl(db, 1)
    p = _plan(template_ids=[1])
    db.add(p); db.commit()
    d = _gen(db, p, datetime(2026, 9, 8, 18, 30))     # 当天无任何任务
    assert d is not None and d.status == "success"
    assert "未执行或执行失败" in d.report_html          # 缺失红色警示，不静默
    assert "模板1" in d.ai_overview                     # 降级文案含缺失清单


def test_generate_send_email_failure_not_blocking(db, monkeypatch):
    _tpl(db, 1)
    _task(db, 1, datetime(2026, 9, 8, 10, 0))
    p = _plan(notify_method="email", notify_target="ops@a.com")
    db.add(p); db.commit()
    # SMTP 未配置（SystemSetting 空）→ 发送失败不阻断落库；M3：标记 send_failed
    d = _gen(db, p, datetime(2026, 9, 8, 18, 30))
    assert d is not None and d.notify_snapshot == []
    assert d.status == "send_failed"


# ─── v1.6.3 回归：删除计划外键阻塞 / ScheduleOut 缺 plan_id ───

def test_schedule_out_exposes_plan_id():
    # 前端行内展开按 plan_id 分组，响应模型必须携带该字段
    from app.schemas.schedules import ScheduleOut
    assert "plan_id" in ScheduleOut.model_fields


def test_delete_plan_detaches_jobs(db):
    # 删除计划：执行任务摘离为独立任务（禁用+plan_id 置空），不再触发外键 500
    from app.models.models import ScheduleType
    from app.routers import report_plans as rp
    user = type("TP", (), {"sub": "admin", "role": "admin", "pv": 0})()
    _tpl(db, 1)
    p = ReportPlan(name="删除测试", template_ids=[1], periods=[_p("daily")],
                   enabled=True)
    db.add(p)
    db.commit()
    job = ScheduleJob(name="删除测试·模板1", template_id=1, plan_id=p.id,
                      schedule_type=ScheduleType.CRON, cron_expression="30 17 * * *",
                      enabled=True)
    db.add(job)
    db.commit()
    pid = p.id

    res = asyncio.run(rp.delete_plan(pid, db=db, user=user, _r=user))
    assert res == {"message": "已删除"}
    db.expire_all()
    assert db.query(ReportPlan).filter(ReportPlan.id == pid).count() == 0
    j = db.query(ScheduleJob).filter(ScheduleJob.id == job.id).first()
    assert j is not None and not j.enabled and j.plan_id is None   # 摘离而非删除，保执行历史


# ─── v1.7.0 全局报告调度可配置（v1.9.0 起仅周报/月报） ───

def test_digest_job_specs_default_and_custom():
    from app.services.scheduler_service import digest_job_specs
    from app.routers.settings.core import DEFAULT_SETTINGS
    base = {k: DEFAULT_SETTINGS[k] for k in
            ("digest_weekly_day", "digest_weekly_time",
             "digest_monthly_day", "digest_monthly_time")}
    specs = digest_job_specs(base)
    assert [s[0] for s in specs] == ["digest_weekly", "digest_monthly"]   # 全局日报已下线
    assert "day_of_week='mon'" in str(specs[0][2]) and "hour='8'" in str(specs[0][2])
    assert "day='1'" in str(specs[1][2]) and "hour='8'" in str(specs[1][2])
    # 自定义：周报周四 08:15、月报 15 号 09:00
    got = digest_job_specs({**base,
                            "digest_weekly_day": "3", "digest_weekly_time": "08:15",
                            "digest_monthly_day": "15", "digest_monthly_time": "09:00"})
    assert "day_of_week='thu'" in str(got[0][2]) and "hour='8'" in str(got[0][2])
    assert "day='15'" in str(got[1][2]) and "hour='9'" in str(got[1][2])
    # 非法值回落/clamp，不抛异常（月日越界钳制到 28）
    junk = digest_job_specs({**base, "digest_weekly_day": "x",
                             "digest_monthly_day": "99", "digest_weekly_time": "bad"})
    assert "day_of_week='mon'" in str(junk[0][2])
    assert "day='28'" in str(junk[1][2])


def test_digest_schedule_validation_on_put():
    import pytest as _pt
    from fastapi import HTTPException
    from app.routers.settings.core import _validate_digest_schedule
    _validate_digest_schedule({"digest_weekly_time": "21:00"})          # ok
    with _pt.raises(HTTPException, match="HH:MM"):
        _validate_digest_schedule({"digest_weekly_time": "25:70"})
    with _pt.raises(HTTPException, match="weekly_day"):
        _validate_digest_schedule({"digest_weekly_day": "7"})
    with _pt.raises(HTTPException, match="monthly_day"):
        _validate_digest_schedule({"digest_monthly_day": "31"})

# ─── v1.11.0 汇总周期多选 ─────────────────────────────────

def test_normalize_periods_tolerant_and_priority():
    """脏/历史数据输出面宽容：非法类型丢弃、缺字段取默认、按优先级 daily>weekly>monthly 排序。"""
    from app.services.plan_service import normalize_periods, effective_period
    p = _plan(periods=[
        {"type": "monthly", "days": [15, 15]},
        {"type": "bogus"},
        "junk",
        {"type": "weekly", "send_time": "09:00", "days": [2, 9, 4]},
        {"type": "daily", "send_time": "bad"},
    ])
    pts = normalize_periods(p)
    assert [x["type"] for x in pts] == ["daily", "weekly", "monthly"]   # 优先级排序、非法项丢弃
    assert pts[0]["send_time"] == "08:00"                               # 非法时刻回落默认
    assert pts[1]["days"] == [2, 4]                                     # 越界发送日过滤
    assert pts[2]["days"] == [15]                                       # 去重
    assert effective_period(p)["type"] == "daily"                       # 最高频周期
    # 空 periods → 回落 daily/08:00（输出面永不 500）
    assert effective_period(_plan(periods=[])) == {"type": "daily", "send_time": "08:00", "days": []}


def test_exec_cron_prefers_highest_frequency_period():
    """多周期并存时执行任务（ScheduleJob）按最高频周期编排。"""
    p = _plan(periods=[{"type": "monthly", "send_time": "09:00", "days": [15]},
                       {"type": "daily", "send_time": "08:00", "days": []}])
    assert exec_cron_for(p, 0) == "0 7 * * *"
    p2 = _plan(periods=[{"type": "monthly", "send_time": "09:00", "days": [15]},
                        {"type": "weekly", "send_time": "08:00", "days": [2, 4]}])
    assert exec_cron_for(p2, 0) == "0 7 * * wed,fri"


def test_multi_period_reports_coexist_and_dedupe(db):
    """多周期同 biz_date 并存不冲突（判重键含 period_type）；重跑同周期轨判重跳过。"""
    _tpl(db, 1)
    now = datetime(2026, 9, 8, 18, 30)
    _task(db, 1, datetime(2026, 9, 8, 10, 0), score=88)
    p = _plan(periods=[{"type": "weekly", "send_time": "18:30", "days": [1]},
                       {"type": "monthly", "send_time": "18:30", "days": [8]},
                       {"type": "daily", "send_time": "08:00", "days": []}])
    db.add(p); db.commit(); db.refresh(p)
    d_daily = asyncio.run(generate_plan_report(db, p, now=now, period_type="daily"))
    d_weekly = asyncio.run(generate_plan_report(db, p, now=now, period_type="weekly"))
    d_monthly = asyncio.run(generate_plan_report(db, p, now=now, period_type="monthly"))
    assert d_daily is not None and d_weekly is not None and d_monthly is not None
    assert d_daily.biz_date == d_weekly.biz_date == d_monthly.biz_date == date(2026, 9, 8)
    # 不带 period_type 重跑 → 取最高频（daily）轨 → 判重跳过；其余轨不受影响
    assert asyncio.run(generate_plan_report(db, p, now=now)) is None
    assert db.query(DigestReport).filter(DigestReport.plan_id == p.id).count() == 3


def test_register_send_jobs_per_period(monkeypatch):
    """发送 job 按周期注册：每个已选周期一个 job（id 带周期后缀）；历史单 job id 先清理。"""
    from app.services import plan_service
    calls = {"added": [], "removed": []}

    class _FakeSched:
        def add_job(self, **kw):
            calls["added"].append(kw["id"])

        def remove_job(self, jid, **kw):
            calls["removed"].append(jid)

    monkeypatch.setattr("app.services.scheduler_service.get_scheduler",
                        lambda: _FakeSched())
    p = _plan(id=7, periods=[{"type": "weekly", "send_time": "09:00", "days": [0]},
                             {"type": "daily", "send_time": "08:00", "days": []}])
    n = plan_service.register_plan_send_job(p)
    assert n == 2 and set(calls["added"]) == {"plan_report_7_daily", "plan_report_7_weekly"}
    assert set(calls["removed"]) == {"plan_report_7", "plan_report_7_daily",
                                     "plan_report_7_weekly", "plan_report_7_monthly"}
    plan_service.unregister_plan_send_job(7)
    assert len(calls["removed"]) == 8   # 4 个 id 全量清理
