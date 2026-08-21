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

    def generate_html(self, task: InspectionTask, results: list[InspectionResult], zabbix_alerts: list | None = None, ai_html: str = "", duration_results: list | None = None, period: str | None = None) -> str:
        """生成 HTML 巡检报告（含矩阵总览、TOP排名、告警列表、AI分析）"""
        sev_color = {"healthy": "#1a1a1a", "warning": "#cc9900", "error": "#cc0000", "critical": "#000000", "unknown": "#999999"}
        sev_label = {"healthy": "健康", "warning": "告警", "error": "错误", "critical": "严重", "unknown": "未知"}
        sev_icon = {"healthy": "●", "warning": "▲", "error": "■", "critical": "■", "unknown": "○"}

        PERIOD_LABELS = {"daily": "日报", "weekly": "周报", "monthly": "月报"}
        period_tag = PERIOD_LABELS.get(period or "", "")
        # 清理 template_name 中的周期前缀（如 "📊 日报 -- xxx" → "xxx"）
        task_name = task.template_name or "巡检报告"
        for _pl in PERIOD_LABELS.values():
            if task_name.startswith(_pl + " -- "):
                task_name = task_name[len(_pl + " -- "):]
                break
            # also try with icon prefix
            if task_name.find(" " + _pl + " -- ") > -1:
                task_name = task_name.split(" " + _pl + " -- ", 1)[1]
                break
        overall_score = getattr(task, "overall_score", None)
        period_tag_html = f' <span class="report-tag">{period_tag}</span>' if period_tag else ""
        score_display = f"{int(overall_score)}" if overall_score is not None else "--"

        # ─── 数据整理 ───────────────────────────────────
        host_map: dict[str, list[InspectionResult]] = {}
        check_cols: dict[str, str] = {}  # check_name -> check_type
        for r in results:
            host_map.setdefault(r.host_name, []).append(r)
            check_cols[r.check_name] = r.check_type

        sorted_hosts = sorted(host_map.keys())
        from collections import OrderedDict

        def _base_name(name: str) -> str:
            """取 check_name 的 base 部分（多实例标签前的显示名）"""
            return (name.split(" · ", 1)[0] if " · " in name else name).strip()

        # ─── 模板指标顺序与显示名 ────────────────────
        # 列主键用模板显示名（check_name 的 base 部分），同一主键下多实例折叠为一列。
        # 这样即使多个指标共享同一个 check_type（如自定义监控项），也不会被错误合并。
        col_order: dict[str, int] = {}      # base_name -> 模板顺序
        col_display: dict[str, str] = {}    # base_name -> 模板显示名
        col_ctype: dict[str, str] = {}      # base_name -> check_type
        try:
            template = getattr(task, 'template', None)
            if template and template.checks:
                for idx, chk in enumerate(template.checks):
                    name = (chk.get("name") or "").strip()
                    ct = (chk.get("type") or "").strip()
                    if name and name not in col_order:
                        col_order[name] = idx
                        col_display[name] = name
                        col_ctype[name] = ct
        except Exception:
            pass

        # TYPE_LABELS 仅用于 td_cls 着色与 TOP / AI 标签
        TYPE_LABELS = {"cpu_usage": "CPU", "cpu_load": "CPU",
                       "memory_usage": "内存", "memory_available": "内存",
                       "disk_usage": "磁盘", "disk_io": "磁盘IO",
                       "network_in": "网络", "network_out": "网络"}
        CTYPE_SHORT = {"cpu_usage": "使用率", "cpu_load": "负载",
                       "memory_usage": "使用率", "memory_available": "可用率",
                       "disk_usage": "使用率", "disk_io": "IO",
                       "network_in": "入", "network_out": "出"}

        # 保留 TYPE_GROUPS（TOP 排名 / AI 分析仍按 check_name 聚合）
        TYPE_GROUPS: OrderedDict = OrderedDict()
        for cname in check_cols:
            ctype = check_cols[cname]
            group = TYPE_LABELS.get(ctype, "其他")
            TYPE_GROUPS.setdefault(group, []).append((cname, ctype))

        # ─── 矩阵列迭代序：按模板 checks 顺序（同 base_name 折叠多实例）───
        col_cnames: OrderedDict = OrderedDict()  # base_name -> [check_name_with_instance, ...]
        if col_order:
            for base in sorted(col_order.keys(), key=lambda x: col_order[x]):
                cn_set: OrderedDict = OrderedDict()
                for r in results:
                    if _base_name(r.check_name) == base and r.check_name not in cn_set:
                        cn_set[r.check_name] = None
                if cn_set:
                    col_cnames[base] = list(cn_set.keys())
        # 模板中未出现但 results 中有的 base_name 追加到末尾
        for cname in check_cols:
            base = _base_name(cname)
            if base not in col_cnames:
                cn_set2: OrderedDict = OrderedDict()
                for r in results:
                    if _base_name(r.check_name) == base and r.check_name not in cn_set2:
                        cn_set2[r.check_name] = None
                if cn_set2:
                    col_cnames[base] = list(cn_set2.keys())

        col_iter_order: list[tuple] = []  # [(group, group_cls, td_cls, ctype, base, cnames), ...]
        for base, cnames in col_cnames.items():
            ctype = col_ctype.get(base, check_cols.get(cnames[0], ""))
            group = TYPE_LABELS.get(ctype, "其他")
            group_cls = ("group-cpu" if group == "CPU" else "group-mem" if group == "内存"
                         else "group-disk" if group == "磁盘" else "group-diskio" if group == "磁盘IO"
                         else "group-net" if group == "网络" else "group-other")
            td_cls = ("td-cpu" if group == "CPU" else "td-mem" if group == "内存"
                      else "td-disk" if group == "磁盘" else "td-diskio" if group == "磁盘IO"
                      else "td-net" if group == "网络" else "td-other")
            col_iter_order.append((group, group_cls, td_cls, ctype, base, cnames))

        n_cols = len(col_iter_order)
        matrix_wide = n_cols > 5  # 列数 > 5 时矩阵独占整行，TOP 下方横排显示

        # col_max: max raw_value per column（用于 MiniBar 归一化）
        col_max: dict[str, float] = {}
        for _grp, _gcls, _tdc, _ctype, base, _cnames in col_iter_order:
            vals = [r.raw_value for hres in host_map.values() for r in hres
                    if _base_name(r.check_name) == base and r.raw_value is not None]
            if vals:
                col_max[base] = max(vals)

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

        # ─── 矩阵表（多实例折叠为单列，实例名 inline 显示） ───
        matrix_rows = ""
        for hname in sorted_hosts:
            hres = host_map[hname]

            vals = {r.check_name: r for r in hres}
            cells = ""
            for _grp, _gcls, td_cls, ctype, base, cnames in col_iter_order:
                # 收集该 host 在该列（base）下的所有实例结果
                inst_results = []
                for cname in cnames:
                    r = vals.get(cname)
                    if r and r.raw_value is not None:
                        inst = cname.split(" · ", 1)[1] if " · " in cname else ""
                        # 截断 ] 后重复的度量名（列头已有），缩短实例名以适配多列表格
                        bracket = inst.rfind("]")
                        if bracket > 0:
                            inst = inst[: bracket + 1]
                        inst_results.append((inst, r))

                if not inst_results:
                    cells += f'<td class="{td_cls} value-na">—</td>'
                elif len(inst_results) == 1:
                    # 单实例：纯数值（矩阵不用进度条，用颜色区分严重级）
                    inst, r = inst_results[0]
                    val = r.current_value
                    unit = (r.unit or "").strip()
                    sev_clr = sev_color.get(r.severity, "#333")
                    label = f'<span class="inst-tag">{inst}</span> ' if inst else ""
                    unit_html = f'<span class="val-unit">{escape(unit)}</span>' if unit else ""
                    cells += f'<td class="{td_cls} matrix-val">{label}<span class="val-num" style="color:{sev_clr}">{val}</span>{unit_html}</td>'
                else:
                    # 多实例：inline 列表（实例名 + 值 + 单位），按实例名排序
                    inst_results.sort(key=lambda x: x[0])
                    parts = []
                    for inst, r in inst_results:
                        sev_clr = sev_color.get(r.severity, "#333")
                        name = f'<span class="mii-name">{inst}</span>' if inst else ""
                        val_text = r.current_value
                        unit = (r.unit or "").strip()
                        unit_html = f'<span class="mii-unit">{escape(unit)}</span>' if unit else ""
                        parts.append(f'<span class="mii">{name}<span class="mii-val" style="color:{sev_clr}">{val_text}</span>{unit_html}</span>')
                    cells += f'<td class="{td_cls} multi-cell">{"  ".join(parts)}</td>'

            matrix_rows += f"""<tr>
                <td class="sticky-col col-host" style="text-align:left"><span class="matrix-host">{hname}</span></td>
                <td class="sticky-col col-score" style="text-align:center"><span class="matrix-score" style="color:{host_scores.get(hname,0)>=90 and "#000" or host_scores.get(hname,0)>=70 and "#cc9900" or "#cc0000"}">{int(host_scores.get(hname,0))}</span></td>
                {cells}
            </tr>"""

        # 表头：按模板顺序显示指标显示名
        header_l2 = ""
        for _grp, _gcls, _tdc, ctype, base, cnames in col_iter_order:
            # 优先模板显示名 > 标准指标缩略名 > base 本身
            display = col_display.get(base, CTYPE_SHORT.get(ctype) or base.strip())
            header_l2 += f'<th class="col-header">{display}</th>'

        # TOP 排名：按检查类型聚合（多实例合并到同一排行榜 + 水平进度条）
        top_sections = ""
        for group, cols in TYPE_GROUPS.items():
            # 收集该类型下所有列的指标
            all_items = []
            for cname, ctype in cols:
                for hname, hres in host_map.items():
                    for r in hres:
                        if r.check_name == cname and r.raw_value is not None:
                            all_items.append((r.raw_value, hname, r.check_name,
                                              r.current_value, r.unit, r.severity))
            if len(all_items) < 2:
                continue
            # 去重 (host, check_name) 保留首条
            seen = set()
            unique = []
            for item in all_items:
                key = (item[1], item[2])
                if key not in seen:
                    seen.add(key)
                    unique.append(item)
            unique.sort(key=lambda x: x[0], reverse=True)
            top_n = unique[:5]
            mx = max(item[0] for item in top_n) if top_n else 1
            # 判断是否为百分比类（阈值着色使用率逻辑）
            is_pct_group = any(
                r.unit and "%" in r.unit
                for _cname, _ctype in cols
                for hres in host_map.values()
                for r in hres if r.check_name == _cname
            )
            rows = ""
            for idx, (raw_val, hn, cn, cv, unit, sev) in enumerate(top_n, 1):
                c = sev_color.get(sev, "#333")
                bar_pct = min(raw_val / mx * 100, 100) if mx > 0 else 0
                if is_pct_group:
                    if raw_val < 60:
                        bar_clr = "#000"
                    elif raw_val < 85:
                        bar_clr = "#cc9900"
                    else:
                        bar_clr = "#cc0000"
                else:
                    bar_clr = "#000"
                # 实例标签缩略
                label = cn.split(" · ", 1)[1] if " · " in cn else ""
                rows += f"""<tr>
                    <td class="rank">#{idx}</td>
                    <td class="top-host">{hn}<span class="top-inst">{label}</span></td>
                    <td class="top-bar-cell">
                        <span class="top-bar-val" style="color:{c}">{cv}<span class="top-raw"> {unit}</span></span>
                        <div class="top-bar-wrap">
                            <div class="top-bar-fill" style="width:{bar_pct:.0f}%;background:{bar_clr}"></div>
                        </div>
                    </td>
                </tr>"""
            top_sections += f"""<div class="top10-card"><div class="top10-title">{group}</div>
                <table class="top10-table"><thead><tr><th style="width:30px">#</th><th>主机</th><th>值</th></tr></thead><tbody>{rows}</tbody></table></div>"""

        # 告警区块（巡检告警 + Zabbix 原生告警，分开展示，聚合同类型）
        alert_html = ""
        zsv = {"0": "info", "1": "info", "2": "warning", "3": "warning", "4": "critical", "5": "critical"}
        zsl = {"0": "未分类", "1": "信息", "2": "警告", "3": "一般", "4": "严重", "5": "灾难"}
        za = zabbix_alerts or []
        sev_rank = {"critical": 0, "error": 1, "warning": 2}

        # ---- 巡检发现 (按 check_name 聚合) ----
        if alert_entries:
            patrol_groups: dict[str, dict] = defaultdict(lambda: {
                "hosts": set(), "severities": set(), "result_ids": set()
            })
            for e in alert_entries:
                g = patrol_groups[e.check_name]
                g["hosts"].add(e.host_name)
                g["severities"].add(e.severity)
                if e.result_id:
                    g["result_ids"].add(e.result_id)

            # 计算每组的最严重级别
            for _name, g in patrol_groups.items():
                worst = "warning"
                for s in g["severities"]:
                    if sev_rank.get(s, 99) < sev_rank.get(worst, 99):
                        worst = s
                g["worst_sev"] = worst

            sorted_groups = sorted(patrol_groups.items(),
                                   key=lambda x: (sev_rank.get(x[1]["worst_sev"], 99), x[0]))

            rows = ""
            for check_name, g in sorted_groups:
                worst_sev = g["worst_sev"]
                host_list = sorted(g["hosts"])
                host_str = ", ".join(host_list[:5])
                if len(host_list) > 5:
                    host_str += f" …等{len(host_list)}台"
                sev_badge_name = sev_label.get(worst_sev, worst_sev)
                rows += (
                    f'<tr>'
                    f'<td data-label="检查项">{check_name}</td>'
                    f'<td data-label="级别"><span class="sev-badge sev-{worst_sev}">{sev_badge_name}</span></td>'
                    f'<td data-label="影响主机">{host_str}</td>'
                    f'<td data-label="数量">{len(host_list)}</td>'
                    f'</tr>'
                )
                # AI 建议聚合（取前 2 条有 structured JSON 的）
                ai_displayed = 0
                for rid in g["result_ids"]:
                    if ai_displayed >= 2:
                        break
                    ai = ai_suggestions.get(rid)
                    ai_disp = None
                    if ai and ai.get("detail"):
                        detail = ai["detail"]
                        summary = escape(str(detail.get("summary") or ""))
                        card = ['<span class="ai-badge">AI</span>']
                        card.append('<div class="ai-structured">')
                        card.append(
                            f'<div class="ai-summary-line"><span class="ai-summary-label">结论</span>{summary}</div>'
                        )
                        key_findings = detail.get("key_findings") or []
                        if key_findings:
                            lis = "".join(f"<li>{escape(str(k))}</li>" for k in key_findings)
                            card.append(
                                f'<div class="ai-sub"><span class="ai-sub-label">关键发现</span>'
                                f'<ul class="ai-sub-list">{lis}</ul></div>'
                            )
                        recs = detail.get("recommendations") or []
                        if recs:
                            lis = "".join(f"<li>{escape(str(r))}</li>" for r in recs)
                            card.append(
                                f'<div class="ai-sub"><span class="ai-sub-label">处置建议</span>'
                                f'<ul class="ai-sub-list">{lis}</ul></div>'
                            )
                        card.append("</div>")
                        gen_at = ai.get("generated_at")
                        if gen_at is not None:
                            if (report_gen_time - gen_at).total_seconds() <= FRESHNESS_THRESHOLD_MINUTES * 60:
                                fresh = f"Fresh · {gen_at.strftime('%H:%M')}"
                            else:
                                fresh = f"分析于 {gen_at.strftime('%H:%M')} 生成"
                            card.append(f'<span class="ai-freshness">{escape(fresh)}</span>')
                        ai_disp = "".join(card)
                    elif ai and ai.get("text"):
                        ai_disp = (
                            f'<span class="ai-badge">AI</span>'
                            f'<span class="ai-suggestion-text">{escape(ai["text"])}</span>'
                        )
                        gen_at = ai.get("generated_at")
                        if gen_at is not None:
                            if (report_gen_time - gen_at).total_seconds() <= FRESHNESS_THRESHOLD_MINUTES * 60:
                                fresh = f"Fresh · {gen_at.strftime('%H:%M')}"
                            else:
                                fresh = f"分析于 {gen_at.strftime('%H:%M')} 生成"
                            ai_disp += f'<span class="ai-freshness">{escape(fresh)}</span>'
                    if ai_disp:
                        rows += (
                            f'<tr class="ai-suggestion-row">'
                            f'<td colspan="4" class="ai-suggestion-cell">{ai_disp}</td>'
                            f'</tr>'
                        )
                        ai_displayed += 1

            alert_html = (
                f'<h3 class="sub-title">巡检发现 ({len(alert_entries)}条 → {len(patrol_groups)}类)</h3>'
                f'<div class="alert-table-wrap"><table class="alert-table">'
                f'<thead><tr><th>检查项</th><th>级别</th><th>影响主机</th><th>数量</th></tr></thead>'
                f'<tbody>{rows}</tbody></table></div>'
            )

        # ---- Zabbix 原生告警 (按名称+级别聚合，带时间/状态) ----
        za_html = ""
        if za:
            za_groups: dict[str, dict] = defaultdict(lambda: {
                "hosts": set(), "count": 0, "severity": 0
            })
            for a in za:
                name = a.get("name", "—")
                sev = int(a.get("severity", 0))
                za_host = a.get("host_name", "") or "—"
                if za_host != "—":
                    za_groups[name]["hosts"].add(za_host)
                za_groups[name]["count"] += 1
                za_groups[name]["severity"] = max(za_groups[name]["severity"], sev)
                # 保留第一条的 clock/ack 做展示参考
                if "sample_clock" not in za_groups[name]:
                    za_groups[name]["sample_clock"] = a.get("clock", "")
                    za_groups[name]["sample_ack"] = a.get("acknowledged", 0)

            sorted_za = sorted(za_groups.items(),
                               key=lambda x: (-x[1]["severity"], -x[1]["count"]))

            zrows = ""
            for name, g in sorted_za[:30]:
                sev_s = str(g["severity"])
                sev_name = zsl.get(sev_s, "?")
                sev_cls = zsv.get(sev_s, "warning")
                host_list = sorted(g["hosts"]) if g["hosts"] else ["—"]
                host_str = ", ".join(host_list[:4])
                if len(host_list) > 4:
                    host_str += f" …等{len(host_list)}台"

                trigger_str = "—"
                if g.get("sample_clock"):
                    try:
                        ts = int(float(g["sample_clock"]))
                        dt = datetime.fromtimestamp(ts)
                        trigger_str = dt.strftime("%m-%d %H:%M")
                    except (ValueError, OSError, TypeError):
                        pass

                ack = int(g.get("sample_ack", 0))
                status_str = "已确认" if ack else "未确认"
                status_cls = "resolved" if ack else "unresolved"

                zrows += (
                    f'<tr>'
                    f'<td data-label="告警名称">{name}</td>'
                    f'<td data-label="级别"><span class="sev-badge sev-{sev_cls}">{sev_name}</span></td>'
                    f'<td data-label="影响主机">{host_str}</td>'
                    f'<td data-label="触发时间" class="mono">{trigger_str}</td>'
                    f'<td data-label="状态"><span class="status-{status_cls}">{status_str}</span></td>'
                    f'<td data-label="条数">{g["count"]}</td>'
                    f'</tr>'
                )
            za_html = (
                f'<h3 class="sub-title">Zabbix 原生告警 ({len(za)}条 → {len(za_groups)}类)</h3>'
                f'<div class="alert-table-wrap"><table class="alert-table">'
                f'<thead><tr><th>告警名称</th><th>级别</th><th>影响主机</th><th>首次触发</th><th>状态</th><th>条数</th></tr></thead>'
                f'<tbody>{zrows}</tbody></table></div>'
            )

        if alert_html or za_html:
            alert_html = alert_html + za_html
        else:
            alert_html = '<div class="no-alert"><div class="no-alert-icon">\u2014</div><p>本次巡检未发现任何告警</p></div>'


        ai_items = []
        # ---- Zabbix 原生告警 ----
        if za:
            za_by_sev: dict = {}
            for a in za:
                sev_label_key = zsl.get(str(a.get("severity", "0")), "其他")
                za_by_sev[sev_label_key] = za_by_sev.get(sev_label_key, 0) + 1
            za_parts = [f"{s} {c}条" for s, c in sorted(za_by_sev.items())]
            ai_items.append(f"<li><strong>Zabbix 原生告警</strong>：{', '.join(za_parts) if za_parts else f'共{len(za)}条'}（详见告警表）</li>")
        # ---- 巡检发现 ----
        if n_critical or n_error or n_warning:
            # 按主机分组
            host_alerts: dict = defaultdict(list)
            for r in alerts:
                if r.severity in ("critical", "error", "warning"):
                    host_alerts[r.host_name].append(r)
            sev_order = {"critical": 0, "error": 1, "warning": 2}
            for host in host_alerts:
                host_alerts[host].sort(key=lambda r: sev_order.get(r.severity, 99))
            ai_items.append("<li><strong>巡检发现</strong>")
            for host in sorted(host_alerts):
                h_alerts = host_alerts[host]
                parts = []
                for r in h_alerts[:4]:
                    if r.severity in ("critical", "error"):
                        sev_tag = f"<span style=\"color:#cc0000;font-weight:700\">{sev_label[r.severity]}</span>"
                    else:
                        sev_tag = f"<span style=\"color:#cc9900\">{sev_label[r.severity]}</span>"
                    parts.append(f"{r.check_name}({sev_tag})")
                more = f" …等{len(h_alerts)}项" if len(h_alerts) > 4 else ""
                ai_items.append(f"<br>  — {host}：{', '.join(parts)}{more}")
            ai_items.append("</li>")
        if not ai_items:
            check_summary = f"共检查 {hosts_n} 台主机、{total} 项指标，全部正常"
            ai_items.append(f"<li>{check_summary}，系统运行状态良好。</li>")

        # TOP 趋势分析（取第一个有足够数据的分组）
        for group, cols in TYPE_GROUPS.items():
            items = []
            for cname, _ctype in cols:
                for hname, hres in host_map.items():
                    for r in hres:
                        if r.check_name == cname and r.raw_value is not None:
                            items.append((r.raw_value, hname))
            items.sort(key=lambda x: x[0], reverse=True)
            if len(items) >= 3:
                max_val, max_host = items[0][0], items[0][1]
                min_val, min_host = items[-1][0], items[-1][1]
                diff = float(max_val - min_val) if isinstance(max_val, (int, float)) and isinstance(min_val, (int, float)) else 0
                ai_items.append(f"<li><strong>{group} 分析</strong>：最高 {max_host}（{max_val}），最低 {min_host}（{min_val}），差异 {diff:.1f}。</li>")
                break  # 只分析第一个有排名的分组

        ai_analysis = f"""<div class="ai-content">
            <h3>OVERVIEW</h3>
            <p>本次巡检覆盖 <strong>{hosts_n}</strong> 台主机，<strong>{total}</strong> 项检查指标。
            健康 <strong>{healthy}</strong> 项、告警 <strong>{warning}</strong> 项、错误 <strong>{error}</strong> 项、严重 <strong>{critical}</strong> 项。
            综合健康度评分 <strong>{score}</strong> 分。</p>
            <h3>ANOMALIES</h3>
            <ul class="ai-list">{"".join(ai_items)}</ul>
            <h3>RECOMMENDATIONS</h3>
            <ul class="ai-list">
                <li><strong>告警处理</strong>：请优先处理严重和错误级别的告警项，在 Zabbix 中查看详情。</li>
                <li><strong>趋势关注</strong>：对启用趋势分析的指标，关注偏离基线的异常点。</li>
                <li><strong>阈值优化</strong>：如频繁误告警，可适当调整告警阈值。</li>
            </ul>
        </div>"""

        # AI 状态徽标：已生成(绿) / 生成中(琥珀)。单报告 AI 为后台异步，
        # 报告渲染时若 ai_html 尚未落库则显示「生成中」，刷新即可见「已生成」。
        if ai_html:
            ai_badge = ('<span style="font-size:10px;font-weight:700;color:#000;background:#fff;'
                        'border:2px solid #000;padding:2px 8px;vertical-align:middle;'
                        'margin-left:8px;text-transform:uppercase;letter-spacing:0.5px">AI Ready</span>')
            ai_section = f'<div class="section"><h2>AI 分析{ai_badge}</h2><div class="ai-content">{ai_html}</div></div>'
        else:
            ai_badge = ('<span style="font-size:10px;font-weight:700;color:#666;background:#fff;'
                        'border:2px solid #666;padding:2px 8px;vertical-align:middle;'
                        'margin-left:8px;text-transform:uppercase;letter-spacing:0.5px">Pending</span>')
            ai_section = f'<div class="section"><h2>AI 分析{ai_badge}</h2>{ai_analysis}</div>'

        html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{task_name} — 巡检报告</title>
