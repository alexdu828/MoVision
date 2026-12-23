"""计划报告 AI 输入构造、静态降级与 HTML 渲染。"""

from datetime import datetime
from html import escape
from typing import List, Optional

from app.models.models import DigestReport, ReportPlan
from app.services import report_style as rst
from app.services.digest_service import report_window_end_date
from app.services.product_info import get_product_name
from app.services.report_style import PERIOD_LABEL


def _plan_ai_input(plan: ReportPlan, snap: dict, categories: dict,
                   start: datetime, end: datetime,
                   period_type: str = "daily",
                   top_issues: Optional[List[dict]] = None,
                   capacity_forecasts: Optional[List[dict]] = None,
                   anomaly_summary: Optional[dict] = None,
                   trend_risks: Optional[List[dict]] = None) -> dict:
    """构造周期化的计划报告 AI 输入。

    日报聚焦单日快照/当班异常；周报补充逐日序列与上周对照；月报补充按周走势、
    上月对照与容量预测，供不同视角的 prompt 使用。
    """
    cats = {}
    for key, cat in (categories or {}).items():
        if not cat or cat.get("total_checks", 0) == 0:
            continue
        cats[key] = {
            "label": cat["label"], "score": cat["score"],
            "total_checks": cat["total_checks"],
            "healthy": cat.get("healthy", 0), "warning": cat.get("warning", 0),
            "error": cat.get("error", 0), "critical": cat.get("critical", 0),
            "unknown": cat.get("unknown", 0),
            "worst_hosts": [
                {"host": h["host"], "score": h["score"], "issues": h["issues"]}
                for h in (cat.get("host_stats") or [])[:5]
            ],
            "top_issues": (cat.get("top_issues") or [])[:5],
        }
    totals = dict(snap["totals"])
    totals["report_count"] = snap["totals"]["covered"]
    template_rows = [{
        "template": r["template_name"],
        "score": r["score"],
        "delta": r["delta"],
        "runs": r.get("runs", 1),
        "hosts": r["hosts"],
        "expected_hosts": r.get("expected_hosts", r["hosts"]),
        "skipped_hosts": r.get("skipped_hosts", []),
        "skipped_host_count": r.get("skipped_host_count", len(r.get("skipped_hosts") or [])),
        "configured_checks": r.get("configured_checks", 0),
        "total_checks": r.get("total_checks", 0),
        "healthy": r.get("healthy", 0),
        "issues": r["issues"],
        "warning": r.get("warning", 0),
        "error": r.get("error", 0),
        "critical": r["critical"],
        "unknown": r.get("unknown", 0),
        "score_detail": r.get("score_detail"),
        "check_stats": [
            {k: s.get(k) for k in
             ("check", "configured", "total", "healthy", "warning", "error",
              "critical", "unknown", "constant_value") if k in s}
            for s in (r.get("check_stats") or [])
        ],
    } for r in snap["rows"]]
    unknown_items = []
    for r in snap["rows"]:
        for item in r.get("unknown_items") or []:
            unknown_items.append({
                "template": r["template_name"],
                "host": item.get("host", ""),
                "check": item.get("check", ""),
                "value": item.get("value", ""),
            })
    report_day = report_window_end_date(start, end, period_type)
    return {
        "scope": "plan",
        "plan_name": plan.name,
        "period": period_type,
        "period_label": PERIOD_LABEL.get(period_type, period_type),
        "date": report_day.strftime("%Y-%m-%d") if report_day else "",
        "window": (f"任务「{plan.name}」 {start.strftime('%m-%d %H:%M')} ~ "
                   f"{end.strftime('%m-%d %H:%M')}"),
        "totals": totals,
        "prev_period": snap.get("prev_period"),
        "template_rows": template_rows,
        "daily_series": snap.get("daily_series", []) if period_type == "weekly" else [],
        "weekly_series": snap.get("weekly_series", []) if period_type == "monthly" else [],
        "categories": cats,
        "top_issues": (top_issues or [])[:20],
        "unknown_items": unknown_items[:60],
        "capacity_forecasts": (capacity_forecasts or [])[:20] if period_type == "monthly" else [],
        "anomaly_summary": anomaly_summary or {},
        "trend_risks": (trend_risks or [])[:30],
        "missing_templates": snap["missing"],
    }


