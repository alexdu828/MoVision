"""报告渲染结构测试（布局重构前的输出锁定 + 新增段验证）。

直调三个渲染函数（纯函数，不触 DB/AI/SMTP），断言结构不变量：
- 单次报告 generate_html：骨架段、转义、矩阵/TOP/告警
- 计划报告 _render_plan_html：KPI/模板表/异常/AI + 新增分类段与判定条
- 全局综合 _render_digest_html：KPI/趋势表/AI + 新增 SVG 趋势图与判定条

布局重构（分类进邮件、趋势图、AI 上移）后本文件同步更新断言。
"""

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

from app.models.models import DigestReport, InspectionResult, InspectionTask, ReportPlan, Severity, TaskStatus
from app.services.report_service import ReportService
from app.services.plan_report_service import _render_plan_html
from app.services.digest_service import _render_digest_html


def _task(**kw):
    base = dict(id=1, template_id=1, template_name="核心巡检", status=TaskStatus.COMPLETED,
                trigger_type="manual", started_at=datetime(2026, 9, 14, 10, 0),
                finished_at=datetime(2026, 9, 14, 10, 2), duration_seconds=120.0,
                overall_score=85.0, total_hosts=2, total_checks=4,
                healthy_count=3, warning_count=1, error_count=0, critical_count=0,
                error_message=None, template=None)
    base.update(kw)
    return SimpleNamespace(**base)


def _result(**kw):
    base = dict(id=1, task_id=1, host_id=1, host_name="web-01", host_ip="10.0.0.1",
                check_type="cpu_usage", check_name="CPU 使用率", item_key="system.cpu.util",
                item_id=101, instance=None, current_value="45", raw_value=45.0, unit="%",
                severity=Severity.HEALTHY, warning_threshold="gt 80", error_threshold="gt 90",
                checked_at=datetime(2026, 9, 14, 10, 1), triggered_at=datetime(2026, 9, 14, 10, 1),
                is_resolved=False, duration_hours=0.0, has_anomaly=False, trend_deviation=None,
                trend_value=None, anomaly_detail=None)
    base.update(kw)
    return SimpleNamespace(**base)


def _plan(**kw):
    base = dict(id=1, name="核心团队", template_ids=[1],
                periods=[{"type": "daily", "send_time": "18:30", "days": []}],
                enabled=True, notify_method="email",
                notify_target="ops@x.com", description="")
    base.update(kw)
    return SimpleNamespace(**base)


def _snap():
    return {
        "rows": [{"template_id": 1, "template_name": "核心巡检", "task_id": 1,
                  "run_at": "09-14 10:02", "score": 85.0, "delta": 2.5,
                  "hosts": 2, "issues": 1, "warning": 1, "error": 0, "critical": 0}],
        "missing": [],
        "task_ids": [1],
        "totals": {"template_count": 1, "covered": 1, "total_hosts": 2,
                   "total_issues": 1, "avg_score": 85.0},
    }


def _digest(**kw):
    base = dict(id=1, period_type="weekly", plan_id=0,
                date_start=datetime(2026, 9, 7), date_end=datetime(2026, 9, 14),
                biz_date=datetime(2026, 9, 7).date(), child_ids=[],
                total_reports=5, total_hosts=3, total_issues=7, overall_avg_score=82.0,
                trend_json=[
                    {"date": "09-08", "avg_score": 80.0, "total_issues": 2, "total_hosts": 3, "total_reports": 2},
                    {"date": "09-09", "avg_score": 84.0, "total_issues": 1, "total_hosts": 3, "total_reports": 2},
                    {"date": "09-10", "avg_score": 82.0, "total_issues": 4, "total_hosts": 3, "total_reports": 2},
                ],
                ai_overview="<p>本周整体平稳。</p>", status="success", category_json=None,
                report_html=None)
    base.update(kw)
    return SimpleNamespace(**base)


def _categories():
    return {
        "infra": {"label": "基础设施", "score": 88.0, "total_checks": 10,
                  "healthy": 9, "warning": 1, "error": 0, "critical": 0,
                  "host_stats": [{"host": "web-01", "score": 88.0, "issues": ["CPU 使用率 82%"]}],
                  "top_issues": [{"host": "web-01", "check": "CPU 使用率", "value": "82",
                                  "unit": "%", "severity": "warning", "has_anomaly": False}]},
        "service": {"label": "服务可用性", "score": 95.0, "total_checks": 6,
                    "healthy": 6, "warning": 0, "error": 0, "critical": 0,
                    "host_stats": [], "top_issues": []},
        "capacity": {"label": "容量风险", "score": 55.0, "total_checks": 4,
                     "healthy": 1, "warning": 1, "error": 2, "critical": 0,
                     "host_stats": [{"host": "db-01", "score": 55.0, "issues": ["磁盘使用率 91%"]}],
                     "top_issues": [{"host": "db-01", "check": "磁盘使用率", "value": "91",
                                     "unit": "%", "severity": "error", "has_anomaly": False}]},
    }