<style>

* {{ margin:0; padding:0; box-sizing:border-box; }}
body {{
    font-family: -apple-system, 'Helvetica Neue', 'PingFang SC', sans-serif;
    background: #fff; color: #000; font-size: 13px; line-height: 1.5;
}}
.report-container {{ max-width: 1480px; margin: 0 auto; background: #fff; min-height: 100vh; }}

/* ---- Header ---- */
.report-header {{
    background: #000; color: #fff; padding: 24px 36px 20px;
    border-bottom: 4px solid #000;
}}
.header-top {{ display: flex; justify-content: space-between; align-items: center; }}
.logo-area {{ display: flex; align-items: center; gap: 16px; }}
.logo-icon {{
    font-size: 20px; font-weight: 900; width: 44px; height: 44px;
    background: #fff; color: #000; display: flex; align-items: center; justify-content: center;
}}
.report-title {{ font-size: 22px; font-weight: 900; letter-spacing: 2px; text-transform: uppercase; }}
.report-subtitle {{ font-size: 11px; margin-top: 4px; text-transform: uppercase; letter-spacing: 0.5px; }}
.report-subtitle-label {{ opacity: .6; }}
.report-tag {{
    font-size: 10px; font-weight: 700; color: #000; background: #fff;
    padding: 1px 8px; border-radius: 3px; margin-left: 10px;
    vertical-align: middle; letter-spacing: 0; text-transform: none;
}}
.score-highlight {{ font-size: 20px; font-weight: 900; color: #fff; }}
.header-actions {{ display: flex; gap: 12px; }}
.export-btn {{
    background: #fff; color: #000; padding: 6px 18px;
    font-size: 10px; font-weight: 700; text-decoration: none;
    border: 2px solid #fff; text-transform: uppercase; letter-spacing: 1px;
    transition: opacity 0.15s;
}}
.export-btn:hover {{ opacity: 0.7; }}
.export-btn-pdf {{ background: #000; color: #fff; border-color: #fff; }}

/* ---- Info Bar ---- */
.info-bar {{
    display: flex; background: #fff;
    border-bottom: 1px solid #ccc;
}}
.info-item {{
    flex: 1; padding: 14px 20px; border-right: 1px solid #e5e5e5;
    text-align: left;
}}
.info-item:last-child {{ border-right: none; }}
.info-label {{
    display: block; font-size: 8px; color: #999;
    text-transform: uppercase; letter-spacing: 1.5px; font-weight: 700;
    margin-bottom: 3px;
}}
.info-value {{ font-size: 12px; font-weight: 700; color: #000; }}

/* ---- Summary Cards ---- */
.summary-cards {{ display: flex; gap: 12px; padding: 32px 36px 20px; }}
.card {{
    flex: 1; min-width: 100px; padding: 16px 16px 14px;
    text-align: left; background: #fff;
    border: 1px solid #e5e5e5; border-left: 5px solid #ccc;
    font-weight: 500;
}}
.card-num {{ font-size: 32px; font-weight: 900; line-height: 1.1; font-family: 'JetBrains Mono', monospace; }}
.card-lbl {{ font-size: 11px; color: #666; margin-top: 5px; font-weight: 600; }}
.card-total {{ border-left-color: #6366f1; }}
.card-total .card-num {{ color: #6366f1; }}
.card-healthy {{ border-left-color: #16a34a; }}
.card-healthy .card-num {{ color: #16a34a; }}
.card-warning {{ border-left-color: #d97706; }}
.card-warning .card-num {{ color: #d97706; }}
.card-error {{ border-left-color: #dc2626; }}
.card-error .card-num {{ color: #dc2626; }}
.card-critical {{ border-left-color: #991b1b; }}
.card-critical .card-num {{ color: #991b1b; }}
.card-mttr {{ border-left-color: #2563eb; }}
.card-mttr .card-num {{ color: #2563eb; }}

/* ---- Sections ---- */
.section {{ padding: 28px 36px; border-top: 2px solid #000; }}
.section h2 {{
    font-size: 14px; font-weight: 900; color: #000;
    margin-bottom: 16px; text-transform: uppercase; letter-spacing: 1.5px;
    padding-bottom: 8px; border-bottom: 2px solid #000;
    display: flex; align-items: center; gap: 10px;
}}

/* ---- Matrix Table ---- */
.table-wrap {{
    overflow-x: auto; border: 2px solid #000; max-height: 70vh;
}}
.matrix-table {{ width: 100%; border-collapse: collapse; font-size: 11px; }}
.matrix-table thead th {{
    background: #000; padding: 8px; text-align: center;
    border-bottom: 2px solid #000; color: #fff; font-size: 9px;
    font-weight: 700; white-space: nowrap; position: sticky; top: 0; z-index: 5;
}}
.group-header {{ text-transform: uppercase; letter-spacing: 1.5px; font-size: 9px !important; }}
.group-cpu {{ background: #2563eb !important; color: #fff !important; }}
.group-mem {{ background: #16a34a !important; color: #fff !important; }}
.group-disk {{ background: #d97706 !important; color: #fff !important; }}
.group-diskio {{ background: #7c3aed !important; color: #fff !important; }}
.group-net {{ background: #0891b2 !important; color: #fff !important; }}
.group-other {{ background: #6b7280 !important; color: #fff !important; }}
.col-header {{
    background: #f5f5f5 !important; color: #000 !important;
    font-weight: 700 !important; font-size: 8px !important;
    text-transform: uppercase; letter-spacing: 0.5px;
}}
/* Frozen columns */
.sticky-col {{ position: sticky !important; z-index: 3 !important; background: #fff !important; }}
.sticky-col.col-host {{ left: 0; min-width: 160px; max-width: 160px; border-right: 2px solid #000; }}
.sticky-col.col-score {{ left: 160px; min-width: 50px; max-width: 50px; border-right: 1px solid #ccc; }}
.matrix-table thead .sticky-col {{ z-index: 6 !important; background: #000 !important; color: #fff !important; }}
.matrix-table tr:nth-child(even) .sticky-col {{ background: #fafafa !important; }}
.matrix-table tr:hover .sticky-col {{ background: #f0f0f0 !important; }}
.matrix-table td {{
    padding: 6px 8px; text-align: center; border-bottom: 1px solid #e5e5e5; font-size: 11px;
}}
.matrix-host {{
    font-weight: 700; color: #000; font-size: 11px;
    display: block; overflow: hidden; text-overflow: ellipsis; max-width: 140px;
}}
.matrix-score {{ font-weight: 900; font-family: 'JetBrains Mono', monospace; }}
.badge {{
    display: inline-block; padding: 2px 8px;
    font-size: 9px; font-weight: 700; color: #fff; margin-left: 6px;
    background: #000; text-transform: uppercase; letter-spacing: 0.5px;
}}
.value-na {{ color: #ccc; }}

/* ---- Multi-instance inline cells ---- */
.multi-cell {{ text-align: left; padding: 6px 8px; line-height: 1.8; font-size: 10px; vertical-align: middle; }}
.mii {{ display: inline-block; margin: 0 10px 0 0; white-space: nowrap; }}
.mii-name {{ font-size: 9px; color: #888; font-weight: 400; margin-right: 2px; }}
.mii-val {{ font-weight: 700; font-family: 'JetBrains Mono', monospace; font-size: 10px; }}
.mii-unit {{ font-size: 7px; color: #aaa; font-weight: 400; margin-left: 1px; }}
.inst-tag {{ font-size: 8px; color: #888; font-weight: 400; margin-right: 1px; }}

/* ---- Matrix plain value cells (no bar) ---- */
.matrix-val {{ font-weight: 600; font-size: 12px; white-space: nowrap; }}
.val-num {{ font-weight: 700; font-family: 'JetBrains Mono', monospace; font-size: 11px; }}
.val-unit {{ font-size: 8px; color: #888; font-weight: 400; margin-left: 1px; }}

/* ---- MiniBar ---- */
.minibar {{ display: flex; align-items: center; gap: 5px; }}
.minibar-track {{ flex: 1; height: 4px; background: #e5e5e5; overflow: hidden; }}
.minibar-fill {{ height: 100%; }}
.minibar-val {{ font-size: 10px; font-family: 'JetBrains Mono', monospace; width: 38px; text-align: right; color: #000; font-weight: 600; }}
.mb-g {{ background: #000; }}
.mb-a {{ background: #cc9900; }}
.mb-r {{ background: #cc0000; }}
.minibar-fill.mb-io {{ background: #000; }}

/* ---- Two-Column Layout ---- */
.matrix-top-layout {{ display: flex; gap: 24px; align-items: flex-start; }}
.matrix-panel {{ flex: 1 1 65%; min-width: 0; }}
.top-panel {{
    flex: 0 0 300px; max-width: 320px;
    position: sticky; top: 12px;
    max-height: calc(100vh - 24px); overflow-y: auto;
}}

/* ---- Wide-mode (n_cols > 5) ---- */
.matrix-wide-layout {{
    display: block;
}}
.matrix-wide-layout .matrix-panel {{
    width: 100%;
    min-width: 0;
}}
.matrix-wide-layout .top-panel {{
    width: 100%;
    max-width: 100%;
    position: static;
    max-height: none;
    overflow-y: visible;
}}
.matrix-wide-layout .top-list {{
    display: flex;
    flex-direction: row;
    flex-wrap: wrap;
    gap: 8px;
}}
.matrix-wide-layout .top10-card {{
    padding: 8px;
    flex: 1 1 0;
    min-width: 150px;
}}
.panel-title {{
    font-size: 11px; font-weight: 900; color: #000;
    text-transform: uppercase; letter-spacing: 1.5px;
    margin-bottom: 12px; padding-bottom: 8px;
    border-bottom: 2px solid #000;
}}

/* ---- TOP List ---- */
.top-list {{ display: flex; flex-direction: column; gap: 12px; }}
.top10-card {{
    background: #fff; border: 2px solid #000;
    padding: 12px; transition: opacity 0.15s;
}}
.top10-card:hover {{ opacity: 0.8; }}
.top10-title {{
    font-size: 10px; font-weight: 900;
    text-transform: uppercase; letter-spacing: 1.5px;
    margin-bottom: 8px; padding-bottom: 6px;
    border-bottom: 2px solid #000; color: #000;
    display: inline-block;
}}
.top10-table {{ width: 100%; border-collapse: collapse; font-size: 10px; }}
.top10-table th {{
    font-size: 8px; color: #999; font-weight: 700;
    text-transform: uppercase; letter-spacing: 1px;
    text-align: left; padding: 4px 4px;
    border-bottom: 1px solid #ccc;
}}
.top10-table td {{ padding: 4px 4px; border-bottom: 1px solid #e5e5e5; vertical-align: middle; }}
.top10-table .rank {{ font-weight: 900; color: #000; font-size: 11px; width: 24px; }}
.top10-table .top-host {{
    font-weight: 700; color: #000; font-size: 10px;
    max-width: 100px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; line-height: 1.4;
}}
.top-inst {{ display: block; font-size: 8px; color: #999; font-weight: 400; text-transform: uppercase; }}
.top-bar-cell {{ display: flex; flex-direction: column; align-items: flex-end; gap: 3px; padding-top: 2px; }}
.top-bar-wrap {{
    height: 5px; width: 100%; background: #e5e5e5; overflow: hidden;
}}
.top-bar-fill {{ height: 100%; transition: width 0.15s ease; }}
.top-bar-val {{
    font-size: 10px; font-weight: 700; text-align: right;
    white-space: nowrap;
}}
.top-metric {{ font-weight: 700; }}
.top-raw {{ color: #999; font-weight: 400; font-size: 9px; margin-left: 4px; }}

/* ---- Alerts ---- */
.alert-list {{ display: flex; flex-direction: column; gap: 8px; }}
.alert-item {{
    padding: 12px 16px; font-size: 12px; font-weight: 500;
    background: #fff; border: 2px solid #000;
}}
.alert-critical, .alert-error {{ border-left: 6px solid #cc0000; }}
.alert-warning {{ border-left: 6px solid #cc9900; }}
.dot-critical, .dot-error, .dot-warning {{
    display: inline-block; width: 8px; height: 8px; margin-right: 8px;
}}
.dot-critical {{ background: #000; }}
.dot-error {{ background: #cc0000; }}
.dot-warning {{ background: #cc9900; }}
.no-alert {{
    text-align: center; padding: 28px;
    background: #fafafa; border: 2px solid #000;
    color: #999; font-size: 11px; text-transform: uppercase; letter-spacing: 1.5px;
}}
.no-alert-icon {{ font-size: 32px; margin-bottom: 8px; }}

/* Alert Table */
.alert-table-wrap {{ overflow-x: auto; border: 2px solid #000; }}
.alert-table {{ width: 100%; border-collapse: collapse; font-size: 11px; }}
.alert-table th {{
    background: #000; padding: 8px 12px; text-align: left;
    border-bottom: 2px solid #000; color: #fff; font-size: 9px;
    font-weight: 700; text-transform: uppercase; letter-spacing: 1.5px; white-space: nowrap;
}}
.alert-table td {{ padding: 8px 12px; border-bottom: 1px solid #e5e5e5; white-space: nowrap; }}
.alert-table tr:nth-child(even) td {{ background: #fafafa; }}
.alert-table tr:hover td {{ background: #f0f0f0; }}
.sev-badge {{
    display: inline-block; padding: 2px 8px;
    font-size: 10px; font-weight: 700; color: #fff;
    letter-spacing: 0.5px;
}}
.sev-healthy {{ background: #16a34a; }}
.sev-warning {{ background: #d97706; }}
.sev-error {{ background: #dc2626; }}
.sev-critical {{ background: #991b1b; }}
.sev-unknown {{ background: #94a3b8; }}
.status-resolved {{ color: #000; font-weight: 700; }}
.status-unresolved {{ color: #cc0000; font-weight: 700; }}
.mono {{ font-family: 'JetBrains Mono', monospace; }}

/* ---- AI Suggestions ---- */
.ai-suggestion-row {{ background: #fafafa; }}
.ai-suggestion-row:hover td {{ background: #f0f0f0; }}
.ai-suggestion-cell {{ padding: 6px 10px !important; white-space: normal !important; }}
.ai-badge {{
    display: inline-block; margin-right: 6px; padding: 0 5px;
    font-size: 8px; font-weight: 700; background: #000; color: #fff;
    border: 1px solid #000; vertical-align: middle; text-transform: uppercase;
}}
.ai-suggestion-text {{ font-size: 11px; color: #333; }}
.ai-badge-muted {{ background: #ccc; color: #666; border-color: #ccc; }}
.ai-suggestion-muted {{ color: #999; }}

.ai-structured {{ display:inline-block; vertical-align:top; max-width:92%; }}
.ai-summary-label, .ai-sub-label {{
    font-weight:700; color:#000; margin-right:4px; text-transform:uppercase; font-size:10px;
}}
.risk-badge {{
    display:inline-block; padding:1px 8px; font-size:9px; font-weight:700; margin-left:6px;
    vertical-align:middle; border:1px solid #000; text-transform:uppercase;
}}
.risk-low {{ background:#fff; color:#000; }}
.risk-medium {{ background:#fff; color:#000; border-color:#cc9900; }}
.risk-high {{ background:#fff; color:#cc0000; border-color:#cc0000; }}
.risk-critical {{ background:#000; color:#fff; }}
.ai-sub {{ margin-top:2px; font-size:11px; color:#333; }}
.ai-sub-list {{ display:inline; margin:0; padding-left:14px; }}
.ai-sub-list li {{ margin:0; }}
.ai-freshness {{
    display:inline-block; margin-left:10px; font-size:9px; color:#999;
    vertical-align:bottom; text-transform:uppercase;
}}

/* ---- AI Analysis ---- */
.ai-analysis {{
    border: 2px solid #000; padding: 20px 24px; margin: 0;
}}
.ai-header {{ display: flex; align-items: center; gap: 12px; margin-bottom: 16px; }}
.ai-title {{
    font-size: 14px; font-weight: 900; text-transform: uppercase; letter-spacing: 2px;
}}
.ai-marker {{ flex: 1; height: 2px; background: #000; }}
.ai-content {{
    font-size: 12px; line-height: 1.7; color: #000;
}}
.ai-content h3 {{
    color: #000; font-size: 11px; font-weight: 900; text-transform: uppercase;
    letter-spacing: 1.5px; margin: 16px 0 8px; padding-bottom: 4px;
    border-bottom: 2px solid #000;
}}
.ai-content h3:first-child {{ margin-top: 0; }}
.ai-content p, .ai-content li {{ margin: 4px 0; }}
.ai-content strong {{ font-weight: 900; }}
.ai-content ul.ai-list {{ margin: 4px 0; padding-left: 0; list-style: none; }}
.ai-content ul.ai-list li {{ margin: 2px 0 2px 10px; padding-left: 12px; position: relative; }}
.ai-content ul.ai-list li::before {{ content: "\\2014"; position: absolute; left: 0; color: #000; }}

/* ---- Footer ---- */
.footer {{
    background: #000; color: #fff; padding: 20px 36px;
    font-size: 10px; text-transform: uppercase; letter-spacing: 1.5px;
    text-align: left; display: flex; justify-content: space-between;
}}
.footer strong {{ font-weight: 900; }}

/* ---- Print ---- */
@media print {{
    body {{ background: #fff; font-size: 10px; }}
    .report-container {{ max-width: 100%; }}
    .report-header {{ padding: 16px 24px !important; }}
    .section {{ padding: 14px 24px !important; break-inside: avoid; }}
    .section h2 {{ font-size: 12px !important; margin-bottom: 10px !important; }}
    .summary-cards {{ padding: 16px 24px !important; }}
    .card {{ padding: 12px 8px !important; }}
    .card-num {{ font-size: 22px !important; }}
    .card-lbl {{ font-size: 8px !important; }}
    .matrix-table {{ font-size: 9px !important; }}
    .matrix-table th, .matrix-table td {{ padding: 4px 6px !important; }}
    .info-bar {{ font-size: 9px; }}
    .info-item {{ padding: 8px 12px; }}
    .matrix-top-layout {{ flex-direction: column; }}
    .top-panel {{ flex: 0 0 auto; max-width: 100%; position: static; max-height: none; }}
    .top-list {{ flex-direction: row; flex-wrap: wrap; gap: 8px; }}
    .top10-card {{ padding: 8px; flex: 1 1 45%; min-width: 150px; }}
    /* Wide-mode PDF: hide TOP panel, shrink matrix to fit page width */
    .matrix-wide-layout .top-panel {{ display: none !important; }}
    .matrix-wide-layout .matrix-table {{
        font-size: 8px !important;
    }}
    .matrix-wide-layout .matrix-table th,
    .matrix-wide-layout .matrix-table td {{
        padding: 2px 4px !important;
    }}
    .matrix-wide-layout .matrix-table .col-header {{
        font-size: 6.5px !important;
    }}
    .matrix-wide-layout .matrix-host {{
        font-size: 8px !important;
        max-width: 100px !important;
    }}
    .matrix-wide-layout .sticky-col.col-host {{
        min-width: 100px !important;
        max-width: 100px !important;
    }}
    .matrix-wide-layout .sticky-col.col-score {{
        min-width: 36px !important;
        max-width: 36px !important;
        left: 100px !important;
    }}
    .matrix-wide-layout .matrix-score {{
        font-size: 9px !important;
    }}
    .matrix-wide-layout .multi-cell {{
        padding: 2px 4px !important;
        font-size: 7px !important;
    }}
    .matrix-wide-layout .mii {{
        display: block;
        margin: 1px 0;
        white-space: normal;
    }}
    .matrix-wide-layout .mii-name {{
        font-size: 6.5px !important;
    }}
    .matrix-wide-layout .mii-val {{
        font-size: 8px !important;
    }}
    .matrix-wide-layout .mii-val, .matrix-wide-layout .mii-unit {{ font-size: 7px !important; }}
    .matrix-wide-layout .matrix-val {{ font-size: 8px !important; }}
    .matrix-wide-layout .val-num {{ font-size: 8px !important; }}
    .matrix-wide-layout .badge {{ display: none; }}
    /* Prevent row break inside matrix rows */
    .matrix-wide-layout .matrix-table tr {{
        break-inside: avoid;
    }}
}}
@page {{ size: A4 landscape; margin: 0.6cm 0.8cm; }}

/* ---- Web Wide-Mode Font Scaling ---- */
.matrix-wide-layout .matrix-table {{ font-size: 10px; }}
.matrix-wide-layout .col-header {{ font-size: 7.5px !important; }}
.matrix-wide-layout .sticky-col.col-host {{ min-width: 120px; max-width: 120px; }}
.matrix-wide-layout .sticky-col.col-score {{ min-width: 44px; max-width: 44px; left: 120px !important; }}
.matrix-wide-layout .matrix-table .multi-cell {{ font-size: 9px; }}
.matrix-wide-layout .mii-name {{ font-size: 8px; }}
.matrix-wide-layout .mii-val {{ font-size: 9px; }}
.matrix-wide-layout .val-num {{ font-size: 10px; }}

/* ---- Mobile ---- */
@media (max-width: 768px) {{
    body {{ font-size: 14px; }}
    .summary-cards {{ flex-direction: column; }}
    .card {{ border-right: 2px solid #000; border-bottom: none; }}
    .card:last-child {{ border-bottom: 2px solid #000; }}
    .card-num {{ font-size: 24px; }}
    .info-value {{ font-size: 13px; }}
    .report-header {{ padding: 18px 20px 14px; }}
    .report-title {{ font-size: 17px; }}
    .section {{ padding: 20px; }}
    .info-bar {{ flex-wrap: wrap; }}
    .info-item {{ flex: 1 1 33%; }}
    .matrix-top-layout {{ flex-direction: column; }}
    .top-panel {{ flex: 0 0 auto; max-width: 100%; position: static; max-height: none; }}
    .top-list {{ flex-direction: row; flex-wrap: wrap; gap: 6px; }}
    .top10-card {{ padding: 8px; flex: 1 1 45%; min-width: 150px; }}
    .sticky-col.col-host {{ min-width: 100px; max-width: 100px; }}
    .sticky-col.col-score {{ min-width: 40px; max-width: 40px; left: 100px; }}
    .matrix-host {{ font-size: 10px; max-width: 90px; }}
    .alert-table-wrap {{ border: none; }}
    .alert-table thead {{ display: none; }}
    .alert-table, .alert-table tbody, .alert-table tr, .alert-table td {{ display: block; width: 100%; }}
    .alert-table tr {{ margin-bottom: 10px; border: 2px solid #000; padding: 2px 10px; }}
    .alert-table tr:hover td {{ background: transparent; }}
    .alert-table td {{ border: none; padding: 6px 0; display: flex; justify-content: space-between; align-items: center; white-space: normal; }}
    .alert-table td::before {{ content: attr(data-label); font-weight: 700; color: #000; margin-right: 12px; text-transform: uppercase; font-size: 10px; }}
    .alert-table td.mono {{ font-size: 13px; }}
}}

</style>
</head>
<body>
<div class="report-container">
    <!-- Header -->
    <div class="report-header">
        <div class="header-top">
            <div class="logo-area">
                <div class="logo-icon">巡</div>
                <div>
                    <div class="report-title">{task_name}{period_tag_html}</div>
                    <div class="report-subtitle"><span class="report-subtitle-label">系统健康评分</span> <span class="score-highlight">{score_display}</span> <span class="report-subtitle-label">/ 100</span></div>
                </div>
            </div>
            <div class="header-actions">
                <a class="export-btn export-btn-pdf" onclick="downloadReport('pdf')">PDF</a>
            </div>
        </div>
    </div>

    <!-- Info Bar -->
    <div class="info-bar">
        <div class="info-item"><span class="info-label">巡检时间</span><span class="info-value">{task.started_at.strftime("%Y-%m-%d %H:%M:%S") if task.started_at else '—'}</span></div>
        <div class="info-item"><span class="info-label">巡检方式</span><span class="info-value">{'定时任务' if (task.trigger_type or '').startswith('scheduled') else '手动执行'}</span></div>
        <div class="info-item"><span class="info-label">执行耗时</span><span class="info-value">{task.duration_seconds or 0:.1f}s</span></div>
        <div class="info-item"><span class="info-label">检查主机</span><span class="info-value">{hosts_n} 台</span></div>
        <div class="info-item"><span class="info-label">检查指标</span><span class="info-value">{total} 项</span></div>
    </div>

    <!-- Summary Cards -->
    <div class="summary-cards">
        <div class="card card-total"><div class="card-num">{total}</div><div class="card-lbl">检查指标</div></div>
        <div class="card card-healthy"><div class="card-num">{healthy}</div><div class="card-lbl">健康</div></div>
        <div class="card card-warning"><div class="card-num">{n_warning + sum(1 for a in (zabbix_alerts or []) if int(a.get("severity",0))==2)}</div><div class="card-lbl">告警</div></div>
        <div class="card card-error"><div class="card-num">{n_error + sum(1 for a in (zabbix_alerts or []) if int(a.get("severity",0))==3)}</div><div class="card-lbl">错误</div></div>
        <div class="card card-critical"><div class="card-num">{n_critical + sum(1 for a in (zabbix_alerts or []) if int(a.get("severity",0))>=4)}</div><div class="card-lbl">严重</div></div>
        <div class="card card-mttr" title="Mean Time To Resolution"><div class="card-num">{mttr_display}</div><div class="card-lbl">MTTR (h)</div></div>
    </div>

    <!-- Metric Matrix + TOP Rankings -->
    <div class="section">
        <h2>指标矩阵 <span style="font-size:11px;color:#999;font-weight:400;text-transform:none;letter-spacing:0">&amp; TOP 排名</span></h2>
        <div class="matrix-top-layout{' matrix-wide-layout' if matrix_wide else ''}">
            <div class="matrix-panel">
                <div class="table-wrap">
                    <table class="matrix-table">
                        <thead>
                            <tr>
                                <th class="sticky-col col-host" style="text-align:left">主机</th>
                                <th class="sticky-col col-score">评分</th>
                                {header_l2}
                            </tr>
                        </thead>
                        <tbody>{matrix_rows}</tbody>
                    </table>
                </div>
            </div>
            {f'''<div class="top-panel">
                <div class="panel-title">TOP 排名</div>
                <div class="top-list">{top_sections}</div>
            </div>''' if top_sections else ''}
        </div>
    </div>

    <!-- Alerts -->
    <div class="section">
        <h2>异常告警 <span style="font-size:11px;color:#999;font-weight:400;text-transform:none;letter-spacing:0">(巡检 {len(alert_entries)}条 | Zabbix {len(za)}条)</span></h2>
        {alert_html}
    </div>

    {ai_section}

    <!-- Footer -->
    <div class="footer">
        <span>Zabbix 智能巡检系统</span>
        <span>{now_str}</span>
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
                "instance": getattr(r, "instance", None),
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
            # 按 template_id 过滤，确保每个巡检计划的周期报告只包含该计划关联模板的巡检数据
            q = db.query(IT).filter(
                IT.status == "completed", IT.finished_at >= start, IT.finished_at <= end
            )
            if getattr(task, "template_id", None) is not None:
                q = q.filter(IT.template_id == task.template_id)
            elif getattr(task, "config_id", None) is not None:
                # 从周期报告配置中获取 plan_ids，按巡检计划过滤
                from app.models.models import PeriodicReport
                cfg = db.query(PeriodicReport).filter(PeriodicReport.id == task.config_id).first()
                if cfg and cfg.plan_ids:
                    pids = cfg.plan_ids if isinstance(cfg.plan_ids, list) else [cfg.plan_ids]
                    q = q.filter(IT.schedule_job_id.in_(pids))
            db_tasks = q.all()
            if not db_tasks:
                db_tasks = db.query(IT).filter(IT.status == "completed").order_by(IT.id.desc()).limit(1).all()
            if not db_tasks:
                return "<h2>\u6682\u65e0\u5de1\u68c0\u6570\u636e</h2>"

            all_results = []
            for dt in db_tasks:
                all_results.extend(db.query(IR).filter(IR.task_id == dt.id).all())

            groups = defaultdict(list)
            for r in all_results:
                # 按 check_name 分组（含实例标签），多实例扇出的分区/网卡各自聚合
                groups[(r.host_name, r.check_name)].append(r)

            synth_results = []
            for (hname, _cname), items in groups.items():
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
                    instance=getattr(base, "instance", None),
                    current_value=latest.current_value or base.current_value,
                    raw_value=avg_val, severity=base.severity,
                    warning_threshold=getattr(base, "warning_threshold", ""),
                    error_threshold=getattr(base, "error_threshold", ""),
                    has_anomaly=getattr(base, "has_anomaly", False),
                    anomaly_detail=getattr(base, "anomaly_detail", ""),
                ))

            synth = db_tasks[-1]
            synth.template_name = period_icon + period_label + " -- " + (synth.template_name or "\u5de1\u68c0\u62a5\u544a")
            html = self.generate_html(synth, synth_results, zabbix_alerts=None, ai_html=task.ai_overview or "", duration_results=all_results, period=period)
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
                color = "#000" if sd >= 0 else "#cc0000"
                trend_css = '.trend-bar-col{display:flex;flex-direction:column;align-items:center;flex:1;min-width:20px}.trend-bar{width:100%;background:#000;min-height:4px}.trend-val{font-size:10px;color:#000;margin-bottom:2px;font-weight:700}.trend-label{font-size:9px;color:#999;margin-top:2px}'
                html = html.replace("</style>", trend_css + "</style>")
                trend_html = '<div class="section"><h2>SCORE TREND</h2><p style="font-size:14px;margin-bottom:12px;color:#666">相比上周期均分 <span style="color:' + color + ';font-weight:900">' + arrow + " " + str(round(abs(sd), 1)) + '</span></p><div class="trend-chart" style="display:flex;align-items:flex-end;gap:6px;height:120px;padding:8px 0">' + bars + '</div></div>'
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
        from app.models.models import PeriodicReportTask, ScheduleJob
        # 查找调度任务关联的模板ID，用于按模板过滤巡检数据
        sj = db.query(ScheduleJob).filter(ScheduleJob.id == schedule_id).first()
        template_id = sj.template_id if sj else None
        agg = PeriodicAggregator(db, schedule_id, date_start, now, template_id=template_id)
        data = agg.aggregate()
        prev = PeriodicAggregator(db, schedule_id, date_start - timedelta(days=days), date_start,
                                 template_id=template_id).aggregate()
        delta = agg.calc_delta(prev)
        ptask = PeriodicReportTask(
            config_id=config_id,
            schedule_job_id=schedule_id,
            template_id=template_id,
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
        # premailer CSS 内联：兼容 163/Gmail 等 Webmail 删除 <style> 标签的问题
        try:
            import premailer
            import cssutils
            cssutils.log.setLevel(cssutils.log.CRITICAL)
            html = premailer.transform(html)
        except Exception as e:
            logger.debug("CSS 内联失败（降级发送原始 HTML）: %s", e)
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
