"""报告视角分层测试：日报/周报/月报使用不同 prompt、输入与渲染重点。"""
import asyncio
from datetime import datetime
from types import SimpleNamespace

from app.services.ai import digest as ai_digest
from app.services.plan_report_service import _plan_ai_input, _render_plan_html
from app.services.digest_service import _render_digest_html, _trend_ai_input


def _plan_snap():
    return {
        "rows": [{
            "template_id": 1, "template_name": "核心巡检", "task_id": 1,
            "run_at": "09-14 10:02", "score": 85.0, "delta": 2.5,
            "hosts": 2, "issues": 1, "warning": 1, "error": 0, "critical": 0,
            "runs": 3,
        }],
        "missing": [],
        "task_ids": [1],
        "totals": {
            "template_count": 1, "covered": 1, "total_hosts": 2,
            "total_issues": 1, "avg_score": 85.0, "run_count": 3,
        },
        "prev_period": {"covered": 1, "template_count": 1, "avg_score": 82.0,
                        "total_issues": 2},
        "daily_series": [
            {"date": "2026-09-08", "avg_score": 80.0, "total_issues": 2,
             "covered_templates": 1, "runs": 2},
            {"date": "2026-09-09", "avg_score": 90.0, "total_issues": 1,
             "covered_templates": 1, "runs": 1},
        ],
        "weekly_series": [
            {"week_start": "2026-08-31", "date": "2026-08-31", "avg_score": 80.0,
             "total_issues": 2, "days": 3, "runs": 3},
            {"week_start": "2026-09-07", "date": "2026-09-07", "avg_score": 86.0,
             "total_issues": 1, "days": 2, "runs": 2},
        ],
        "run_count": 3,
    }


def _categories():
    return {
        "infra": {
            "label": "基础设施", "score": 88.0, "total_checks": 10,
            "healthy": 9, "warning": 1, "error": 0, "critical": 0,
            "host_stats": [{"host": "web-01", "score": 88.0, "issues": ["CPU 82%"]}],
            "top_issues": [{"host": "web-01", "check": "CPU", "value": "82%"}],
        }
    }


def test_plan_ai_input_changes_with_period():
    plan = SimpleNamespace(name="核心团队")
    start, end = datetime(2026, 9, 7), datetime(2026, 9, 14)
    snaps = _plan_snap()

    daily = _plan_ai_input(plan, snaps, _categories(), start, end, period_type="daily",
                           top_issues=[{"host": "web-01"}],
                           capacity_forecasts=[{"host": "db-01", "days_left": 5}])
    weekly = _plan_ai_input(plan, snaps, _categories(), start, end, period_type="weekly",
                            top_issues=[{"host": "web-01"}],
                            capacity_forecasts=[{"host": "db-01", "days_left": 5}])
    monthly = _plan_ai_input(plan, snaps, _categories(), start, end, period_type="monthly",
                             top_issues=[{"host": "web-01"}],
                             capacity_forecasts=[{"host": "db-01", "days_left": 5}])

    assert daily["scope"] == "plan" and daily["period"] == "daily"
    assert daily["daily_series"] == [] and daily["weekly_series"] == []
    assert daily["capacity_forecasts"] == []
    assert daily["top_issues"] == [{"host": "web-01"}]
    assert daily["template_rows"][0]["runs"] == 3

    assert weekly["period"] == "weekly"
    assert weekly["daily_series"] == snaps["daily_series"]
    assert weekly["weekly_series"] == []
    assert weekly["capacity_forecasts"] == []

    assert monthly["period"] == "monthly"
    assert monthly["weekly_series"] == snaps["weekly_series"]
    assert monthly["daily_series"] == []
    assert monthly["capacity_forecasts"] == [{"host": "db-01", "days_left": 5}]
    assert monthly["prev_period"]["avg_score"] == 82.0


def _plan_digest(period_type):
    return SimpleNamespace(
        period_type=period_type,
        date_start=datetime(2026, 9, 7),
        date_end=datetime(2026, 9, 14),
        ai_overview="<p>AI 结论</p>",
        category_json=_categories(),
    )


def test_plan_render_period_views():
    plan = SimpleNamespace(name="核心团队")
    snap = _plan_snap()
    daily_html = _render_plan_html(plan, _plan_digest("daily"), snap, [], [])
    weekly_html = _render_plan_html(plan, _plan_digest("weekly"), snap, [], [])
    monthly_html = _render_plan_html(plan, _plan_digest("monthly"), snap, [], [])

    assert "AI 整体分析" in daily_html and "模板得分" in daily_html
    assert "周内走势" not in daily_html and "月度走势" not in daily_html

    assert "AI 周度复盘" in weekly_html and "周内走势（逐日）" in weekly_html
    assert "模板周度表现" in weekly_html and "执行次数" in weekly_html
    assert "月度走势" not in weekly_html

    assert "AI 月度复盘" in monthly_html and "月度走势（按周）" in monthly_html
    assert "模板月度表现" in monthly_html
    assert "周内走势" not in monthly_html


