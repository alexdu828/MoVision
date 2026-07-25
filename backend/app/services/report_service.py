"""报告生成服务"""

import json
import logging
from html import escape
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

from app.models.models import InspectionTask, InspectionResult, Severity

from dataclasses import dataclass

# AI 风险等级 → 中文（AI 独立业务风险判断，不复用巡检 severity 标签）
RISK_LEVEL_LABELS = {"low": "低", "medium": "中", "high": "高", "critical": "严重"}


@dataclass
class ReportAlertEntry:
    """报告告警条目（含持续时间 / 解决时间，报告生成时现算，不新增数据字段）"""
    host_name: str
    check_name: str
    severity: str
    current_value: str
    unit: str
    triggered_at: datetime | None
    resolved_at: datetime | None
    is_resolved: bool
    duration_hours: float
    result_id: int = 0  # 触发该告警的原始巡检结果 id（用于同源关联 AI 建议）


def compute_report_alerts(results: list, generation_time: datetime) -> tuple[list[ReportAlertEntry], Any]:
    """计算报告告警条目列表与 MTTR（报告生成时现算，不新增数据字段）。

    计算口径（已拍板）：
    - 按 (host_name, check_name) 分组，组内按 checked_at 升序；
    - 每组首个「非健康」(warning/error/critical) 结果的 checked_at 记为 triggered_at；
      其后首个「健康」(healthy) 结果的 checked_at 记为 resolved_at（窗末仍未健康则
      resolved_at=None）；
    - is_resolved = resolved_at is not None；
    - duration_hours = round(((resolved_at or generation_time) - triggered_at)/3600, 1)；
    - 仅输出出现过非健康的条目；
    - mttr = 已解决条目 duration_hours 的均值（保留 1 位小数），无已解决项则为 "—"。
    单次巡检报告场景下，每条即一个检查点，triggered_at=checked_at、resolved_at=None、
    MTTR="—"（仅展示当前非健康项，持续时间=generation_time−triggered_at）。
    """
    unhealthy = {"warning", "error", "critical"}
    groups: dict = defaultdict(list)
    for r in results:
        groups[(r.host_name, r.check_name)].append(r)

    entries: list = []
    durations: list = []
    for (_host, _check), items in groups.items():
        items.sort(key=lambda x: (x.checked_at or datetime.min))
        triggered_at = None
        trigger_sev = None
        trigger_val = ""
        trigger_unit = ""
        trigger_result_id = None
        resolved_at = None
        for r in items:
            # 归一化 severity：本环境 str(枚举) 返回 'Severity.WARNING' 而非 'warning'，
            # 故必须取 .value 才能命中 {"warning","error","critical"} 集合判断。
            sev = r.severity.value if isinstance(r.severity, Severity) else str(r.severity)
            if triggered_at is None:
                if sev in unhealthy:
                    triggered_at = r.checked_at
                    trigger_sev = sev
                    trigger_val = r.current_value or ""
                    trigger_unit = r.unit or ""
                    trigger_result_id = r.id
            elif resolved_at is None and sev == "healthy":
                resolved_at = r.checked_at
                break
        if triggered_at is None:
            continue  # 该组从未非健康，不计入告警列表
        is_resolved = resolved_at is not None
        end = resolved_at or generation_time
        duration_hours = round((end - triggered_at).total_seconds() / 3600, 1)
        if is_resolved:
            durations.append(duration_hours)
        entries.append(ReportAlertEntry(
            host_name=_host,
            check_name=_check,
            severity=trigger_sev or "unknown",
            current_value=trigger_val,
            unit=trigger_unit,
            triggered_at=triggered_at,
            resolved_at=resolved_at,
            is_resolved=is_resolved,
            duration_hours=duration_hours,
            result_id=trigger_result_id or 0,
        ))

    sev_rank = {"critical": 0, "error": 1, "warning": 2}
    entries.sort(key=lambda e: (sev_rank.get(e.severity, 3), e.host_name))

    mttr = round(sum(durations) / len(durations), 1) if durations else "—"
    return entries, mttr