def _fallback_plan_overview(ai_input: dict, reason: str = "") -> str:
    t = ai_input.get("totals") or {}
    reason_txt = f"（原因：{escape(reason)}）" if reason else ""
    parts = [
        f"<p><strong>AI 分析暂不可用{reason_txt}，以下为静态汇总。</strong></p>",
        f"<p>本期覆盖 {t.get('covered', 0)}/{t.get('template_count', 0)} 个模板，"
        f"主机 {t.get('total_hosts', 0)} 台，问题 {t.get('total_issues', 0)} 个，"
        f"平均得分 {t.get('avg_score') if t.get('avg_score') is not None else '-'}。</p>",
    ]
    if t.get("unknown"):
        parts.append(f"<p style='color:#b28600'>⚠ 未知/缺失监控项：{t.get('unknown')} 项"
                     f"（监控项不存在或不受支持，不计入问题数）</p>")
    skipped = [
        f"{r.get('template')} {r.get('skipped_host_count') or 0} 台"
        for r in ai_input.get("template_rows") if r.get("skipped_host_count")
    ]
    if skipped:
        parts.append(f"<p style='color:#b28600'>⚠ 未纳入本次巡检主机：{escape('；'.join(skipped))}</p>")
    if ai_input.get("missing_templates"):
        parts.append(f"<p style='color:#da1e28'>⚠ 缺失模板（当期无成功巡检）："
                     f"{escape('、'.join(ai_input['missing_templates']))}</p>")
    cats = ai_input.get("categories") or {}
    if cats:
        parts.append("<p><strong>分类概览：</strong></p><ul>")
        for _k, c in cats.items():
            iss = c.get("warning", 0) + c.get("error", 0) + c.get("critical", 0)
            unk = c.get("unknown", 0)
            unk_txt = f"，{unk} 项未知（数据陈旧/无法判定）" if unk else ""
            parts.append(f"<li>{c.get('label','')}：{c.get('score')}分，"
                         f"{c.get('total_checks',0)} 项检查，{iss} 项问题{unk_txt}</li>")
        parts.append("</ul>")
    return "".join(parts)


# ─── 五维评分与异常汇总渲染辅助 ──────────────────────────

def td(text: str, color: str = "", bold: bool = False, mono: bool = False,
       align: str = "left", colspan: int = 0, nowrap: bool = False) -> str:
    """模块级表格单格（供评分/异常/趋势渲染 helper 复用）。"""
    return rst.cell(text, bold=bold, align=align, color=color, mono=mono,
                    colspan=colspan, nowrap=nowrap)


_DIM_ORDER = ["availability", "performance", "capacity", "hardware", "alert"]
_DIM_LABELS = {
    "availability": "可用性", "performance": "性能", "capacity": "容量",
    "hardware": "硬件健康", "alert": "告警状态",
}


def _score_detail_body(rows: list[dict]) -> str:
    """五维健康评分明细：维度得分/权重/覆盖 + 强制降级原因。"""
    detail_rows = []
    for r in rows:
        sd = r.get("score_detail") if isinstance(r.get("score_detail"), dict) else {}
        dims = sd.get("dimension_scores") if isinstance(sd.get("dimension_scores"), dict) else {}
        if not dims:
            continue
        cells = [td(escape(str(r.get("template_name") or "")), bold=True)]
        for key in _DIM_ORDER:
            d = dims.get(key) or {}
            score = d.get("score")
            covered = d.get("covered", True)
            if not covered:
                txt = "未覆盖"
                clr = rst.MUTED
            elif score is None:
                txt = "—"
                clr = rst.MUTED
            else:
                txt = f"{float(score):.1f}"
                clr = rst.score_color(score)
            weight = d.get("weight")
            wtxt = f"{weight}%" if weight is not None else ""
            cells.append(td(f"{txt}<span style=\"color:{rst.MUTED};font-size:11px;\"> {wtxt}</span>",
                            align="right", nowrap=True, color=clr))
        cov = sd.get("coverage") if isinstance(sd.get("coverage"), dict) else {}
        cells.append(td(f"{cov.get('covered_dimensions', 0)}/{cov.get('total_dimensions', 5)}",
                        align="right", nowrap=True))
        detail_rows.append("<tr>" + "".join(cells) + "</tr>")
    if not detail_rows:
        return ""
    headers = ["模板"] + [_DIM_LABELS[k] for k in _DIM_ORDER] + ["维度覆盖"]
    body = rst.data_table(headers, "".join(detail_rows))
    reasons = []
    for r in rows:
        sd = r.get("score_detail") if isinstance(r.get("score_detail"), dict) else {}
        for reason in sd.get("forced_downgrade_reasons") or []:
            reasons.append(f"{r.get('template_name')}：{reason}")
    if reasons:
        body += (
            '<div style="margin-top:10px;padding:10px 12px;background:#fff1f1;'
            'border:1px solid #e0e0e0;font-size:12px;color:#a2191f;line-height:1.6;">'
            f"强制降级：{escape('；'.join(reasons))}（综合分封顶 59，判定为「异常」）</div>"
        )
    return body