def test_prompt_selection_uses_distinct_period_prompts(monkeypatch):
    calls = []

    async def fake_call(db, prompt, scene="digest"):
        return "<p>ok</p>"

    def fake_build(db, key, default, digest_input, period_label=""):
        calls.append((key, period_label, default))
        return "prompt"

    monkeypatch.setattr(ai_digest, "_ai_ready", lambda db: True)
    monkeypatch.setattr(ai_digest, "_call_llm", fake_call)
    monkeypatch.setattr(ai_digest, "_build_prompt", fake_build)

    for pt in ("daily", "weekly", "monthly"):
        asyncio.run(ai_digest.generate_daily_digest_overview(None, {}, period_type=pt))
    plan_keys = [c[0] for c in calls]
    assert plan_keys == [
        "ai_prompt_digest_daily",
        "ai_prompt_digest_plan_weekly",
        "ai_prompt_digest_plan_monthly",
    ]
    defaults = [c[2] for c in calls]
    assert len(set(defaults)) == 3
    assert "今日处置重点" in defaults[0]
    assert "周内走势" in defaults[1]
    assert "容量与资源风险" in defaults[2]

    calls.clear()
    for pt in ("weekly", "monthly"):
        asyncio.run(ai_digest.generate_trend_digest_overview(None, pt, {}))
    assert [c[0] for c in calls] == [
        "ai_prompt_digest_global_weekly",
        "ai_prompt_digest_global_monthly",
    ]
    defaults = [c[2] for c in calls]
    assert len(set(defaults)) == 2
    assert "全站周度" in defaults[0]
    assert "月度管理复盘" in defaults[1]


def _global_digest(period_type):
    return SimpleNamespace(
        period_type=period_type,
        date_start=datetime(2026, 8, 1) if period_type == "monthly" else datetime(2026, 9, 7),
        date_end=datetime(2026, 9, 1) if period_type == "monthly" else datetime(2026, 9, 14),
        total_reports=4, total_hosts=3, total_issues=7, overall_avg_score=82.0,
        trend_json=[
            {"date": "2026-08-03", "avg_score": 80.0, "total_issues": 2,
             "total_hosts": 3, "total_reports": 2},
            {"date": "2026-08-04", "avg_score": 84.0, "total_issues": 1,
             "total_hosts": 3, "total_reports": 2},
            {"date": "2026-08-10", "avg_score": 82.0, "total_issues": 4,
             "total_hosts": 3, "total_reports": 2},
        ],
        ai_overview="<p>趋势结论</p>", status="success",
        category_json=None, report_html=None,
    )


def test_global_render_period_views():
    weekly = _render_digest_html(_global_digest("weekly"), {"prev_period": None}, [])
    monthly = _render_digest_html(_global_digest("monthly"), {"prev_period": None}, [])
    assert "综合巡检周报" in weekly and "逐日趋势" in weekly and "AI 综合分析" in weekly
    assert "综合巡检月报" in monthly and "月度走势（按周）" in monthly
    assert "AI 月度管理复盘" in monthly
    assert "逐日趋势" not in monthly


def test_global_ai_input_period_context():
    entries = [
        {"date": "2026-08-03", "avg_score": 80.0, "total_issues": 2,
         "total_hosts": 3, "total_reports": 2},
        {"date": "2026-08-10", "avg_score": 84.0, "total_issues": 1,
         "total_hosts": 3, "total_reports": 2},
    ]
    caps = [{"host": "db-01", "check": "磁盘", "days_left": 5, "level": "critical"}]
    start, end = datetime(2026, 8, 1), datetime(2026, 9, 1)

    weekly, _ = _trend_ai_input("weekly", start, end, entries, [],
                                total_hosts=3, categories=_categories(),
                                capacity_forecasts=caps)
    monthly, _ = _trend_ai_input("monthly", start, end, entries, [],
                                 total_hosts=3, categories=_categories(),
                                 capacity_forecasts=caps)

    assert weekly["scope"] == "global" and weekly["period"] == "weekly"
    assert "categories" in weekly
    assert "weekly_series" not in weekly and "capacity_forecasts" not in weekly
    assert monthly["scope"] == "global" and monthly["period"] == "monthly"
    assert len(monthly["weekly_series"]) == 2
    assert monthly["weekly_series"][0]["week_start"] == "2026-08-03"
    assert monthly["capacity_forecasts"] == caps
    assert "categories" in monthly