class ReportService:
    """巡检报告生成"""

    def generate_html(self, task: InspectionTask, results: list[InspectionResult], zabbix_alerts: list | None = None, ai_html: str = "", duration_results: list | None = None) -> str:
        """生成 HTML 巡检报告（含矩阵总览、TOP排名、告警列表、AI分析）"""
        sev_color = {"healthy": "#22c55e", "warning": "#f59e0b", "error": "#ef4444", "critical": "#b91c1c", "unknown": "#94a3b8"}
        sev_label = {"healthy": "健康", "warning": "告警", "error": "错误", "critical": "严重", "unknown": "未知"}
        sev_icon = {"healthy": "✅", "warning": "⚠️", "error": "❌", "critical": "🔴", "unknown": "❓"}

        # ─── 数据整理 ───────────────────────────────────
        host_map: dict[str, list[InspectionResult]] = {}
        check_types: dict[str, str] = {}  # check_type -> check_name
        for r in results:
            host_map.setdefault(r.host_name, []).append(r)
            check_types[r.check_type] = r.check_name

        sorted_hosts = sorted(host_map.keys())
        # 按检查结果在模板中的定义顺序排列（dict 保留插入顺序）
        check_types_order = list(check_types.keys())

        # 每个检查类型按 raw_value 排名的 TOP 列表
        top_rankings: dict[str, list] = {}
        for ctype in check_types_order:
            items = []
            for hname, hres in host_map.items():
                for r in hres:
                    if r.check_type == ctype and r.raw_value is not None:
                        items.append((r.raw_value, hname, r.current_value, r.unit, r.severity))
            if len(items) >= 2:
                items.sort(key=lambda x: x[0], reverse=True)
                top_rankings[ctype] = items[:10]

        # 告警列表
        alerts = [r for r in results if r.severity in ("warning", "error", "critical")]
        alerts.sort(key=lambda r: (0 if r.severity == "critical" else 1 if r.severity == "error" else 2, r.host_name))
        n_critical = sum(1 for r in alerts if r.severity == "critical")
        n_error = sum(1 for r in alerts if r.severity == "error")
        n_warning = sum(1 for r in alerts if r.severity == "warning")

        # T2: 持续时间 / 解决时间 / MTTR 计算（报告生成时现算，不新增数据字段）
        _mttr_source = duration_results if duration_results is not None else results
        alert_entries, mttr = compute_report_alerts(_mttr_source, datetime.now())

        # T5: AI 建议注入（join InspectionSuggestion，自建 SessionLocal，不依赖请求级 db）
        ai_suggestions: dict = {}
        ai_suggestions_failed = False
        ai_result_ids = [e.result_id for e in alert_entries if e.result_id]
        if ai_result_ids:
            try:
                from app.database import SessionLocal
                from app.models.models import InspectionSuggestion
                _db = SessionLocal()
                try:
                    _rows = _db.query(InspectionSuggestion).filter(
                        InspectionSuggestion.result_id.in_(ai_result_ids),
                        InspectionSuggestion.source == "ai",
                    ).all()
                    ai_suggestions = {
                        s.result_id: {
                            "text": s.suggestion or "",
                            "detail": (s.detail_json if isinstance(s.detail_json, dict) else None),
                            "generated_at": s.generated_at,
                        } for s in _rows
                    }
                finally:
                    _db.close()
            except Exception as e:
                logger.warning("报告注入 AI 建议失败（降级跳过）: %s", e)
                ai_suggestions_failed = True

        # 设备评分
        host_scores: dict[str, float] = {}
        for hname, hres in host_map.items():
            sv = {"healthy": 100, "warning": 60, "error": 30, "critical": 0, "unknown": 50}
            scores = [sv.get(r.severity, 50) for r in hres]
            host_scores[hname] = round(sum(scores) / len(scores), 1) if scores else 0

        # ─── HTML 构建 ──────────────────────────────────
        FRESHNESS_THRESHOLD_MINUTES = 10
        report_gen_time = datetime.now()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # 摘要卡片
        total = task.total_checks or 0
        healthy = task.healthy_count or 0
        warning = task.warning_count or 0
        error = task.error_count or 0
        critical = task.critical_count or 0
        hosts_n = task.total_hosts or 0
        score = task.overall_score or 0

        # MTTR 展示值（数值+h，无已解决项显示 —）
        mttr_display = f"{mttr}h" if isinstance(mttr, (int, float)) else "—"

        # 矩阵表
        matrix_rows = ""
        for hname in sorted_hosts:
            hres = host_map[hname]
            ip = hres[0].host_ip if hres else ""

            vals = {r.check_type: r for r in hres}
            cells = ""
            for ctype in check_types_order:
                r = vals.get(ctype)
                if r and r.raw_value is not None:
                    val = r.current_value
                    # 只有百分比类指标显示 MiniBar
                    is_pct = r.unit and "%" in r.unit
                    if not is_pct and r.check_type in ("cpu_usage", "cpu_load", "memory_usage", "memory_available", "disk_usage", "ping_loss"):
                        is_pct = True
                    if is_pct and 0 <= r.raw_value <= 100:
                        pct = r.raw_value
                        bar_class = 'mb-g' if r.severity == 'healthy' else 'mb-a' if r.severity == 'warning' else 'mb-r'
                        cells += f'<td><div class="minibar"><div class="minibar-track"><div class="minibar-fill {bar_class}" style="width:{min(pct,100):.0f}%"></div></div><span class="minibar-val">{val}</span></div></td>'
                    else:
                        cells += f'<td style="font-weight:600;font-size:12px">{val}</td>'
                elif r:
                    cells += f'<td class="value-na">{r.current_value}</td>'
                else:
                    cells += '<td class="value-na">—</td>'
            matrix_rows += f"""<tr>
                <td style="text-align:left"><span class="matrix-host">{hname}</span></td>
                <td style="text-align:left"><span class="matrix-ip">{ip or "—"}</span></td>
                <td style="text-align:center"><span class="matrix-score" style="color:{host_scores.get(hname,0)>=90 and "#16a34a" or host_scores.get(hname,0)>=70 and "#d97706" or "#dc2626"}">{int(host_scores.get(hname,0))}</span></td>
                {cells}
            </tr>"""

        check_headers = "".join(f'<th>{check_types.get(ct, ct)}</th>' for ct in check_types_order)

        # TOP 排名区块
        top_sections = ""
        for ctype in check_types_order:
            ranking = top_rankings.get(ctype)
            if not ranking or len(ranking) < 2:
                continue
            cname = check_types.get(ctype, ctype)
            rows = ""
            for idx, (val, hn, cv, unit, sev) in enumerate(ranking[:5], 1):
                c = sev_color.get(sev, "#333")
                rows += f"""<tr><td class="rank">#{idx}</td><td class="top-host">{hn}</td><td class="top-metric" style="color:{c}">{cv}<span class="top-raw"> {unit}</span></td></tr>"""
            top_sections += f"""<div class="top10-card"><div class="top10-title">🏆 {cname} TOP5</div>
                <table class="top10-table"><thead><tr><th style="width:40px">排名</th><th>主机</th><th>值</th></tr></thead><tbody>{rows}</tbody></table></div>"""

        # 告警区块（巡检告警：表格化，新增 持续时间 / 解决时间 两列）
        alert_html = ""
        zsv = {"0": "info", "1": "info", "2": "warning", "3": "warning", "4": "critical", "5": "critical"}
        zsl = {"0": "未分类", "1": "信息", "2": "警告", "3": "一般", "4": "严重", "5": "灾难"}
        if alert_entries:
            rows = ""
            for e in alert_entries:
                sev_c = sev_color.get(e.severity, "#333")
                triggered_str = e.triggered_at.strftime("%Y-%m-%d %H:%M:%S") if e.triggered_at else "—"
                resolved_str = e.resolved_at.strftime("%Y-%m-%d %H:%M:%S") if e.resolved_at else "—"
                status_label = "已解决" if e.is_resolved else "未解决"
                status_cls = "resolved" if e.is_resolved else "unresolved"
                rows += (
                    f'<tr>'
                    f'<td data-label="主机">{e.host_name}</td>'
                    f'<td data-label="告警项">{e.check_name}</td>'
                    f'<td data-label="严重级别"><span class="sev-badge" style="color:{sev_c};background:{sev_c}1a">{sev_label.get(e.severity, e.severity)}</span></td>'
                    f'<td data-label="触发时间" class="mono">{triggered_str}</td>'
                    f'<td data-label="状态"><span class="status-{status_cls}">{status_label}</span></td>'
                    f'<td data-label="持续时间" class="mono">{e.duration_hours}h</td>'
                    f'<td data-label="解决时间" class="mono">{resolved_str}</td>'
                    f'</tr>'
                )
                # AI 一句式建议（同源关联 result_id）
                # 有 result_id 就始终渲染：有建议出全文，无建议显式占位，
                # 避免读不到时静默留白、被误读成「无问题」。
                if e.result_id:
                    ai = ai_suggestions.get(e.result_id)
                    ai_badge_cls = ""
                    ai_text_cls = ""
                    if ai and ai.get("detail"):
                        # P2: 结构化 JSON 卡片渲染
                        detail = ai["detail"]
                        summary = escape(str(detail.get("summary") or ""))
                        risk_level = detail.get("risk_level") or "medium"
                        risk_cn = RISK_LEVEL_LABELS.get(risk_level, "中")
                        card = ['<span class="ai-badge">AI</span>']
                        card.append('<div class="ai-structured">')
                        card.append(
                            f'<div class="ai-summary-line"><span class="ai-summary-label">结论</span>{summary}</div>'
                        )
                        card.append(
                            f'<span class="risk-badge risk-{escape(risk_level)}">{escape(risk_cn)}</span>'
                        )
                        key_findings = detail.get("key_findings") or []
                        if key_findings:
                            lis = "".join(f"<li>{escape(str(k))}</li>" for k in key_findings)
                            card.append(
                                f'<div class="ai-sub"><span class="ai-sub-label">关键发现</span>'
                                f'<ul class="ai-sub-list">{lis}</ul></div>'
                            )
                        recommendations = detail.get("recommendations") or []
                        if recommendations:
                            lis = "".join(f"<li>{escape(str(r))}</li>" for r in recommendations)
                            card.append(
                                f'<div class="ai-sub"><span class="ai-sub-label">处置建议</span>'
                                f'<ul class="ai-sub-list">{lis}</ul></div>'
                            )
                        card.append("</div>")
                        # 新鲜度标签（复用 generated_at，10 分钟内标「刚刚分析」）
                        gen_at = ai.get("generated_at")
                        if gen_at is not None:
                            if (report_gen_time - gen_at).total_seconds() <= FRESHNESS_THRESHOLD_MINUTES * 60:
                                fresh = f"🟢 刚刚分析 · {gen_at.strftime('%H:%M')}"
                            else:
                                fresh = f"分析于 {gen_at.strftime('%H:%M')} 生成"
                            card.append(f'<span class="ai-freshness">{escape(fresh)}</span>')
                        ai_disp = "".join(card)
                    elif ai and ai.get("text"):
                        # 老数据兜底：纯文本一句话 + 新鲜度
                        ai_disp = (
                            f'<span class="ai-badge">AI</span>'
                            f'<span class="ai-suggestion-text">{escape(ai["text"])}</span>'
                        )
                        gen_at = ai.get("generated_at")
                        if gen_at is not None:
                            if (report_gen_time - gen_at).total_seconds() <= FRESHNESS_THRESHOLD_MINUTES * 60:
                                fresh = f"🟢 刚刚分析 · {gen_at.strftime('%H:%M')}"
                            else:
                                fresh = f"分析于 {gen_at.strftime('%H:%M')} 生成"
                            ai_disp += f'<span class="ai-freshness">{escape(fresh)}</span>'
                    else:
                        ai_disp = "AI 暂不可用，未生成分析建议" if ai_suggestions_failed else "本次巡检未生成 AI 建议"
                        ai_badge_cls = " ai-badge-muted"
                        ai_text_cls = " ai-suggestion-muted"
                    rows += (
                        f'<tr class="ai-suggestion-row">'
                        f'<td colspan="7" class="ai-suggestion-cell">'
                        f'{ai_disp}'
                        f'</td></tr>'
                    )
            alert_html = (
                f'<div class="alert-table-wrap"><table class="alert-table">'
                f'<thead><tr><th>主机</th><th>告警项</th><th>严重级别</th><th>触发时间</th>'
                f'<th>状态</th><th>持续时间</th><th>解决时间</th></tr></thead>'
                f'<tbody>{rows}</tbody></table></div>'
            )
        za = zabbix_alerts or []
        if za:
            zitems = "".join(
                f'<div class="alert-item alert-{zsv.get(str(a.get("severity","0")),"warning")}"><span class="dot-{zsv.get(str(a.get("severity","0")),"warning")}"></span><strong>{a.get("name","")}</strong> <span style="color:#64748b;font-size:12px">({zsl.get(str(a.get("severity","0")),"?")})</span></div>'
                for a in za[:20]
            )
            alert_html += f'<div style="margin-top:12px"><strong>Zabbix 告警</strong> <span style="color:#64748b;font-size:12px">({len(za)}条)</span></div><div class="alert-list">{zitems}</div>'
        if not alert_html:
            alert_html = '<div class="no-alert"><div class="no-alert-icon">\u2705</div><p>本次巡检未发现任何告警</p></div>'


        ai_items = []
        if n_critical or n_error:
            ai_items.append("<li><strong>异常主机</strong>：以下主机存在需要立即处理的问题")
            for r in alerts:
                if r.severity in ("critical", "error"):
                    ai_items.append(f"  — {r.host_name}：{r.check_name} 值={r.current_value}{r.unit}（{sev_label[r.severity]}）")
            ai_items.append("</li>")
        if n_warning:
            ai_items.append("<li><strong>关注项</strong>：以下指标接近阈值，建议关注")
            for r in alerts:
                if r.severity == "warning":
                    ai_items.append(f"  — {r.host_name}：{r.check_name} 值={r.current_value}{r.unit}")
            ai_items.append("</li>")
        if not ai_items:
            check_summary = f"共检查 {hosts_n} 台主机、{total} 项指标，全部正常"
            ai_items.append(f"<li>{check_summary}，系统运行状态良好。</li>")

        # TOP 趋势分析
        for ctype, ranking in top_rankings.items():
            if len(ranking) >= 3:
                cname = check_types.get(ctype, ctype)
                max_val, max_host = ranking[0][0], ranking[0][1]
                min_val, min_host = ranking[-1][0], ranking[-1][1]
                ai_items.append(f"<li><strong>{cname} 分析</strong>：最高 {max_host}（{max_val}），最低 {min_host}（{min_val}），差异 {max_val - min_val:.1f}。</li>")
                break  # 只分析第一个有排名的指标

        ai_analysis = f"""<div class="ai-content">
            <h3>📊 巡检概况</h3>
            <p>本次巡检覆盖 <strong>{hosts_n}</strong> 台主机，<strong>{total}</strong> 项检查指标。
            健康 <strong>{healthy}</strong> 项、告警 <strong>{warning}</strong> 项、错误 <strong>{error}</strong> 项、严重 <strong>{critical}</strong> 项。
            综合健康度评分 <strong>{score}</strong> 分。</p>
            <h3>🔍 异常分析</h3>
            <ul class="ai-list">{"".join(ai_items)}</ul>
            <h3>💡 优化建议</h3>
            <ul class="ai-list">
                <li><strong>告警处理</strong>：请优先处理严重和错误级别的告警项，在 Zabbix 中查看详情。</li>
                <li><strong>趋势关注</strong>：对启用趋势分析的指标，关注偏离基线的异常点。</li>
                <li><strong>阈值优化</strong>：如频繁误告警，可适当调整告警阈值。</li>
            </ul>
        </div>"""

        # AI 状态徽标：已生成(绿) / 生成中(琥珀)。单报告 AI 为后台异步，
        # 报告渲染时若 ai_html 尚未落库则显示「生成中」，刷新即可见「已生成」。
        if ai_html:
            ai_badge = ('<span style="font-size:12px;font-weight:600;color:#16a34a;background:#dcfce7;'
                        'border:1px solid #86efac;border-radius:999px;padding:2px 10px;vertical-align:middle;'
                        'margin-left:8px">✓ AI 已生成</span>')
            ai_section = f'<div class="section"><h2>💡 AI 智能分析{ai_badge}</h2><div class="ai-content">{ai_html}</div></div>'
        else:
            ai_badge = ('<span style="font-size:12px;font-weight:600;color:#b45309;background:#fef3c7;'
                        'border:1px solid #fcd34d;border-radius:999px;padding:2px 10px;vertical-align:middle;'
                        'margin-left:8px">⏳ AI 生成中…</span>')
            ai_section = f'<div class="section"><h2>💡 AI 智能分析{ai_badge}</h2>{ai_analysis}</div>'

        html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>巡检报告 - {task.template_name}</title>