def _anomaly_body(summary: dict) -> str:
    """六类异常计数 + 关键 Top N（主机/模板/检查类型/指标）。"""
    if not isinstance(summary, dict) or not summary.get("total"):
        return ""
    cats = summary.get("categories") or []
    cat_rows = ""
    for c in cats:
        cat_rows += "<tr>" + (
            td(escape(str(c.get("label") or c.get("key") or "")))
            + td(str(int(c.get("count") or 0)), align="right", nowrap=True)
        ) + "</tr>"
    body = rst.data_table(["异常类别", "数量"], cat_rows)
    rankings = summary.get("rankings") if isinstance(summary.get("rankings"), dict) else {}
    for dim, label in (("host", "主机 Top N"), ("template", "模板 Top N"),
                       ("check_type", "检查类型 Top N"), ("metric", "指标 Top N")):
        items = rankings.get(dim) or []
        if not items:
            continue
        rows_html = ""
        for item in items[:10]:
            rows_html += "<tr>" + (
                td(escape(str(item.get("name") or "—")))
                + td(str(int(item.get("count") or 0)), align="right", nowrap=True)
            ) + "</tr>"
        body += (
            f'<div style="margin-top:12px;font-size:12px;font-weight:600;color:{rst.TEXT};">'
            f'{escape(label)}</div>'
            + rst.data_table(["名称", "异常数"], rows_html)
        )
    return body



def _trend_risk_body(risks: list[dict]) -> str:
    """七类趋势风险表：来源/算法/原生函数/回退原因/置信度必须可见。"""
    if not risks:
        return ""
    rows_html = ""
    for r in risks:
        src = str(r.get("source") or "local")
        src_label = "Zabbix 原生" if src == "zabbix_native" else "本地回退"
        fn = r.get("native_function") or "—"
        reason = r.get("fallback_reason") or "—"
        conf = r.get("confidence")
        conf_txt = f"{float(conf) * 100:.0f}%" if conf is not None else "—"
        cur = r.get("current_value")
        th = r.get("threshold")
        fc = r.get("forecast_value")
        rows_html += "<tr>" + (
            td(escape(str(r.get("host_name") or "—")), bold=True)
            + td(escape(str(r.get("check_name") or r.get("trend_label") or "—")))
            + td(escape(str(r.get("trend_label") or r.get("trend_type") or "—")))
            + td(str(r.get("risk_level") or "—").upper(),
                 color=rst.DANGER if r.get("risk_level") in ("critical", "warning")
                 else rst.WARN, nowrap=True)
            + td(f"{cur if cur is not None else '—'} / {th if th is not None else '—'}",
                 align="right", mono=True, nowrap=True)
            + td(f"{fc if fc is not None else '—'}", align="right", mono=True, nowrap=True)
            + td(f"{r.get('timeleft_days') if r.get('timeleft_days') is not None else '—'}",
                 align="right", nowrap=True)
            + td(src_label, nowrap=True)
            + td(escape(str(r.get("algorithm") or "—")), mono=True, nowrap=True)
            + td(escape(str(fn)), mono=True, nowrap=True)
            + td(escape(str(reason)), color=rst.MUTED, nowrap=False)
            + td(conf_txt, align="right", nowrap=True)
        ) + "</tr>"
    headers = ["主机", "检查项", "趋势类型", "风险", "当前/阈值", "预测", "剩余天数",
               "来源", "算法", "原生函数", "回退原因", "置信度"]
    return rst.data_table(headers, rows_html)


# ─── 渲染（概览卡 + 五维评分 + 异常汇总 + 模板表 + 异常明细 + AI）───