# ─── 单次巡检报告 ─────────────────────────────────────────


def test_single_report_skeleton():
    rs = ReportService()
    results = [
        _result(),
        _result(id=2, host_name="db-01", check_name="磁盘使用率", check_type="disk_usage",
                current_value="91", raw_value=91.0, severity=Severity.ERROR),
    ]
    html = rs.generate_html(_task(), results)
    assert "<!DOCTYPE html>" in html
    assert "核心巡检" in html
    assert "指标矩阵" in html and "异常告警" in html
    assert "web-01" in html and "db-01" in html
    assert "MTTR" in html


def test_single_report_capacity_section_in_web_shell():
    """容量段须用网页 .section 外壳：邮件 <tr>/<td> 外壳混入 div 页面会整段左移。"""
    rs = ReportService()
    results = [
        _result(check_type="disk_usage", check_name="磁盘使用率",
                detail={"capacity_forecast": {"current": 91, "days_left": 5,
                                              "exhaust_date": "2026-12-20",
                                              "slope_per_day": 0.8, "level": "critical"}}),
    ]
    html = rs.generate_html(_task(), results)
    assert "<h2>容量风险预警</h2>" in html
    assert '<td style="padding:0 24px;">' not in html
    assert "按近 7 日日均增速" in html


def test_single_report_escapes_hostile_names():
    rs = ReportService()
    evil = '<script>alert(1)</script>'
    results = [_result(host_name=evil, check_name=evil)]
    html = rs.generate_html(_task(template_name=evil), results)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_single_report_empty_results():
    rs = ReportService()
    html = rs.generate_html(_task(overall_score=None), [])
    assert "<!DOCTYPE html>" in html
    assert "--" in html  # 无评分占位


def test_single_report_unresolved_first():
    """告警区未解决优先：未解决组排在已恢复组前，状态/持续列可见。"""
    rs = ReportService()
    t0 = datetime(2026, 9, 14, 8, 0)
    # CPU：web-01 先异常后恢复（已解决）；磁盘：db-01 持续异常（未解决）
    results = [
        _result(id=1, host_name="web-01", check_name="CPU 使用率", check_type="cpu_usage",
                current_value="85", severity=Severity.WARNING, checked_at=t0),
        _result(id=2, host_name="web-01", check_name="CPU 使用率", check_type="cpu_usage",
                current_value="40", severity=Severity.HEALTHY, checked_at=t0 + timedelta(hours=1)),
        _result(id=3, host_name="db-01", check_name="磁盘使用率", check_type="disk_usage",
                current_value="91", severity=Severity.ERROR, checked_at=t0),
    ]
    html = rs.generate_html(_task(), results, duration_results=results)
    assert "未解决" in html and "已恢复" in html
    # 磁盘（未解决）行在 CPU（已恢复）行之前
    assert html.index("磁盘使用率") < html.index("CPU 使用率")
    assert "状态" in html and "持续" in html


def test_single_report_all_resolved():
    rs = ReportService()
    t0 = datetime(2026, 9, 14, 8, 0)
    results = [
        _result(id=1, current_value="85", severity=Severity.WARNING, checked_at=t0),
        _result(id=2, current_value="40", severity=Severity.HEALTHY, checked_at=t0 + timedelta(hours=1)),
    ]
    html = rs.generate_html(_task(), results, duration_results=results)
    assert "全部已恢复" in html
    assert "1.0h" in html  # MTTR = 1h


def test_single_report_print_thead_repeat():
    """打印样式：表头跨页重复 + 长 section 允许跨页。"""
    rs = ReportService()
    html = rs.generate_html(_task(), [_result()])
    assert "table-header-group" in html
    assert "break-inside: auto" in html
    assert "break-after: avoid-page" in html


def test_single_report_json_includes_zabbix_alerts():
    """JSON 导出与 HTML 同口径包含 Zabbix 当前告警。"""
    rs = ReportService()
    zabbix = [{
        "source": "zabbix", "name": "磁盘空间不足", "severity": 4,
        "host_name": "web-01", "clock": 1700000000, "acknowledged": True,
    }]
    data = json.loads(rs.generate_json(_task(), [_result()], zabbix))
    assert data["zabbix_alerts"] == zabbix
    # 既有字段保持兼容
    assert "alerts" in data and "devices" in data and "summary" in data


