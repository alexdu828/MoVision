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


def _plan(**kw):
    base = dict(name="核心日报", template_ids=[1], period_type="daily",
                send_time="18:30", exec_lead_minutes=60, enabled=True,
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

def test_exec_cron_lead_and_stagger():
    p = _plan(send_time="18:30", exec_lead_minutes=60)
    assert exec_cron_for(p, 0) == "30 17 * * *"
    assert exec_cron_for(p, 1) == "32 17 * * *"
    assert exec_cron_for(p, 2) == "34 17 * * *"
    # 跨零点回绕：00:30 发送、提前 60 分钟 → 前一日 23:30（daily 无星期概念，仅取时刻）
    p2 = _plan(send_time="00:30", exec_lead_minutes=60)
    assert exec_cron_for(p2, 0) == "30 23 * * *"


def test_exec_cron_weekly_monthly():
    w = _plan(period_type="weekly", day_of_week=0)   # 周一
    assert exec_cron_for(w, 0).endswith("* * mon")
    m = _plan(period_type="monthly", day_of_month=5)
    assert exec_cron_for(m, 0).startswith("30 17 5 * *")


def test_exec_cron_cross_midnight_shifts_day():
    """评审 M2：跨零点执行落在前一日——weekly 星期前移一天、monthly 日期前移一天。"""
    kw = dict(send_time="00:30", exec_lead_minutes=60)
    w = _plan(period_type="weekly", day_of_week=0, **kw)      # 周一发送 → 周日 23:30 执行
    assert exec_cron_for(w, 0) == "30 23 * * sun"
    w2 = _plan(period_type="weekly", day_of_week=6, **kw)     # 周日发送 → 周六 23:30 执行
    assert exec_cron_for(w2, 0) == "30 23 * * sat"
    m = _plan(period_type="monthly", day_of_month=5, **kw)    # 5 号发送 → 4 号 23:30 执行
    assert exec_cron_for(m, 0) == "30 23 4 * *"
    # 不回绕不移位
    w3 = _plan(period_type="weekly", day_of_week=2, send_time="18:30", exec_lead_minutes=60)
    assert exec_cron_for(w3, 0) == "30 17 * * wed"


def test_validate_plan_schedule_rejects_unschedulable():
    """评审 M2：monthly 1 号 + 跨零点需执行于上月最后一天，cron 无法表达 → 保存拒绝。"""
    from app.services.plan_service import validate_plan_schedule
    base = dict(target_type="templates", send_time="00:30", exec_lead_minutes=60)
    err = validate_plan_schedule(period_type="monthly", day_of_month=[1, 15], **base)
    assert err and "跨零点" in err
    assert validate_plan_schedule(period_type="monthly", day_of_month=[2, 15], **base) is None
    # day_of_month 缺省默认 [1] → 同样拒绝
    assert validate_plan_schedule(period_type="monthly", day_of_month=None, **base)
    # daily/weekly 跨零点已被窗口与 cron 正确处理 → 放行
    assert validate_plan_schedule(period_type="daily", day_of_month=None, **base) is None
    assert validate_plan_schedule(period_type="weekly", day_of_month=None, **base) is None
    # 不回绕 → 放行
    ok = dict(target_type="templates", send_time="08:00", exec_lead_minutes=60)
    assert validate_plan_schedule(period_type="monthly", day_of_month=[1], **ok) is None
    # chain 无独立执行任务（巡检内联触发）→ 不受限
    assert validate_plan_schedule(period_type="monthly", day_of_month=[1],
                                  **dict(base, target_type="chain")) is None


def test_window_for_periods():
    now = datetime(2026, 9, 8, 18, 30)          # 周二
    # v1.10.1 M2：daily=前一自然日（需求语义“日报出前一天”），biz_date 仍=发送日
    s, e, b = window_for(_plan(period_type="daily"), now)
    assert (s, e, b) == (datetime(2026, 9, 7, 0, 0), datetime(2026, 9, 8, 0, 0), date(2026, 9, 8))
    # v1.6.0：计划报告 biz_date 统一=发送日（多发送日各出一份周期累计报告）
    s, e, b = window_for(_plan(period_type="weekly"), now)
    assert s == datetime(2026, 9, 7, 0, 0) and e == now and b == date(2026, 9, 8)   # 窗口本周一，判重发送日
    s, e, b = window_for(_plan(period_type="monthly"), now)
    assert s == datetime(2026, 9, 1, 0, 0) and e == now and b == date(2026, 9, 8)


def test_window_for_cross_midnight():
    """评审 M2：跨零点执行（00:30 发送 / lead 60 → 前一日 23:30 执行）窗口锚定执行所属周期。"""
    # weekly：周一 00:30 发送 → 锚点周日 23:30 属上周 → 完整周期 [上周一, 本周一)
    s, e, b = window_for(_plan(period_type="weekly"), datetime(2026, 9, 14, 0, 30))
    assert (s, e, b) == (datetime(2026, 9, 7, 0, 0), datetime(2026, 9, 14, 0, 0), date(2026, 9, 14))
    # monthly：1 号 00:30 发送 → 锚点上月末 → 完整上月
    s, e, b = window_for(_plan(period_type="monthly"), datetime(2026, 10, 1, 0, 30))
    assert (s, e, b) == (datetime(2026, 9, 1, 0, 0), datetime(2026, 10, 1, 0, 0), date(2026, 10, 1))
    # daily：前一自然日恒正确（23:30 执行天然落入窗口）
    s, e, b = window_for(_plan(period_type="daily"), datetime(2026, 9, 15, 0, 30))
    assert (s, e) == (datetime(2026, 9, 14, 0, 0), datetime(2026, 9, 15, 0, 0))


def test_exec_cron_multi_send_days():
    """v1.6.0 多发送日：每周三、五 → cron dow=wed,fri。"""
    from app.services.plan_service import plan_send_trigger
    w = _plan(period_type="weekly", day_of_week=[2, 4])
    assert exec_cron_for(w, 0) == "30 17 * * wed,fri"
    trig = plan_send_trigger(w)
    assert "wed,fri" in str(trig)
    m = _plan(period_type="monthly", day_of_month=[1, 15])
    assert exec_cron_for(m, 1) == "32 17 1,15 * *"


def test_multi_day_same_period_two_reports(db):
    """同一周期内两个发送日各发一份：判重键=发送日，互不冲突且为周期累计口径。"""
    _tpl(db, 1)
    now_wed = datetime(2026, 9, 9, 18, 30)      # 周三
    now_fri = datetime(2026, 9, 11, 18, 30)     # 周五（同周）
    _task(db, 1, datetime(2026, 9, 9, 17, 30), score=90)
    _task(db, 1, datetime(2026, 9, 11, 17, 30), score=85)
    p = _plan(period_type="weekly", day_of_week=[2, 4])
    db.add(p); db.commit()
    d1 = asyncio.run(generate_plan_report(db, p, now=now_wed))
    d2 = asyncio.run(generate_plan_report(db, p, now=now_fri))
    assert d1 is not None and d2 is not None
    assert d1.biz_date == date(2026, 9, 9) and d2.biz_date == date(2026, 9, 11)
    # 均为本自然周累计窗口
    assert d1.date_start == datetime(2026, 9, 7, 0, 0) and d2.date_start == datetime(2026, 9, 7, 0, 0)
    # 周五那份取的是周五最近一次（85），窗口覆盖周三数据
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
    # 模板变更：3 加入 → 1 移除（1 被禁用、3 新建）
    p.template_ids = [2, 3]
    db.commit()
    jobs3 = ensure_plan_jobs(db, p)
    assert {j.template_id for j in jobs3} == {2, 3}
    removed = db.query(ScheduleJob).filter(ScheduleJob.template_id == 1).first()
    assert removed is not None and not removed.enabled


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


def test_top_issues_severity_order(db):
    _tpl(db, 1)
    t = _task(db, 1, datetime(2026, 9, 8, 10, 0), warn=2)
    for sev, host in ((Severity.WARNING, "h1"), (Severity.CRITICAL, "h2"), (Severity.ERROR, "h3")):
        db.add(InspectionResult(task_id=t.id, host_id=1, host_name=host,
                                check_type="cpu_usage", check_name="CPU 使用率",
                                current_value="95", unit="%", severity=sev))
    db.commit()
    tops = prs._top_issues(db, [t.id])
    assert [x["host"] for x in tops] == ["h2", "h3", "h1"]
    assert tops[0]["value"] == "95%"


# ─── 生成管线（端到端）──────────────────────────────────

def _gen(db, p, now=None, manual=False):
    return asyncio.run(generate_plan_report(db, p, now=now, manual=manual))


def test_generate_skip_duplicate_and_manual_override(db):
    _tpl(db, 1)
    # v1.10.1 M2：daily 窗口=前一自然日 → 任务种在 9/7（now=9/8 18:30 发送）
    _task(db, 1, datetime(2026, 9, 7, 10, 0), score=88, warn=1, crit=1)
    p = _plan()
    db.add(p); db.commit(); db.refresh(p)
    now = datetime(2026, 9, 8, 18, 30)

    d1 = _gen(db, p, now)
    assert d1 is not None and d1.plan_id == p.id and d1.biz_date == date(2026, 9, 8)
    assert d1.status == "success" and d1.overall_avg_score == 88
    # 调度重入：同日判重跳过
    assert _gen(db, p, now) is None
    # 手动：覆盖重建，旧行删除（id 可能复用，断言仅存一份且内容新鲜）
    d2 = _gen(db, p, now, manual=True)
    assert d2 is not None
    assert db.query(DigestReport).filter(DigestReport.plan_id == p.id).count() == 1


def test_generate_fallback_ai_and_no_channel(db):
    _tpl(db, 1)
    _task(db, 1, datetime(2026, 9, 7, 10, 0))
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
    _task(db, 1, datetime(2026, 9, 7, 10, 0))
    p = _plan(notify_method="email", notify_target="ops@a.com")
    db.add(p); db.commit()
    # SMTP 未配置（SystemSetting 空）→ 发送失败不阻断落库；M3：标记 send_failed
    d = _gen(db, p, datetime(2026, 9, 8, 18, 30))
    assert d is not None and d.notify_snapshot == []
    assert d.status == "send_failed"


# ─── v1.6.3 回归：删除计划外键阻塞 / ScheduleOut 缺 plan_id ───

def test_schedule_out_exposes_plan_id():
    # 前端行内展开按 plan_id 分组，响应模型必须携带该字段
    from app.schemas.schemas import ScheduleOut
    assert "plan_id" in ScheduleOut.model_fields


def test_delete_plan_detaches_jobs(db):
    # 删除计划：执行任务摘离为独立任务（禁用+plan_id 置空），不再触发外键 500
    from app.models.models import ScheduleType
    from app.routers import report_plans as rp
    user = type("TP", (), {"sub": "admin", "role": "admin", "pv": 0})()
    _tpl(db, 1)
    p = ReportPlan(name="删除测试", template_ids=[1], period_type="daily",
                   send_time="18:30", enabled=True)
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
    from app.routers.settings import DEFAULT_SETTINGS
    base = {k: DEFAULT_SETTINGS[k] for k in
            ("digest_weekly_day", "digest_weekly_time",
             "digest_monthly_day", "digest_monthly_time")}
    specs = digest_job_specs(base)
    assert [s[0] for s in specs] == ["digest_weekly", "digest_monthly"]   # 全局日报已下线
    assert "day_of_week='mon'" in str(specs[0][2]) and "hour='0'" in str(specs[0][2])
    assert "day='1'" in str(specs[1][2]) and "hour='0'" in str(specs[1][2])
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
    from app.routers.settings import _validate_digest_schedule
    _validate_digest_schedule({"digest_weekly_time": "21:00"})          # ok
    with _pt.raises(HTTPException, match="HH:MM"):
        _validate_digest_schedule({"digest_weekly_time": "25:70"})
    with _pt.raises(HTTPException, match="weekly_day"):
        _validate_digest_schedule({"digest_weekly_day": "7"})
    with _pt.raises(HTTPException, match="monthly_day"):
        _validate_digest_schedule({"digest_monthly_day": "31"})