def _render_plan_html(plan: ReportPlan, digest: DigestReport, snap: dict,
                      top_issues: List[dict], capacity_forecasts: List[dict] | None = None,
                      anomaly_summary: dict | None = None,
                      trend_risks: list[dict] | None = None,
                      system_title: str | None = None) -> str:
    """渲染计划报告 HTML（邮件正文），按周期呈现不同视角。

    - 日报：当班结论 + 分类 + 模板快照 + 异常明细；
    - 周报：增加逐日走势，模板表带执行次数，AI 段为周度复盘；
    - 月报：增加按周走势，AI 段为月度复盘，容量段强调容量规划。
    """
    period = digest.period_type or "daily"
    label = PERIOD_LABEL.get(period, "")
    t = snap["totals"]
    win = (f"{digest.date_start.strftime('%Y-%m-%d %H:%M')} ~ "
           f"{digest.date_end.strftime('%Y-%m-%d %H:%M')}")
    title = f"{plan.name} · 任务{label}"
    meta = f"统计窗口：{win} · 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}"

    def td(text: str, color: str = "", bold: bool = False, mono: bool = False,
           align: str = "left", colspan: int = 0, nowrap: bool = False) -> str:
        """计划报告表格单格：委托 rst.cell（统一内联样式真相源）。"""
        return rst.cell(text, bold=bold, align=align, color=color, mono=mono,
                        colspan=colspan, nowrap=nowrap)

    # 缺失模板警示（红色信息条）
    miss_tr = ""
    if snap["missing"]:
        miss_tr = (
            '<tr><td class="rpt-pad" style="padding:0 24px 12px;">'
            '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
            '<tr><td style="background:#fff1f1;border:1px solid #e0e0e0;'
            'padding:10px 12px;color:#da1e28;font-size:12px;font-weight:600;">'
            f"⚠ 以下模板本期未执行或执行失败：{escape('、'.join(snap['missing']))}</td></tr>"
            "</table></td></tr>"
        )

    critical_count = sum(int(r.get("critical") or 0) for r in snap["rows"])
    row_unknown = sum(int(r.get("unknown") or 0) for r in snap["rows"])
    cat_unknown = sum(
        int(c.get("unknown") or 0)
        for c in (digest.category_json or {}).values()
        if isinstance(c, dict)
    )
    unknown_count = row_unknown or cat_unknown
    kpis = [
        ("平均得分", (f"{t['avg_score']}" if t["avg_score"] is not None else "—"),
         rst.score_color(t["avg_score"])),
        ("模板覆盖", f"{t['covered']}/{t['template_count']}", rst.INK),
        ("主机数", str(t["total_hosts"]), rst.INK),
        ("问题数", str(t["total_issues"]),
         rst.WARN if t["total_issues"] else rst.OK),
        ("未知/缺失", str(unknown_count),
         rst.WARN if unknown_count else rst.OK),
        ("缺失模板", str(len(snap["missing"])),
         rst.DANGER if snap["missing"] else rst.OK),
    ]
    kpis.insert(1, ("执行次数", str(snap.get("run_count", t.get("run_count", 0))), rst.INK))

    trend_sec = ""
    empty_trend_html = (
        '<div style="padding:12px 14px;border:1px solid #e0e0e0;background:#ffffff;'
        'font-size:14px;color:#525252;line-height:1.6;">'
        '本期统计窗口内暂无有效巡检数据，无法计算走势。</div>'
    )
    if period == "weekly":
        series = snap.get("daily_series") or []
        trend_body = empty_trend_html
        if series:
            trend_rows = ""
            for e in series:
                score = e.get("avg_score")
                trend_rows += "<tr>" + (
                    td(escape(str(e.get("date", "—"))), mono=True, color=rst.MUTED,
                       nowrap=True)
                    + td("—" if score is None else str(score),
                         color=rst.score_color(score), bold=True, align="right",
                         nowrap=True)
                    + td(str(e.get("total_issues", 0)), align="right", nowrap=True)
                    + td(str(e.get("covered_templates", 0)), align="right", nowrap=True)
                    + td(str(e.get("runs", 0)), align="right", nowrap=True)
                ) + "</tr>"
            svg = rst.trend_svg(series)
            trend_body = (svg + '<div style="margin-top:10px;"></div>' if svg else "")
            trend_body += rst.data_table(
                ["日期", "均分", "问题数", "覆盖模板", "执行次数"], trend_rows)
        trend_sec = rst.section("周内走势（逐日）", trend_body)
    elif period == "monthly":
        series = snap.get("weekly_series") or []
        trend_body = empty_trend_html
        if series:
            trend_rows = ""
            for e in series:
                score = e.get("avg_score")
                trend_rows += "<tr>" + (
                    td(escape(str(e.get("week_start", e.get("date", "—")))), mono=True,
                       color=rst.MUTED, nowrap=True)
                    + td("—" if score is None else str(score),
                         color=rst.score_color(score), bold=True, align="right",
                         nowrap=True)
                    + td(str(e.get("total_issues", 0)), align="right", nowrap=True)
                    + td(str(e.get("days", 0)), align="right", nowrap=True)
                    + td(str(e.get("runs", 0)), align="right", nowrap=True)
                ) + "</tr>"
            svg = rst.trend_svg(series)
            trend_body = (svg + '<div style="margin-top:10px;"></div>' if svg else "")
            trend_body += rst.data_table(
                ["周起始", "均分", "问题数", "有数据天数", "执行次数"], trend_rows)
        trend_sec = rst.section("月度走势（按周）", trend_body)

    # 模板得分表：周/月增加执行次数列；同时展示配置/执行主机、检查项与未知项
    show_runs = period in ("weekly", "monthly")
    rows_html = ""
    for r in snap["rows"]:
        d = r["delta"]
        d_s = "—" if d is None else rst.delta_html(d)
        hosts = int(r.get("hosts") or 0)
        expected_hosts = int(r.get("expected_hosts") or 0)
        skipped_count = int(
            r.get("skipped_host_count") or len(r.get("skipped_hosts") or []) or 0)
        if expected_hosts:
            host_text = f"{hosts} / {expected_hosts}"
            host_color = rst.WARN if skipped_count else ""
        else:
            host_text = str(hosts)
            host_color = ""
        host_html = f"{escape(host_text)}"
        if skipped_count:
            host_html += (
                f'<div style="font-size:12px;color:{rst.WARN};line-height:1.4;">'
                f"跳过 {skipped_count} 台</div>"
            )
        configured_checks = int(r.get("configured_checks") or 0)
        total_checks = int(r.get("total_checks") or 0)
        check_note = ""
        if configured_checks or total_checks:
            check_parts = []
            if configured_checks:
                check_parts.append(f"{configured_checks} 项")
            if total_checks:
                check_parts.append(f"{total_checks} 条")
            check_note = (
                f'<div style="font-size:12px;color:{rst.MUTED};line-height:1.4;">'
                f"{' · '.join(check_parts)}</div>"
            )
        host_html += check_note
        unknown = int(r.get("unknown") or 0)
        if "unknown" in r:
            unknown_html = str(unknown)
            unknown_color = rst.WARN if unknown else ""
        else:
            unknown_html = "—"
            unknown_color = ""
        row_html = (
            td(escape(r["template_name"]), bold=True)
            + td(escape(r["run_at"]), mono=True, color=rst.MUTED, nowrap=True)
            + td(f'{r["score"] if r["score"] is not None else "—"}',
                 color=rst.score_color(r["score"]), bold=True, align="right",
                 nowrap=True)
            + td(d_s, align="right", nowrap=True)
        )
        if show_runs:
            row_html += td(str(r.get("runs", 1)), align="right", nowrap=True)
        row_html += (
            td(host_html, align="right", color=host_color)
            + td(unknown_html, align="right", color=unknown_color, nowrap=True)
            + td(f'{r["warning"]} / {r["error"]} / {r["critical"]}', align="right",
                 nowrap=True)
        )
        rows_html += "<tr>" + row_html + "</tr>"
    for name in snap["missing"]:
        missing_cells = (
            td(f'{escape(name)} <span style="display:inline-block;margin-left:6px;'
               f'padding:1px 8px 2px;border-radius:0;background:#fff1f1;color:#da1e28;'
               f'font-size:12px;font-weight:600;line-height:16px;white-space:nowrap;">缺失</span>',
               bold=True)
            + td("—", color=rst.MUTED)
            + td("—", align="right", color=rst.MUTED)
            + td("—", align="right", color=rst.MUTED)
        )
        if show_runs:
            missing_cells += td("0", align="right", color=rst.MUTED, nowrap=True)
        missing_cells += (
            td("—", align="right", color=rst.MUTED, nowrap=True)
            + td("—", align="right", color=rst.MUTED, nowrap=True)
            + td("—", align="right", color=rst.MUTED, nowrap=True)
        )
        rows_html += "<tr>" + missing_cells + "</tr>"

    # 跳过主机原因提示（模板配置主机与实际执行结果 host_id 差集）
    skipped_parts = []
    for r in snap["rows"]:
        skipped_count = int(
            r.get("skipped_host_count") or len(r.get("skipped_hosts") or []) or 0)
        if skipped_count <= 0:
            continue
        skipped_names = [str(x) for x in (r.get("skipped_hosts") or [])]
        names_txt = f"（{'、'.join(skipped_names)}）" if skipped_names else ""
        skipped_parts.append(f"{r['template_name']} {skipped_count} 台{names_txt}")
    skipped_tr = ""
    if skipped_parts:
        skipped_tr = (
            '<tr><td class="rpt-pad" style="padding:0 24px 12px;">'
            '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
            '<tr><td style="background:#fff8e1;border:1px solid #e0e0e0;'
            'padding:10px 12px;color:#8a6d00;font-size:12px;line-height:1.6;">'
            f"⚠ 以下模板有主机未纳入本期巡检（Zabbix 未监控或引擎跳过）："
            f"{escape('；'.join(skipped_parts))}</td></tr>"
            "</table></td></tr>"
        )

    # 模板检查项覆盖：逐模板逐指标展示检查数/健康/未知/告警错误严重
    check_rows_html = ""
    dq_notes = []
    for r in snap["rows"]:
        for s in r.get("check_stats") or []:
            check_name = str(s.get("check") or "")
            if s.get("configured") is False:
                check_name += "（未配置）"
            check_label = escape(check_name)
            check_rows_html += "<tr>" + (
                td(escape(r["template_name"]), bold=True)
                + td(check_label)
                + td(str(int(s.get("total") or 0)), align="right", nowrap=True)
                + td(str(int(s.get("healthy") or 0)), align="right", nowrap=True)
                + td(str(int(s.get("unknown") or 0)), align="right",
                     color=rst.WARN if int(s.get("unknown") or 0) else "", nowrap=True)
                + td(f'{int(s.get("warning") or 0)} / {int(s.get("error") or 0)} / '
                     f'{int(s.get("critical") or 0)}', align="right", nowrap=True)
            ) + "</tr>"
            if s.get("constant_value") is not None:
                dq_notes.append(
                    f"{r['template_name']} / {check_name}：{int(s.get('total') or 0)} 台均为 "
                    f"{s.get('constant_value')}，疑似监控项取值恒定"
                )
    if check_rows_html:
        coverage_body = rst.data_table(
            ["模板", "检查项", "检查数", "健康", "未知", ("异常", "告/错/严")],
            check_rows_html)
        if dq_notes:
            coverage_body += (
                '<div style="margin-top:10px;padding:10px 12px;background:#fff8e1;'
                'border:1px solid #e0e0e0;font-size:12px;color:#8a6d00;line-height:1.6;">'
                f"⚠ 数据质量提示：{escape('；'.join(dq_notes))}，请核对 Zabbix 监控项采集值。</div>"
            )
    else:
        coverage_body = ""

    # UNKNOWN 明细（监控项不存在/不支持等），不从问题统计中隐去
    unknown_rows_html = ""
    unknown_detail_count = 0
    for r in snap["rows"]:
        for item in r.get("unknown_items") or []:
            unknown_detail_count += 1
            unknown_rows_html += "<tr>" + (
                td(escape(r["template_name"]))
                + td(escape(str(item.get("host") or "")), bold=True)
                + td(escape(str(item.get("check") or "")))
                + td(escape(str(item.get("value") or "")), mono=True, color=rst.MUTED)
            ) + "</tr>"
    if unknown_rows_html:
        unknown_body = (
            f'<div style="margin-bottom:8px;font-size:12px;color:{rst.MUTED};">'
            "监控项不存在/不受支持（Zabbix state=1）或数据无法判定时记为未知，"
            "不计入告  警/错误/严重问题数。</div>"
            + rst.data_table(["模板", "主机", "检查项", "当前值 / 原因"], unknown_rows_html)
        )
    elif unknown_count:
        unknown_body = (
            f'<div style="padding:12px 14px;border:1px solid #e0e0e0;background:#ffffff;'
            f'font-size:14px;color:{rst.MUTED};line-height:1.6;">'
            f"本期有 {unknown_count} 项未知，但旧报告快照未落库未知项明细。</div>"
        )
    else:
        unknown_body = ""

    # 异常明细表
    issues_html = ""
    for i in top_issues:
        sev_clr = rst.sev_color(i.get("severity", ""))
        issues_html += "<tr>" + (
            td(f'<b style="color:{sev_clr}">{escape(str(i.get("severity", "")).upper())}</b>',
               nowrap=True)
            + td(escape(i["host"]))
            + td(escape(i["check"]))
            + td(escape(i["value"]), mono=True, color=rst.MUTED, nowrap=True)
            + td(escape(str(i.get("threshold") or "—")), mono=True, color=rst.MUTED,
                 nowrap=True)
        ) + "</tr>"
    if not issues_html:
        issues_html = ("<tr>" + td("本期无告警/错误/严重级别异常 ✅", color=rst.OK, colspan=5)
                       + "</tr>")

    ai_body = digest.ai_overview or (
        '<p style="margin:0;color:#8d8d8d;">本周期暂无可展示的 AI 分析（AI 未启用或生成失败）。</p>'
    )
    # 结论先行：判定条 → 数据质量提示 → AI 摘要 → KPI → 趋势 → 分类 → 容量 → 明细表
    pieces = rst.brand_header(title, meta)
    pieces += rst.verdict_banner(
        t["avg_score"], issues=t["total_issues"],
        missing=len(snap["missing"]), critical=critical_count, unknown=unknown_count,
    )
    ai_title = {"daily": "AI 整体分析", "weekly": "AI 周度复盘",
                "monthly": "AI 月度复盘"}.get(period, "AI 整体分析")
    pieces += miss_tr + skipped_tr
    pieces += rst.section(ai_title, ai_body)
    pieces += rst.kpi_row(kpis)
    pieces += trend_sec
    pieces += rst.category_section(digest.category_json or {})
    score_body = _score_detail_body(snap.get("rows") or [])
    if score_body:
        pieces += rst.section("五维健康评分", score_body)
    anomaly_body = _anomaly_body(anomaly_summary or {})
    if anomaly_body:
        pieces += rst.section("六类异常与 Top N", anomaly_body)
    from app.services.host_resource_top import render_host_resource_top_html
    resource_top = snap.get("host_resource_top") or []
    pieces += rst.section(
        "主机资源使用率 Top 5",
        render_host_resource_top_html(resource_top),
        note="按资源类型分别取主机峰值（可用内存取最低值）排序；多模板/多实例同主机合并统计",
    )
    trend_body = _trend_risk_body(trend_risks or [])
    if trend_body:
        pieces += rst.section("七类趋势风险与预测", trend_body)
    pieces += rst.capacity_section(capacity_forecasts or [])
    table_headers = ["模板", "最近执行", "得分", "环比"]
    if show_runs:
        table_headers.append("执行次数")
    table_headers += [("主机", "执行/配置"), "未知", ("异常", "告/错/严")]
    table_title = {"daily": "模板得分", "weekly": "模板周度表现",
                   "monthly": "模板月度表现"}.get(period, "模板得分")
    pieces += rst.section(table_title, rst.data_table(table_headers, rows_html))
    if coverage_body:
        pieces += rst.section("模板检查项覆盖", coverage_body)
    if unknown_body:
        unknown_title = "未知/缺失监控项明细"
        if unknown_detail_count:
            unknown_title += f"（{unknown_detail_count} 项）"
        pieces += rst.section(unknown_title, unknown_body)
    pieces += rst.section("异常明细（Top" + (f" {len(top_issues)}" if top_issues else " 无") + "）",
                          rst.data_table(["级别", "主机", "检查项", "当前值", "阈值"], issues_html))

    footer_note = ("本报告由 Zabbix 智能巡检平台自动生成 · "
                 f"{escape(plan.name)} 计划{label}。")
    head = rst.email_head(title)
    return head + rst.body_open() + pieces + rst.body_close(
        footer_note, system_title=system_title or get_product_name())