def test_single_report_json_zabbix_alerts_default_empty():
    """未传 Zabbix 告警时输出空数组，兼容旧调用方。"""
    data = json.loads(ReportService().generate_json(_task(), []))
    assert data["zabbix_alerts"] == []

# ─── 计划报告 ─────────────────────────────────────────────


def test_plan_report_skeleton():
    d = _digest(plan_id=1, period_type="daily", category_json=_categories())
    html = _render_plan_html(_plan(), d, _snap(), [
        {"host": "web-01", "check": "CPU 使用率", "value": "82%", "severity": "warning"},
    ])
    assert "核心团队" in html and "计划日报" in html
    assert "模板得分" in html and "异常明细" in html
    assert "85.0" in html  # KPI 平均得分
    assert "执行次数" in html


def test_plan_report_category_section():
    """分类分析进邮件/导出：三维度 label + 得分 + 问题主机可见。"""
    d = _digest(plan_id=1, period_type="daily", category_json=_categories())
    html = _render_plan_html(_plan(), d, _snap(), [])
    assert "分类分析" in html
    assert "基础设施" in html and "服务可用性" in html and "容量风险" in html
    assert "88.0" in html and "55.0" in html
    assert "db-01" in html  # 容量风险问题主机


def test_plan_report_no_category_graceful():
    """category_json 为空（聚合降级）不渲染分类段，不报错。"""
    d = _digest(plan_id=1, period_type="daily", category_json=None)
    html = _render_plan_html(_plan(), d, _snap(), [])
    assert "分类分析" not in html
    assert "模板得分" in html


def test_plan_report_verdict_banner():
    """红黄绿总体判定条：均分 85 → 正常绿。"""
    d = _digest(plan_id=1, period_type="daily", overall_avg_score=85.0)
    html = _render_plan_html(_plan(), d, _snap(), [])
    assert "总体判定" in html or "整体状态" in html
    assert "#24a148" in html  # OK 绿


def test_plan_report_verdict_danger():
    d = _digest(plan_id=1, period_type="daily", overall_avg_score=45.0)
    snap = _snap()
    snap["totals"]["avg_score"] = 45.0
    html = _render_plan_html(_plan(), d, snap, [])
    assert "#da1e28" in html  # DANGER 红


def test_plan_report_ai_before_tables():
    """AI 摘要上移：AI 段位置在模板得分表之前（结论先行）。"""
    d = _digest(plan_id=1, period_type="daily", ai_overview="<p>AI结论先行</p>")
    html = _render_plan_html(_plan(), d, _snap(), [])
    assert html.index("AI结论先行") < html.index("模板得分")


# ─── 全局综合报告 ─────────────────────────────────────────


def test_digest_report_skeleton():
    html = _render_digest_html(_digest(), {"prev_period": None}, [])
    assert "综合巡检周报" in html
    assert "逐日趋势" in html and "AI 综合分析" in html
    assert "09-08" in html


def test_digest_report_svg_trend():
    """趋势 SVG 折线图内联（无 JS 依赖，邮件/weasyprint 可渲染）。"""
    html = _render_digest_html(_digest(), {"prev_period": None}, [])
    assert "<svg" in html and "</svg>" in html
    assert "<polyline" in html or "<path" in html
    # 80/60 参考线（A3 默认阈值）
    assert "80" in html and "60" in html


def test_digest_report_svg_empty_trend():
    """无趋势数据不渲染 SVG，不报错。"""
    d = _digest(trend_json=[], total_reports=0)
    html = _render_digest_html(d, {"prev_period": None}, [])
    assert "<svg" not in html


def test_digest_report_verdict_banner():
    html = _render_digest_html(_digest(overall_avg_score=85.0), {"prev_period": None}, [])
    assert "总体判定" in html or "整体状态" in html
    assert "#24a148" in html


def test_digest_report_ai_before_table():
    d = _digest(ai_overview="<p>AI趋势结论</p>")
    html = _render_digest_html(d, {"prev_period": None}, [])
    assert html.index("AI趋势结论") < html.index("逐日趋势")


def test_digest_report_category_section():
    d = _digest(category_json=_categories())
    html = _render_digest_html(d, {"prev_period": None}, [])
    assert "分类分析" in html
    assert "容量风险" in html and "55.0" in html

def test_plan_report_weekly_monthly_empty_trend_explicit():
    """周/月报无趋势数据时仍保留走势段并给出明确空态，不静默省略。"""
    snap = _snap()
    snap["daily_series"] = []
    snap["weekly_series"] = []
    weekly_html = _render_plan_html(_plan(), _digest(plan_id=1, period_type="weekly"), snap, [])
    monthly_html = _render_plan_html(_plan(), _digest(plan_id=1, period_type="monthly"), snap, [])
    assert "周内走势（逐日）" in weekly_html and "暂无有效巡检数据" in weekly_html
    assert "月度走势（按周）" in monthly_html and "暂无有效巡检数据" in monthly_html