<style>

* {{ margin:0; padding:0; box-sizing:border-box; }}
body {{
    font-family: -apple-system, 'Microsoft YaHei', 'PingFang SC', sans-serif;
    background: #f4f6f9; color: #1e293b; font-size: 13px; line-height: 1.5;
}}
.report-container {{ max-width: 1480px; margin: 0 auto; background: #fff; min-height: 100vh; box-shadow: 0 0 20px rgba(0,0,0,0.05); }}

/* Header */
.report-header {{ background: linear-gradient(135deg, #1a2236, #1e2a40, #1a2236); color: #fff; padding: 16px 24px 12px; }}
.header-top {{ display: flex; justify-content: space-between; align-items: center; }}
.logo-area {{ display: flex; align-items: center; gap: 12px; }}
.logo-icon {{ font-size: 22px; width: 40px; height: 40px; background: rgba(255,255,255,0.1); border-radius: 10px; display: flex; align-items: center; justify-content: center; }}
.report-title {{ font-size: 20px; font-weight: 700; letter-spacing: .5px; }}
.report-subtitle {{ font-size: 12px; opacity: .75; margin-top: 2px; }}
.meta-tag {{ background: rgba(255,255,255,0.1); padding: 4px 12px; border-radius: 12px; font-size: 11px; font-weight: 500; }}
.header-actions {{ display: flex; gap: 8px; }}
.export-btn {{ background: rgba(255,255,255,0.15); color: #fff; padding: 5px 14px; border-radius: 6px; font-size: 11px; font-weight: 600; text-decoration: none; transition: background .15s; }}
.export-btn:hover {{ background: rgba(255,255,255,0.25); }}
.export-btn-pdf {{ background: rgba(220,38,38,0.3); }}

/* Info bar */
.info-bar {{ display: flex; background: #fff; border-bottom: 1px solid #e2e8f0; }}
.info-item {{ flex: 1; padding: 10px 16px; text-align: center; border-right: 1px solid #f1f5f9; font-size: 11px; }}
.info-item:last-child {{ border-right: none; }}
.info-label {{ font-size: 9px; color: #94a3b8; text-transform: uppercase; letter-spacing: .5px; font-weight: 600; }}
.info-value {{ font-size: 11px; font-weight: 600; color: #1e293b; }}

/* Summary cards */
.summary-cards {{ display: flex; gap: 12px; padding: 20px 36px; }}
.card {{ flex: 1; min-width: 100px; padding: 18px 14px; border-radius: 10px; text-align: center; color: #fff; box-shadow: 0 4px 12px rgba(0,0,0,.15); font-weight: 500; }}
.card-num {{ font-size: 32px; font-weight: 800; line-height: 1; font-family: JetBrains Mono, monospace; }}
.card-lbl {{ font-size: 11px; opacity: .85; margin-top: 4px; }}
.card-total {{ background: linear-gradient(135deg, #2c3e6b, #1a2648); }}
.card-healthy {{ background: linear-gradient(135deg, #1a7a4a, #155e38); }}
.card-warning {{ background: linear-gradient(135deg, #8a6020, #6a4a18); }}
.card-error {{ background: linear-gradient(135deg, #9a2c2c, #7a2020); }}
.card-critical {{ background: linear-gradient(135deg, #9a2c2c, #7a2020); }}
.card-mttr {{ background: linear-gradient(135deg, #3b5b8c, #2a4a78); }}

/* Sections */
.section {{ padding: 20px 36px; border-top: 1px solid #f1f5f9; }}
.section h2 {{ font-size: 14px; font-weight: 700; color: #1e293b; margin-bottom: 10px; display: flex; align-items: center; gap: 8px; }}

/* Matrix table */
.table-wrap {{ overflow-x: auto; border: 1px solid #e2e8f0; border-radius: 8px; }}
.matrix-table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
.matrix-table th {{ background: #f8fafc; padding: 8px 10px; text-align: center; border-bottom: 2px solid #e2e8f0; color: #94a3b8; font-size: 10px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px; white-space: nowrap; position: sticky; top: 0; }}
.matrix-table th:first-child {{ text-align: left; min-width: 180px; }}
.matrix-table td {{ padding: 7px 10px; text-align: center; border-bottom: 1px solid #f1f5f9; }}
.matrix-table tr:nth-child(even) td {{ background: #fafafa; }}
.matrix-table tr:hover td {{ background: #f0f5ff; }}
.matrix-host {{ font-weight: 600; color: #1e293b; }}
.matrix-ip {{ color: #94a3b8; font-size: 10px; margin-left: 6px; }}
.badge {{ display: inline-block; padding: 2px 8px; border-radius: 10px; font-size: 10px; font-weight: 700; color: #fff; margin-left: 6px; }}
.value-na {{ color: #cbd5e1; }}

/* TOP cards */
.top-grid {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 12px; }}
.top10-card {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px; }}
.top10-title {{ font-size: 13px; font-weight: 700; margin-bottom: 8px; padding-bottom: 6px; border-bottom: 2px solid #334155; display: inline-block; }}
.top10-table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
.top10-table th {{ padding: 5px 8px; text-align: left; color: #64748b; font-size: 10px; border-bottom: 1px solid #e2e8f0; }}
.top10-table td {{ padding: 5px 8px; border-bottom: 1px solid #f1f5f9; }}
.rank {{ font-weight: 800; color: #475569; width: 30px; }}
.top-metric {{ font-weight: 600; }}
.top-raw {{ color: #94a3b8; font-weight: 400; font-size: 11px; margin-left: 6px; }}

/* Alerts */
.alert-list {{ display: flex; flex-direction: column; gap: 4px; }}
.alert-item {{ padding: 8px 12px; border-radius: 6px; font-size: 12px; font-weight: 500; }}
.alert-critical {{ background: #fef2f2; color: #7f1d1d; border-left: 3px solid #ef4444; font-size: 12px; }}
.alert-error {{ background: #fef2f2; color: #991b1b; border-left: 3px solid #ef4444; }}
.alert-warning {{ background: #fffbeb; color: #92400e; border-left: 3px solid #f59e0b; font-size: 12px; }}
.dot-critical, .dot-error {{ display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 6px; }}
.dot-critical {{ background: #b91c1c; }} .dot-error {{ background: #ef4444; }} .dot-warning {{ background: #f59e0b; }}
.no-alert {{ text-align: center; padding: 24px; background: #f8fafc; border-radius: 8px; color: #94a3b8; }}
.no-alert-icon {{ font-size: 32px; margin-bottom: 6px; }}

/* Alert table (持续时间 / 解决时间) */
.alert-table-wrap {{ overflow-x: auto; border: 1px solid #e2e8f0; border-radius: 8px; }}
.alert-table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
.alert-table th {{ background: #f8fafc; padding: 8px 10px; text-align: left; border-bottom: 2px solid #e2e8f0; color: #94a3b8; font-size: 10px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px; white-space: nowrap; }}
.alert-table td {{ padding: 7px 10px; border-bottom: 1px solid #f1f5f9; white-space: nowrap; }}
.alert-table tr:nth-child(even) td {{ background: #fafafa; }}
.alert-table tr:hover td {{ background: #f0f5ff; }}
.sev-badge {{ display: inline-block; padding: 2px 8px; border-radius: 10px; font-size: 10px; font-weight: 700; }}
.status-resolved {{ color: #16a34a; font-weight: 600; }}
.status-unresolved {{ color: #dc2626; font-weight: 600; }}
.mono {{ font-family: 'JetBrains Mono', monospace; }}

/* AI 一句式建议（报告告警表内注入） */
.ai-suggestion-row {{ background: #f8faff; }}
.ai-suggestion-row:hover td {{ background: #f0f5ff; }}
.ai-suggestion-cell {{ padding: 6px 10px !important; white-space: normal !important; }}
.ai-badge {{ display: inline-block; margin-right: 6px; padding: 0 5px; border-radius: 3px; font-size: 9px; font-weight: 600; background: #f5f3ff; color: #7c3aed; border: 1px solid #ede9fe; vertical-align: middle; }}
.ai-suggestion-text {{ font-size: 12px; color: #475569; }}
.ai-badge-muted {{ background: #f1f5f9; color: #94a3b8; border-color: #e2e8f0; }}
.ai-suggestion-muted {{ color: #94a3b8; font-style: italic; }}

/* P2: AI 结构化建议卡片 */
.ai-structured {{ display:inline-block; vertical-align:top; max-width:92%; }}
.ai-summary-label, .ai-sub-label {{ font-weight:600; color:#7c3aed; margin-right:4px; }}
.risk-badge {{ display:inline-block; padding:1px 8px; border-radius:10px; font-size:10px; font-weight:700; margin-left:6px; vertical-align:middle; }}
.risk-low {{ background:#dcfce7; color:#15803d; }}
.risk-medium {{ background:#fef9c3; color:#a16207; }}
.risk-high {{ background:#ffedd5; color:#c2410b; }}
.risk-critical {{ background:#fee2e2; color:#b91c1c; }}
.ai-sub {{ margin-top:2px; font-size:12px; color:#475569; }}
.ai-sub-list {{ display:inline; margin:0; padding-left:14px; }}
.ai-sub-list li {{ margin:0; }}
.ai-freshness {{ display:inline-block; margin-left:10px; font-size:10px; color:#94a3b8; font-style:italic; vertical-align:bottom; }}

/* AI */
.ai-content {{ background: #f0f9ff; border: 1px solid #bae6fd; border-radius: 8px; padding: 16px 20px; font-size: 12px; line-height: 1.7; color: #1e3a5f; }}
.ai-content h3 {{ color: #0284c7; font-size: 13px; margin: 12px 0 6px; padding-bottom: 4px; border-bottom: 1px solid #bae6fd; }}
.ai-content h3:first-child {{ margin-top: 0; }}
.ai-content p, .ai-content li {{ margin: 3px 0; }}
.ai-content strong {{ font-weight: 600; }}
.ai-content ul.ai-list {{ margin: 4px 0; padding-left: 0; list-style: none; }}
.ai-content ul.ai-list li {{ margin: 2px 0 2px 10px; padding-left: 12px; position: relative; }}
.ai-content ul.ai-list li::before {{ content: "•"; position: absolute; left: 0; color: #0284c7; }}

/* Footer */
.footer {{ text-align: center; padding: 16px 32px; border-top: 1px solid #e2e8f0; color: #94a3b8; font-size: 11px; }}

/* Print */
@media print {{
    body {{ background: #fff; font-size: 10px; }}
    .report-container {{ box-shadow: none; max-width: 100%; }}
    .report-header {{ padding: 12px 16px !important; }}
    .section {{ padding: 10px 16px !important; break-inside: avoid; }}
    .section h2 {{ font-size: 12px !important; margin-bottom: 6px !important; }}
    .summary-cards {{ padding: 10px 16px !important; gap: 6px !important; }}
    .card {{ padding: 8px 4px !important; }}
    .card-num {{ font-size: 18px !important; }}
    .card-lbl {{ font-size: 9px !important; }}
    .matrix-table {{ font-size: 9px !important; }}
    .matrix-table th, .matrix-table td {{ padding: 4px 6px !important; }}
    .info-bar {{ font-size: 9px; }}
    .info-item {{ padding: 6px 8px; }}
    .top-grid {{ gap: 6px; }}
    .top10-card {{ padding: 8px; }}
}}
@page {{ size: A4 landscape; margin: 0.6cm 0.8cm; }}

/* 移动端自适应 (最小适配 375px) */
@media (max-width: 768px) {{
    body {{ font-size: 14px; }}
    .summary-cards {{ flex-direction: column; }}
    .card-num {{ font-size: 20px; }}
    .info-value {{ font-size: 13px; }}
    .report-header {{ padding: 14px 16px 10px; }}
    .report-title {{ font-size: 17px; }}
    .section {{ padding: 16px; }}
    .info-bar {{ flex-wrap: wrap; }}
    .info-item {{ flex: 1 1 33%; }}
    /* 告警表格转为卡片式，避免窄屏挤压/溢出 */
    .alert-table-wrap {{ border: none; }}
    .alert-table thead {{ display: none; }}
    .alert-table, .alert-table tbody, .alert-table tr, .alert-table td {{ display: block; width: 100%; }}
    .alert-table tr {{ margin-bottom: 10px; border: 1px solid #e2e8f0; border-radius: 8px; padding: 2px 10px; }}
    .alert-table tr:hover td {{ background: transparent; }}
    .alert-table td {{ border: none; padding: 6px 0; display: flex; justify-content: space-between; align-items: center; white-space: normal; }}
    .alert-table td::before {{ content: attr(data-label); font-weight: 600; color: #64748b; margin-right: 12px; }}
    .alert-table td.mono {{ font-size: 13px; }}
}}

/* Mini Bar */
.minibar {{ display: flex; align-items: center; gap: 4px; }}
.minibar-track {{ flex: 1; height: 4px; background: #e2e8f0; border-radius: 2px; overflow: hidden; }}
.minibar-fill {{ height: 100%; border-radius: 2px; }}
.minibar-val {{ font-size: 10px; font-family: JetBrains Mono, monospace; width: 36px; text-align: right; color: #64748b; }}
.mb-g {{ background: #4ade80; }}
.mb-a {{ background: #f59e0b; }}
.mb-r {{ background: #ef4444; }}
</style>
</head>
<body>
<div class="report-container">
    <!-- 头部 -->
    <div class="report-header">
        <div class="header-top">
            <div class="logo-area">
                <div class="logo-icon">🔍</div>
                <div>
                    <div class="report-title">系统巡检报告</div>
                    <div class="report-subtitle">{task.template_name}</div>
                </div>
            </div>
            <div class="header-actions">
                <a class="export-btn" onclick="downloadReport('html')">HTML</a>
                <a class="export-btn export-btn-pdf" onclick="downloadReport('pdf')">PDF</a>
            </div>
        </div>
    </div>
    <!-- 信息栏 -->
    <div class="info-bar">
        <div class="info-item"><span class="info-label">巡检时间</span><span class="info-value">{task.started_at.strftime("%Y-%m-%d %H:%M:%S") if task.started_at else '—'}</span></div>
        <div class="info-item"><span class="info-label">巡检方式</span><span class="info-value">{'定时任务' if (task.trigger_type or '').startswith('scheduled') else '手动执行'}</span></div>
        <div class="info-item"><span class="info-label">执行耗时</span><span class="info-value">{task.duration_seconds or 0:.1f}s</span></div>
        <div class="info-item"><span class="info-label">检查主机</span><span class="info-value">{hosts_n} 台</span></div>
        <div class="info-item"><span class="info-label">检查指标</span><span class="info-value">{total} 项</span></div>
    </div>

    <!-- 总览卡片 -->
    <div class="summary-cards">
        <div class="card card-total"><div class="card-num">{total}</div><div class="card-lbl">检查指标</div></div>
        <div class="card card-healthy"><div class="card-num">{healthy}</div><div class="card-lbl">健康</div></div>
        <div class="card card-warning"><div class="card-num">{n_warning + sum(1 for a in (zabbix_alerts or []) if int(a.get("severity",0))==2)}</div><div class="card-lbl">告警</div></div>
        <div class="card card-error"><div class="card-num">{n_error + sum(1 for a in (zabbix_alerts or []) if int(a.get("severity",0))==3)}</div><div class="card-lbl">错误</div></div>
        <div class="card card-critical"><div class="card-num">{n_critical + sum(1 for a in (zabbix_alerts or []) if int(a.get("severity",0))>=4)}</div><div class="card-lbl">严重</div></div>
        <div class="card card-mttr" title="MTTR = 已解决告警 (解决时间 − 触发时间) 的平均值"><div class="card-num">{mttr_display}</div><div class="card-lbl">MTTR (h)</div></div>
    </div>

    <!-- 矩阵总览 -->
    <div class="section">
        <h2>📊 指标矩阵总览</h2>
        <div class="table-wrap">
            <table class="matrix-table">
                <thead><tr><th style="text-align:left;min-width:140px">主机</th><th style="text-align:left;min-width:100px">IP</th><th>评分</th>{check_headers}</tr></thead>
                <tbody>{matrix_rows}</tbody>
            </table>
        </div>
    </div>

    <!-- TOP 排名 -->
    {f'<div class="section"><h2>🏆 TOP 指标排名</h2><div class="top-grid">{top_sections}</div></div>' if top_sections else ''}

    <!-- 告警列表 -->
    <div class="section">
        <h2>🚨 异常告警 <span style="font-size:13px;color:#64748b;font-weight:400">(巡检 {len(alert_entries)}条 | Zabbix {len(za)}条)</span></h2>
        {alert_html}
    </div>

    {ai_section}

    <!-- 页脚 -->
    <div class="footer">
        <p>本报告由 <strong>Zabbix 智能巡检系统</strong> 自动生成</p>
        <p style="margin-top:2px">生成时间: {now_str}</p>
    </div>
</div>
<script>
function downloadReport(fmt) {{
  var url = window.location.href;
  if (fmt === "pdf") {{
    url = url.replace("fmt=html", "fmt=pdf");
  }}
  if (fmt === "html") {{
    var a = document.createElement("a");
    a.href = url;
    a.download = "";
    a.click();
  }} else {{
    window.open(url);
  }}
}}
</script>
</body>
</html>"""
        return html

    def generate_json(self, task: InspectionTask, results: list[InspectionResult]) -> str:
        """生成 JSON 巡检报告"""
        host_map: dict[str, list] = {}
        for r in results:
            host_map.setdefault(r.host_name, []).append({
                "host_id": r.host_id, "host_ip": r.host_ip,
                "check_type": r.check_type, "check_name": r.check_name,
                "item_key": r.item_key, "current_value": r.current_value,
                "raw_value": r.raw_value, "unit": r.unit,
                "severity": r.severity, "has_anomaly": r.has_anomaly,
                "anomaly_detail": r.anomaly_detail,
            })

        devices = []
        for hname, metrics in sorted(host_map.items()):
            sv = {"healthy": 100, "warning": 60, "error": 30, "critical": 0, "unknown": 50}
            scores = [sv.get(m["severity"], 50) for m in metrics]
            devices.append({
                "host_name": hname, "host_ip": metrics[0]["host_ip"],
                "score": round(sum(scores) / len(scores), 1) if scores else 0,
                "healthy": sum(1 for m in metrics if m["severity"] == "healthy"),
                "warning": sum(1 for m in metrics if m["severity"] == "warning"),
                "error": sum(1 for m in metrics if m["severity"] in ("error", "critical")),
                "metrics": metrics,
            })

        data = {
            "report_id": task.id, "template_name": task.template_name,
            "executed_at": task.started_at.isoformat() if task.started_at else None,
            "duration_seconds": task.duration_seconds,
            "trigger_type": task.trigger_type, "overall_score": task.overall_score,
            "summary": {
                "total_hosts": task.total_hosts, "total_checks": task.total_checks,
                "healthy": task.healthy_count, "warning": task.warning_count,
                "error": task.error_count, "critical": task.critical_count,
            },
            "alerts": [
                {"host": r.host_name, "check": r.check_name, "value": r.current_value,
                 "severity": r.severity, "warning": r.warning_threshold, "error": r.error_threshold}
                for r in results if r.severity in ("warning", "error", "critical")
            ],
            "devices": devices,
        }
        return json.dumps(data, ensure_ascii=False, indent=2, default=str)


    def generate_periodic_html(self, task: Any, period: str = "daily") -> str:
        """日/周/月报 -- 复用 generate_html 基础格式 + 趋势（仅周/月报）"""
        from app.models.models import InspectionTask as IT
        from app.models.models import InspectionResult as IR
        from app.database import SessionLocal
        from collections import defaultdict

        period_label = {"daily": "\u65e5\u62a5", "weekly": "\u5468\u62a5", "monthly": "\u6708\u62a5"}.get(period, period)
        period_icon = {"daily": "", "weekly": "\U0001f4ca ", "monthly": "\U0001f4c8 "}.get(period, "")

        db = SessionLocal()
        try:
            start = task.date_start or datetime.now()
            end = task.date_end or datetime.now()
            db_tasks = db.query(IT).filter(
                IT.status == "completed", IT.finished_at >= start, IT.finished_at <= end
            ).all()
            if not db_tasks:
                db_tasks = db.query(IT).filter(IT.status == "completed").order_by(IT.id.desc()).limit(1).all()
            if not db_tasks:
                return "<h2>\u6682\u65e0\u5de1\u68c0\u6570\u636e</h2>"

            all_results = []
            for dt in db_tasks:
                all_results.extend(db.query(IR).filter(IR.task_id == dt.id).all())

            groups = defaultdict(list)
            for r in all_results:
                groups[(r.host_name, r.check_type)].append(r)

            synth_results = []
            for (hname, ctype), items in groups.items():
                base = items[0]
                vals = [r.raw_value for r in items if r.raw_value is not None]
                avg_val = sum(vals) / len(vals) if vals else None
                # 取组内最新一条结果，沿用采集时已格式化（值映射/运行时间转换）的 current_value
                latest = max(items, key=lambda r: getattr(r, "id", 0) or 0)
                synth_results.append(IR(
                    id=latest.id,  # 复用最新真实巡检结果 id，使 AI 建议可同源关联（Q4 同源展示）
                    task_id=db_tasks[-1].id, host_id=base.host_id,
                    host_name=base.host_name, host_ip=getattr(base, "host_ip", ""),
                    check_type=base.check_type, check_name=base.check_name,
                    item_key=base.item_key, unit=base.unit,
                    current_value=latest.current_value or base.current_value,
                    raw_value=avg_val, severity=base.severity,
                    warning_threshold=getattr(base, "warning_threshold", ""),
                    error_threshold=getattr(base, "error_threshold", ""),
                    has_anomaly=getattr(base, "has_anomaly", False),
                    anomaly_detail=getattr(base, "anomaly_detail", ""),
                ))

            synth = db_tasks[-1]
            synth.template_name = period_icon + period_label + " -- " + (synth.template_name or "\u5de1\u68c0\u62a5\u544a")
            html = self.generate_html(synth, synth_results, zabbix_alerts=None, ai_html=task.ai_overview or "", duration_results=all_results)
            if period == "daily":
                return html

            data = (task.summary_json or {}).get("current", {})
            delta = (task.summary_json or {}).get("delta", {})
            trend = data.get("trend", [])
            if trend:
                max_s = max((t.get("score", 0) for t in trend), default=100)
                bars = "".join(
                    '<div class="trend-bar-col"><span class="trend-val">' + str(int(t.get("score", 0))) + '</span><div class="trend-bar" style="height:' + str(max(4, int(t.get("score", 0) / max(max_s, 1) * 100))) + 'px"></div><span class="trend-label">' + t.get("date", "")[-2:] + '</span></div>'
                    for t in trend[-14:]
                )
                sd = delta.get("score_delta") or 0
                arrow = "\u2191" if sd > 0 else "\u2193" if sd < 0 else "\u2192"
                color = "#16a34a" if sd >= 0 else "#dc2626"
                trend_css = '.trend-bar-col{display:flex;flex-direction:column;align-items:center;flex:1;min-width:20px}.trend-bar{width:100%;background:linear-gradient(180deg,#3b82f6,#60a5fa);border-radius:3px 3px 0 0;min-height:4px}.trend-val{font-size:10px;color:#64748b;margin-bottom:2px}.trend-label{font-size:9px;color:#94a3b8;margin-top:2px}'
                html = html.replace("</style>", trend_css + "</style>")
                trend_html = '<div class="section"><h2>\U0001f4c8 \u8bc4\u5206\u8d8b\u52bf</h2><p style="font-size:14px;margin-bottom:12px;color:#64748b">\u76f8\u6bd4\u4e0a\u5468\u671f\u5747\u5206 <span style="color:' + color + ';font-weight:700">' + arrow + " " + str(round(abs(sd), 1)) + '</span></p><div class="trend-chart" style="display:flex;align-items:flex-end;gap:6px;height:120px;padding:8px 0">' + bars + '</div></div>'
                idx = html.rfind('<div class="section">')
                if idx > 0:
                    html = html[:idx] + trend_html + html[idx:]
        finally:
            db.close()
        return html



    # ─── 周期性报告：聚合 + 通知（手动/定时/测试三处复用） ───────────────

    def build_periodic_report(
        self, db, schedule_id: int, period: str, config_id: int | None = None
    ) -> tuple:
        """聚合最近周期数据并落库 PeriodicReportTask。返回 (ptask, data)。"""
        days = {"daily": 1, "weekly": 7, "monthly": 30}.get(period, 1)
        now = datetime.now()
        date_start = now - timedelta(days=days)
        from app.services.periodic_aggregator import PeriodicAggregator
        from app.models.models import PeriodicReportTask
        agg = PeriodicAggregator(db, schedule_id, date_start, now)
        data = agg.aggregate()
        prev = PeriodicAggregator(db, schedule_id, date_start - timedelta(days=days), date_start).aggregate()
        delta = agg.calc_delta(prev)
        ptask = PeriodicReportTask(
            config_id=config_id,
            period_type=period,
            date_start=date_start,
            date_end=now,
            avg_score=data["avg_score"],
            total_tasks=data["total_tasks"],
            total_hosts=data["total_hosts"],
            total_issues=data["total_issues"],
            recovered_count=data["recovered_count"],
            prev_avg_score=prev.get("avg_score"),
            score_delta=delta.get("score_delta"),
            summary_json={"current": data, "previous": prev, "delta": delta},
        )
        db.add(ptask)
        db.commit()
        return ptask, data

    async def notify_periodic_report(self, db, schedule_job, ptask, data: dict) -> None:
        """依据 schedule_job.notify_method（逗号分隔多渠道）推送周期报告。"""
        method = (getattr(schedule_job, "notify_method", "") or "").strip()
        target = (getattr(schedule_job, "notify_target", "") or "").strip()
        if not method:
            return
        channels = [m.strip() for m in method.split(",") if m.strip()]
        period = getattr(schedule_job, "report_period", None) or ptask.period_type
        period_label = {"daily": "日报", "weekly": "周报", "monthly": "月报"}.get(period, period)
        name = getattr(schedule_job, "name", "")
        title = f"[{period_label}] {name}"
        summary = (
            f"巡检计划「{name}」{period_label}已生成。\n"
            f"均分: {data.get('avg_score')}\n"
            f"主机: {data.get('total_hosts')}台\n"
            f"问题: {data.get('total_issues')}个\n"
            f"时间: {datetime.now().strftime('%m-%d %H:%M')}"
        )
        for ch in channels:
            try:
                if ch == "email":
                    if not target:
                        logger.warning("邮件通知缺少收件人，跳过: %s", name)
                        continue
                    await self._send_report_email(db, target, title, ptask, period)
                elif ch == "wechat":
                    from app.services.notify_service import NotifyService
                    await NotifyService().send_wechat(title, summary)
                elif ch == "dingtalk":
                    from app.services.notify_service import NotifyService
                    await NotifyService().send_dingtalk(title, summary)
                else:
                    logger.warning("未知通知渠道，跳过: %s", ch)
            except Exception as e:
                logger.error("周期报告通知渠道 %s 发送异常: %s", ch, e)

    async def _send_report_email(self, db, to_addr: str, title: str, ptask, period: str) -> None:
        """发送周期性报告邮件（HTML；weasyprint 可用时附 PDF）。"""
        from app.models.models import SystemSetting
        stg = {s.key: s.value for s in db.query(SystemSetting).filter(
            SystemSetting.key.in_(("smtp_host", "smtp_port", "smtp_from", "smtp_user", "smtp_password"))
        ).all()}
        smtp_host = stg.get("smtp_host", "")
        if not smtp_host or not to_addr:
            logger.warning("SMTP 未配置或收件人为空，跳过邮件")
            return
        import smtplib
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText
        from email.mime.application import MIMEApplication
        smtp_port = int(stg.get("smtp_port", "465") or "465")
        smtp_from = stg.get("smtp_from", "patrol@local")
        smtp_user = stg.get("smtp_user", "") or smtp_from
        smtp_pass = stg.get("smtp_password", "")
        html = self.generate_periodic_html(ptask, period)
        msg = MIMEMultipart()
        msg["Subject"] = title
        msg["From"] = smtp_from
        msg["To"] = to_addr
        msg.attach(MIMEText(html, "html", "utf-8"))
        try:
            from weasyprint import HTML as WHTML
            pdf = WHTML(string=html).write_pdf()
            a = MIMEApplication(pdf, _subtype="pdf")
            a.add_header("Content-Disposition", "attachment", filename=f"{period}_report.pdf")
            msg.attach(a)
        except Exception as e:
            logger.warning(f"PDF 生成失败，仅发送 HTML: {e}")
        try:
            if smtp_port == 465:
                server = smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=10)
            else:
                server = smtplib.SMTP(smtp_host, smtp_port, timeout=10)
                server.starttls()
            if smtp_pass:
                server.login(smtp_user, smtp_pass)
            server.sendmail(smtp_from, to_addr.split(","), msg.as_string())
            server.quit()
            logger.info(f"报告邮件已发送至: {to_addr}")
        except Exception as e:
            logger.warning(f"报告邮件发送失败: {e}")


report_service = ReportService()