def test_plan_report_abnormal_threshold_and_missing_badge():
    """异常明细展示阈列；缺失模板行内联标记而非整行红色。"""
    snap = _snap()
    snap["missing"] = ["备用模板"]
    html = _render_plan_html(
        _plan(), _digest(plan_id=1, period_type="daily"), snap,
        [{"host": "web-01", "check": "CPU 使用率", "value": "82%",
          "threshold": "gt 80%", "severity": "warning"}],
    )
    assert "当前值" in html and "阈值" in html and "gt 80%" in html
    assert "备用模板" in html and "缺失</span>" in html


def test_plan_report_unknown_changes_verdict_and_category_text():
    """未知检查项进入分类卡片与总体判定，不混作健康。"""
    cats = _categories()
    cats["infra"]["unknown"] = 6
    d = _digest(plan_id=1, period_type="daily", overall_avg_score=90.0, category_json=cats)
    html = _render_plan_html(_plan(), d, _snap(), [])
    assert "6 未知" in html
    assert "6 项未知（数据陈旧/无法判定）" in html
    assert "总体判定：告警" in html


def test_digest_report_empty_trend_explicit():
    d = _digest(period_type="monthly", trend_json=[])
    html = _render_digest_html(d, {"prev_period": None}, [])
    assert "月度走势（按周）" in html
    assert "暂无有效巡检数据" in html


def test_plan_report_renders_score_anomaly_and_trend_sections():
    """计划报告三章节：五维明细/强制降级、六类异常 Top N、七类趋势溯源。"""
    snap = _snap()
    snap["rows"][0]["score_detail"] = {
        "overall_score": 59.0, "raw_score": 88.0, "level": "异常",
        "forced_downgrade": True,
        "forced_downgrade_reasons": ["raid_status 冗余丧失"],
        "dimension_scores": {
            "availability": {"label": "可用性", "score": 100, "weight": 30, "covered": True},
            "capacity": {"label": "容量", "score": 0, "weight": 20, "covered": False},
        },
        "coverage": {"covered_dimensions": 1, "total_dimensions": 5, "ratio": 0.2},
    }
    anomaly = {
        "total": 2,
        "categories": [{"key": "capacity", "label": "容量异常", "count": 2}],
        "rankings": {"host": [{"name": "db-01", "count": 2}]},
    }
    risks = [{
        "host_name": "db-01", "check_name": "磁盘使用率", "trend_type": "capacity_exhaustion",
        "trend_label": "容量耗尽", "risk_level": "critical", "current_value": 92,
        "threshold": 90, "forecast_value": 96.5, "timeleft_days": 4,
        "source": "zabbix_native", "algorithm": "timeleft", "native_function": "timeleft",
        "fallback_reason": None, "confidence": 0.9,
    }]
    html = _render_plan_html(_plan(), _digest(plan_id=1, period_type="daily"),
                             snap, [], anomaly_summary=anomaly, trend_risks=risks)
    assert "五维健康评分" in html and "可用性" in html and "未覆盖" in html
    assert "强制降级" in html and "raid_status" in html
    assert "六类异常与 Top N" in html and "容量异常" in html and "db-01" in html
    assert "七类趋势风险与预测" in html and "Zabbix 原生" in html and "timeleft" in html
    assert "92" in html and "96.5" in html and "90%" in html


def test_digest_report_renders_score_anomaly_and_trend_sections():
    ai_input = {"overall_avg_score": 82.0, "total_hosts": 3, "total_issues": 7,
                "trend": [], "categories": {}, "top_issues": []}
    dims = {"availability": {"label": "可用性", "score": 95, "weight": 30, "covered": True}}
    anomaly = {"total": 1, "categories": [{"key": "alert", "label": "告警异常", "count": 1}],
               "rankings": {"template": [{"name": "核心巡检", "count": 1}]}}
    risks = [{"host_name": "web-01", "check_name": "CPU 使用率",
              "trend_label": "性能劣化", "risk_level": "warning",
              "source": "local", "algorithm": "linear",
              "fallback_reason": "timeleft 不可用", "confidence": 0.6}]
    html = _render_digest_html(_digest(), ai_input, [], anomaly_summary=anomaly,
                               trend_risks=risks, score_dimensions=dims)
    assert "五维健康评分（窗口均值）" in html and "可用性" in html
    assert "六类异常与 Top N" in html and "告警异常" in html
    assert "七类趋势风险与预测" in html and "本地回退" in html and "timeleft 不可用" in html
