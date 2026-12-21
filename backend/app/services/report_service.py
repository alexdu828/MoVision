"""报告生成服务"""

import json
import logging
from html import escape
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

from dataclasses import dataclass

from app.models.models import InspectionTask, InspectionResult, Severity
from app.services.report_style import PERIOD_LABEL
from app.services.product_info import (
    PRODUCT_DESCRIPTION, get_product_name, get_product_version,
)


def _host_score_hex(score: float) -> str:
    from app.services.thresholds import score_thresholds
    ok, warn = score_thresholds()
    return "#24a148" if score >= ok else "#161616" if score >= warn else "#da1e28"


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

    def generate_html(self, task: InspectionTask, results: list[InspectionResult], zabbix_alerts: list | None = None, duration_results: list | None = None, period: str | None = None, system_title: str | None = None) -> str:
        """生成 HTML 巡检报告（含矩阵总览、TOP排名、告警列表、AI分析）"""
        # 与站内/综合报告一致的语义色（文本级取深一档保证白底可读）
        sev_color = {"healthy": "#525252", "warning": "#161616", "error": "#da1e28", "critical": "#da1e28", "unknown": "#8d8d8d"}
        sev_label = {"healthy": "健康", "warning": "告警", "error": "错误", "critical": "严重", "unknown": "未知"}
        sev_icon = {"healthy": "●", "warning": "▲", "error": "■", "critical": "■", "unknown": "○"}

        period_tag = PERIOD_LABEL.get(period or "", "")
        # 清理 template_name 中的周期前缀（如 "📊 日报 -- xxx" → "xxx"）
        task_name = task.template_name or "巡检报告"
        for _pl in PERIOD_LABEL.values():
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

        # 容量风险预警（磁盘/内存耗尽倒计时，数据来自 inspector 落库的 detail.capacity_forecast）
        # 网页版须用页面自身 .section 外壳（h2 + 36px 内边距，与其余段对齐）；
        # capacity_table 为纯内容——邮件 <tr>/<td> 外壳混入 div 页面会被丢弃、整段左移
        from app.services.capacity_forecast import forecast_from_results
        from app.services import report_style as _rst
        _capacity_content = _rst.capacity_table(forecast_from_results(results))
        capacity_html = ""
        if _capacity_content:
            capacity_html = (
                '<div class="section">\n'
                '    <h2>容量风险预警</h2>\n'
                f'    {_capacity_content}\n'
                '</div>'
            )


        # 设备评分
        host_scores: dict[str, float] = {}
        for hname, hres in host_map.items():
            sv = {"healthy": 100, "warning": 60, "error": 30, "critical": 0, "unknown": 50}
            scores = [sv.get(r.severity, 50) for r in hres]
            host_scores[hname] = round(sum(scores) / len(scores), 1) if scores else 0

        # ─── HTML 构建 ──────────────────────────────────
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
                    sev_clr = sev_color.get(r.severity, "#161616")
                    label = f'<span class="inst-tag">{escape(inst)}</span> ' if inst else ""
                    unit_html = f'<span class="val-unit">{escape(unit)}</span>' if unit else ""
                    cells += f'<td class="{td_cls} matrix-val">{label}<span class="val-num" style="color:{sev_clr}">{escape(val)}</span>{unit_html}</td>'
                else:
                    # 多实例：inline 列表（实例名 + 值 + 单位），按实例名排序
                    inst_results.sort(key=lambda x: x[0])
                    parts = []
                    for inst, r in inst_results:
                        sev_clr = sev_color.get(r.severity, "#161616")
                        name = f'<span class="mii-name">{escape(inst)}</span>' if inst else ""
                        val_text = r.current_value
                        unit = (r.unit or "").strip()
                        unit_html = f'<span class="mii-unit">{escape(unit)}</span>' if unit else ""
                        parts.append(f'<span class="mii">{name}<span class="mii-val" style="color:{sev_clr}">{escape(val_text)}</span>{unit_html}</span>')
                    cells += f'<td class="{td_cls} multi-cell">{"  ".join(parts)}</td>'

            matrix_rows += f"""<tr>
                <td class="sticky-col col-host" style="text-align:left"><span class="matrix-host">{escape(hname)}</span></td>
                <td class="sticky-col col-score" style="text-align:center"><span class="matrix-score" style="color:{_host_score_hex(host_scores.get(hname,0))}">{int(host_scores.get(hname,0))}</span></td>
                {cells}
            </tr>"""

        # 表头：按模板顺序显示指标显示名
        header_l2 = ""
        for _grp, _gcls, _tdc, ctype, base, cnames in col_iter_order:
            # 优先模板显示名 > 标准指标缩略名 > base 本身
            display = col_display.get(base, CTYPE_SHORT.get(ctype) or base.strip())
            header_l2 += f'<th class="col-header">{escape(display)}</th>'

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
                rank_cls = "rank" + (f" top{idx}" if idx <= 3 else "")
                c = sev_color.get(sev, "#525252")
                bar_pct = min(raw_val / mx * 100, 100) if mx > 0 else 0
                if is_pct_group:
                    if raw_val < 60:
                        bar_clr = "#24a148"      # 低使用率=正常
                    elif raw_val < 85:
                        bar_clr = "#f1c21b"      # 中=告警（色块指示器可用 Yellow）
                    else:
                        bar_clr = "#da1e28"      # 高=严重
                else:
                    bar_clr = "#0f62fe"          # 非百分比指标用品牌蓝
                # 实例标签缩略
                label = cn.split(" · ", 1)[1] if " · " in cn else ""
                rows += f"""<tr>
                    <td class="{rank_cls}">#{idx}</td>
                    <td class="top-host">{escape(hn)}<span class="top-inst">{escape(label)}</span></td>
                    <td class="top-bar-cell">
                        <span class="top-bar-val" style="color:{c}">{escape(cv)}<span class="top-raw"> {escape(unit)}</span></span>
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

        # ---- 巡检发现 (按 check_name 聚合；未解决优先分组，运维行动导向) ----
        if alert_entries:
            patrol_groups: dict[str, dict] = defaultdict(lambda: {
                "hosts": set(), "severities": set(), "result_ids": set(),
                "unresolved_hosts": set(), "max_duration": 0.0,
            })
            for e in alert_entries:
                g = patrol_groups[e.check_name]
                g["hosts"].add(e.host_name)
                g["severities"].add(e.severity)
                if e.result_id:
                    g["result_ids"].add(e.result_id)
                if not e.is_resolved:
                    g["unresolved_hosts"].add(e.host_name)
                    g["max_duration"] = max(g["max_duration"], e.duration_hours or 0)

            # 计算每组的最严重级别
            for _name, g in patrol_groups.items():
                worst = "warning"
                for s in g["severities"]:
                    if sev_rank.get(s, 99) < sev_rank.get(worst, 99):
                        worst = s
                g["worst_sev"] = worst

            # 未解决组优先（行动导向），组内按严重级→持续时长降序
            sorted_groups = sorted(
                patrol_groups.items(),
                key=lambda x: (0 if x[1]["unresolved_hosts"] else 1,
                               sev_rank.get(x[1]["worst_sev"], 99),
                               -x[1]["max_duration"], x[0]))

            rows = ""
            for check_name, g in sorted_groups:
                worst_sev = g["worst_sev"]
                # 影响主机：未解决主机排前并标注，已解决主机淡化
                unres = sorted(g["unresolved_hosts"])
                res_only = sorted(g["hosts"] - g["unresolved_hosts"])
                parts = [escape(h) for h in unres[:5]]
                if len(unres) > 5:
                    parts.append(f"…等{len(unres)}台")
                host_str = ", ".join(parts)
                if res_only:
                    tail = ", ".join(escape(h) for h in res_only[:2])
                    more = f" 等{len(res_only)}台" if len(res_only) > 2 else ""
                    host_str += f' <span class="resolved-hosts">（已恢复：{tail}{more}）</span>'
                sev_badge_name = sev_label.get(worst_sev, worst_sev)
                if g["unresolved_hosts"]:
                    status = f'<span class="status-unresolved">未解决 {len(g["unresolved_hosts"])}台</span>'
                    dur = f'{g["max_duration"]}h' if g["max_duration"] else "—"
                else:
                    status = '<span class="status-resolved">已恢复</span>'
                    dur = "—"
                rows += (
                    f'<tr>'
                    f'<td data-label="检查项">{escape(check_name)}</td>'
                    f'<td data-label="级别"><span class="sev-badge sev-{worst_sev}">{sev_badge_name}</span></td>'
                    f'<td data-label="影响主机">{host_str}</td>'
                    f'<td data-label="状态">{status}</td>'
                    f'<td data-label="持续">{dur}</td>'
                    f'</tr>'
                )

            n_unresolved = sum(1 for g in patrol_groups.values() if g["unresolved_hosts"])
            # 注：容器 Python 3.11 的 f-string 表达式部分不允许反斜杠（3.12 才放开），
            # 含引号的 span 先拼好再插值
            unresolved_note = (
                f'，<span class="status-unresolved">{n_unresolved} 类未解决</span>'
                if n_unresolved else "，全部已恢复"
            )
            alert_html = (
                f'<h3 class="sub-title">巡检发现 ({len(alert_entries)}条 → {len(patrol_groups)}类{unresolved_note})</h3>'
                f'<div class="alert-table-wrap"><table class="alert-table">'
                f'<thead><tr><th>检查项</th><th>级别</th><th>影响主机</th><th>状态</th><th>持续</th></tr></thead>'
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
                    f'<td data-label="告警名称">{escape(name)}</td>'
                    f'<td data-label="级别"><span class="sev-badge sev-{sev_cls}">{sev_name}</span></td>'
                    f'<td data-label="影响主机">{escape(host_str)}</td>'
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



        html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(task_name)} — 巡检报告</title>
<style>
/* ============================================================
   Zabbix 智能巡检 · 完整报告统一皮肤（IBM Carbon）
   页面 Gray 10 #f4f4f4 · 卡片白 · 品牌 Blue 60 #0f62fe · 语义色 ok/warn/danger
   标题 IBM Plex Sans · 数字 IBM Plex Mono · 直角无阴影、无渐变
   ============================================================ */

* {{ margin: 0; padding: 0; box-sizing: border-box; }}
:root {{
  --page: #f4f4f4; --card: #FFFFFF; --line: #e0e0e0; --line-soft: #e0e0e0;
  --text: #161616; --sub: #525252; --muted: #525252; --faint: #8d8d8d;
  --soft: #f4f4f4; --tag: #e0e0e0;
  --blue: #0f62fe; --blue-deep: #0043ce; --blue-soft: #edf5ff; --violet: #0043ce;
  --ok: #24a148; --ok-deep: #0e6027; --ok-soft: #defbe6;
  --warn: #f1c21b; --warn-deep: #161616; --warn-soft: #fdf6dd;
  --danger: #da1e28; --danger-deep: #da1e28; --danger-soft: #fff1f1;
  --crit-deep: #da1e28;
  --info: #0f62fe; --info-deep: #0f62fe;
}}
html {{ -webkit-text-size-adjust: 100%; }}
body {{
  font-family: 'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'Helvetica Neue', 'Segoe UI',
    'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', 'Noto Sans CJK SC', 'WenQuanYi Micro Hei', sans-serif;
  background: var(--page); color: var(--text); font-size: 13px; line-height: 1.6;
}}

.report-container {{
  max-width: 1180px; margin: 22px auto; background: var(--card);
  border-radius: 0; border: 1px solid var(--line);
  box-shadow: none;
  overflow: hidden; min-height: calc(100vh - 44px);
}}

/* ─── 品牌头 ─────────────────────────────────────────── */
.report-header {{
  background: #161616;
  color: #fff; padding: 26px 36px 22px;
}}
.header-top {{ display: flex; justify-content: space-between; align-items: center; gap: 16px; }}
.logo-area {{ display: flex; align-items: center; gap: 14px; min-width: 0; }}
.logo-icon {{
  font-size: 20px; font-weight: 600; width: 46px; height: 46px; flex: 0 0 46px;
  background: #0f62fe; color: #fff; display: flex; align-items: center; justify-content: center;
  border-radius: 0; box-shadow: none;
}}
.report-title {{ font-size: 21px; font-weight: 600; letter-spacing: 0.01em; line-height: 1.3; }}
.report-tag {{
  font-size: 10px; font-weight: 600; color: #0f62fe; background: #fff;
  padding: 2px 9px; border-radius: 0; margin-left: 10px; vertical-align: 3px;
}}
.report-subtitle {{ font-size: 12px; margin-top: 5px; color: rgba(255, 255, 255, 0.88); }}
.report-subtitle-label {{ opacity: 0.78; margin-right: 2px; }}
.score-highlight {{
  font-size: 22px; font-weight: 400; color: #fff; vertical-align: -2px;
  font-family: 'IBM Plex Mono', Menlo, Consolas, monospace;
}}
.header-actions {{ display: flex; gap: 10px; flex: 0 0 auto; }}
.export-btn {{
  background: rgba(255, 255, 255, 0.14); color: #fff; padding: 7px 18px;
  font-size: 11px; font-weight: 400; text-decoration: none;
  border: 1px solid rgba(255, 255, 255, 0.55); border-radius: 0;
  transition: background 0.15s, opacity 0.15s; cursor: pointer; letter-spacing: 0.04em;
}}
.export-btn:hover {{ background: rgba(255, 255, 255, 0.26); }}
.export-btn-pdf {{ background: #fff; color: #0f62fe; border-color: #fff; }}
.export-btn-pdf:hover {{ background: #edf5ff; }}

/* ─── Meta 信息条 ────────────────────────────────────── */
.info-bar {{
  display: flex; background: var(--soft);
  border-bottom: 1px solid var(--line-soft);
  padding: 0 36px;
}}
.info-item {{
  flex: 1; padding: 13px 16px 12px; text-align: left;
  border-right: 1px solid var(--line-soft);
}}
.info-item:last-child {{ border-right: none; }}
.info-item:first-child {{ padding-left: 0; }}
.info-label {{
  display: block; font-size: 11px; color: var(--muted);
  letter-spacing: 0.08em; font-weight: 600;
  margin-bottom: 2px;
}}
.info-value {{ font-size: 13px; font-weight: 600; color: var(--text); }}

/* ─── 摘要卡片 ───────────────────────────────────────── */
.summary-cards {{ display: flex; gap: 12px; padding: 24px 36px 4px; }}
.card {{
  flex: 1; min-width: 0; padding: 15px 14px 13px; text-align: left;
  background: var(--card); border: 1px solid var(--line);
  border-left: 4px solid var(--line); border-radius: 0;
  box-shadow: none;
}}
.card-num {{
  font-size: 26px; font-weight: 400; line-height: 1.15;
  font-family: 'IBM Plex Mono', Menlo, Consolas, monospace;
  font-variant-numeric: tabular-nums;
}}
.card-lbl {{ font-size: 12px; color: var(--muted); margin-top: 4px; font-weight: 400; }}
.card-total {{ border-left-color: var(--blue); }}
.card-total .card-num {{ color: var(--blue); }}
.card-healthy {{ border-left-color: var(--ok); }}
.card-healthy .card-num {{ color: var(--ok-deep); }}
.card-warning {{ border-left-color: var(--warn); }}
.card-warning .card-num {{ color: var(--warn-deep); }}
.card-error {{ border-left-color: var(--danger); }}
.card-error .card-num {{ color: var(--danger-deep); }}
.card-critical {{ border-left-color: var(--danger-deep); }}
.card-critical .card-num {{ color: var(--crit-deep); }}
.card-mttr {{ border-left-color: var(--info); }}
.card-mttr .card-num {{ color: var(--info-deep); font-size: 22px; }}

/* ─── 分节 ───────────────────────────────────────────── */
.section {{ padding: 22px 36px 28px; border-top: 1px solid var(--line-soft); }}
.section h2 {{
  font-size: 15px; font-weight: 600; color: var(--text);
  margin-bottom: 14px; display: flex; align-items: center; gap: 9px;
  letter-spacing: 0.01em;
}}
.section h2::before {{
  content: ""; width: 4px; height: 15px; border-radius: 0; flex: 0 0 4px;
  background: var(--blue);
}}
.sub-title {{
  font-size: 13px; font-weight: 600; color: var(--sub);
  margin: 6px 0 10px;
}}

/* ─── 指标矩阵 ───────────────────────────────────────── */
.matrix-top-layout {{ display: flex; gap: 20px; align-items: flex-start; }}
.matrix-panel {{ flex: 1 1 62%; min-width: 0; }}
.table-wrap {{
  overflow: auto; border: 1px solid var(--line); border-radius: 0;
  max-height: 68vh; background: var(--card);
}}
.rpt-table-wrap {{ overflow-x: auto; -webkit-overflow-scrolling: touch; max-width: 100%; }}
.matrix-table {{ width: 100%; border-collapse: separate; border-spacing: 0; font-size: 11.5px; }}
.matrix-table thead th {{
  background: var(--soft); padding: 9px 10px; text-align: center;
  color: var(--muted); font-size: 10px; font-weight: 600;
  white-space: nowrap; position: sticky; top: 0; z-index: 5;
  border-bottom: 1px solid var(--line); letter-spacing: 0.02em;
}}
.col-header {{ background: var(--soft) !important; font-weight: 600 !important; font-size: 10px !important; }}
.matrix-table td {{
  padding: 7px 9px; text-align: center;
  border-bottom: 1px solid var(--line-soft); font-size: 11.5px;
}}
.matrix-table tbody tr:last-child td {{ border-bottom: none; }}
.matrix-table tbody tr:hover td {{ background: #f4f4f4; }}
.matrix-table tbody tr:nth-child(even) td {{ background: transparent; }}
.matrix-table tbody tr:nth-child(even):hover td {{ background: #f4f4f4; }}

/* 冻结列 */
.sticky-col {{ position: sticky !important; z-index: 3 !important; background: var(--card) !important; }}
.sticky-col.col-host {{
  left: 0; min-width: 158px; max-width: 158px; text-align: left !important;
  border-right: 1px solid var(--line);
}}
.sticky-col.col-score {{
  left: 158px; min-width: 52px; max-width: 52px;
  border-right: 1px solid var(--line-soft);
}}
.matrix-table thead .sticky-col {{ z-index: 6 !important; }}
.matrix-table tbody tr:nth-child(even) .sticky-col {{ background: #FFFFFF !important; }}
.matrix-table tbody tr:hover .sticky-col {{ background: #f4f4f4 !important; }}

.matrix-host {{
  font-weight: 600; color: var(--text); font-size: 11.5px;
  display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  max-width: 140px;
}}
.matrix-score {{
  font-weight: 400; font-family: 'IBM Plex Mono', Menlo, Consolas, monospace;
  font-variant-numeric: tabular-nums;
}}
.value-na {{ color: #c6c6c6; }}

/* 值单元格 */
.matrix-val {{ font-weight: 600; font-size: 12px; white-space: nowrap; }}
.val-num {{
  font-weight: 400; font-family: 'IBM Plex Mono', Menlo, Consolas, monospace;
  font-size: 11px; font-variant-numeric: tabular-nums;
}}
.val-unit {{ font-size: 8px; color: var(--faint); font-weight: 400; margin-left: 1px; }}

/* 多实例单元格 */
.multi-cell {{ text-align: left; padding: 7px 9px; line-height: 1.9; font-size: 10.5px; }}
.mii {{ display: inline-block; margin: 0 10px 0 0; white-space: nowrap; }}
.mii-name {{ font-size: 9px; color: var(--faint); font-weight: 400; margin-right: 2px; }}
.mii-val {{ font-weight: 400; font-family: 'IBM Plex Mono', Menlo, Consolas, monospace; font-size: 10px; }}
.mii-unit {{ font-size: 8px; color: var(--faint); font-weight: 400; margin-left: 1px; }}
.inst-tag {{ font-size: 9px; color: var(--faint); font-weight: 400; margin-right: 2px; }}

/* ─── TOP 排名 ───────────────────────────────────────── */
.matrix-top-layout .top-panel {{
  flex: 0 0 300px; max-width: 320px;
  position: sticky; top: 14px;
  max-height: calc(100vh - 28px); overflow-y: auto;
}}
.panel-title {{ font-size: 13px; font-weight: 600; color: var(--text); margin-bottom: 12px; }}
.top-list {{ display: flex; flex-direction: column; gap: 10px; }}
.top10-card {{
  background: var(--card); border: 1px solid var(--line); border-radius: 0;
  padding: 12px 14px; box-shadow: none;
}}
.top10-title {{
  font-size: 11px; font-weight: 600; color: var(--text);
  margin-bottom: 8px; display: inline-flex; align-items: center; gap: 6px;
}}
.top10-title::before {{
  content: ""; width: 3px; height: 11px; border-radius: 0;
  background: var(--blue);
}}
.top10-table {{ width: 100%; border-collapse: collapse; font-size: 10.5px; }}
.top10-table th {{
  font-size: 9px; color: var(--faint); font-weight: 600;
  text-align: left; padding: 3px 4px; border-bottom: 1px solid var(--line-soft);
}}
.top10-table td {{ padding: 6px 4px; border-bottom: 1px solid var(--line-soft); vertical-align: middle; }}
.top10-table tbody tr:last-child td {{ border-bottom: none; }}
.top10-table .rank {{
  font-weight: 600; color: var(--faint); font-size: 11px; width: 26px;
  font-family: 'IBM Plex Mono', Menlo, Consolas, monospace;
}}
.top10-table .rank.top1 {{ color: var(--blue); }}
.top10-table .rank.top2 {{ color: var(--muted); }}
.top10-table .rank.top3 {{ color: var(--faint); }}
.top-host {{
  font-weight: 600; color: var(--text); font-size: 10.5px;
  max-width: 110px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}}
.top-inst {{ display: block; font-size: 8.5px; color: var(--faint); font-weight: 400; }}
.top-bar-cell {{ display: flex; flex-direction: column; align-items: flex-end; gap: 3px; }}
.top-bar-wrap {{ height: 5px; width: 100%; background: var(--tag); overflow: hidden; }}
.top-bar-fill {{ height: 100%; }}
.top-bar-val {{
  font-size: 10.5px; font-weight: 400; text-align: right; white-space: nowrap;
  font-family: 'IBM Plex Mono', Menlo, Consolas, monospace;
  font-variant-numeric: tabular-nums;
}}
.top-raw {{ color: var(--faint); font-weight: 400; font-size: 9px; margin-left: 3px; }}

/* ─── 宽矩阵模式（列多时 TOP 横排） ───────────────────── */
.matrix-wide-layout {{ display: block; }}
.matrix-wide-layout .matrix-panel {{ width: 100%; }}
.matrix-wide-layout .top-panel {{ width: 100%; max-width: 100%; position: static; max-height: none; overflow: visible; margin-top: 14px; }}
.matrix-wide-layout .top-list {{ flex-direction: row; flex-wrap: wrap; gap: 10px; }}
.matrix-wide-layout .top10-card {{ flex: 1 1 0; min-width: 180px; }}
.matrix-wide-layout .matrix-table {{ font-size: 10px; }}
.matrix-wide-layout .sticky-col.col-host {{ min-width: 130px; max-width: 130px; }}
.matrix-wide-layout .sticky-col.col-score {{ min-width: 46px; max-width: 46px; left: 130px !important; }}

/* ─── 告警区 ─────────────────────────────────────────── */
.alert-table-wrap {{ overflow-x: auto; border: 1px solid var(--line); border-radius: 0; }}
.alert-table {{ width: 100%; border-collapse: collapse; font-size: 11.5px; }}
.alert-table th {{
  background: var(--soft); padding: 9px 12px; text-align: left;
  color: var(--muted); font-size: 10px; font-weight: 600;
  border-bottom: 1px solid var(--line); white-space: nowrap;
}}
.alert-table td {{ padding: 8px 12px; border-bottom: 1px solid var(--line-soft); white-space: nowrap; }}
.alert-table tbody tr:last-child td {{ border-bottom: none; }}
.alert-table tbody tr:nth-child(even) td {{ background: transparent; }}
.alert-table tbody tr:hover td {{ background: #f4f4f4; }}
.sev-badge {{
  display: inline-block; padding: 2px 9px; border-radius: 0;
  font-size: 10px; font-weight: 600; white-space: nowrap;
}}
.sev-healthy {{ background: #defbe6; color: #0e6027; }}
.sev-warning {{ background: #fdf6dd; color: #161616; }}
.sev-error {{ background: #fff1f1; color: #da1e28; }}
.sev-critical {{ background: #fff1f1; color: #da1e28; }}
.sev-info {{ background: #edf5ff; color: #0f62fe; }}
.sev-unknown {{ background: #f4f4f4; color: #525252; }}
.status-resolved {{ color: var(--ok-deep); font-weight: 600; }}
.status-unresolved {{ color: var(--danger-deep); font-weight: 600; }}
.resolved-hosts {{ color: var(--muted); font-size: 10px; }}
.mono {{ font-family: 'IBM Plex Mono', Menlo, Consolas, monospace; }}

/* 空状态 */
.no-alert {{
  text-align: center; padding: 30px 20px; background: var(--soft);
  border: 1px solid var(--line); border-radius: 0;
  color: var(--faint); font-size: 12px;
}}
.no-alert-icon {{ font-size: 30px; margin-bottom: 6px; opacity: 0.7; }}

/* ─── 页脚 ───────────────────────────────────────────── */
.footer {{
  background: var(--soft); color: var(--muted); padding: 14px 36px;
  font-size: 11px; display: flex; justify-content: space-between; align-items: flex-start; gap: 12px;
  border-top: 1px solid var(--line-soft);
}}
.footer-main {{ display: flex; flex-direction: column; gap: 2px; min-width: 0; }}
.footer-brand {{ display: flex; align-items: center; gap: 8px; color: var(--text); font-weight: 600; }}
.footer-version {{ font-size: 10px; font-weight: 400; color: var(--muted); letter-spacing: 0.04em; }}
.footer-desc {{ font-size: 10px; line-height: 1.6; color: var(--muted); }}
.footer-time {{ flex-shrink: 0; white-space: nowrap; }}

/* ─── 打印 / PDF ─────────────────────────────────────── */
@media print {{
  body {{ background: #fff; font-size: 10px; -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
  .report-container {{ margin: 0; box-shadow: none; max-width: 100%; border-radius: 0; min-height: 0; }}
  .report-header {{ padding: 18px 26px 14px; -webkit-print-color-adjust: exact; }}
  .info-bar {{ padding: 0 26px; }}
  .summary-cards {{ padding: 18px 26px 2px; }}
  .card {{ padding: 10px 8px; }}
  .card-num {{ font-size: 20px; }}
  /* 长 section（矩阵/告警）允许跨页，仅标题与首行绑定；短 section 整体避免切断 */
  .section {{ padding: 14px 26px 18px; break-inside: auto; }}
  .section h2 {{ font-size: 12px; break-after: avoid-page; }}
  .matrix-top-layout {{ flex-direction: column; }}
  .top-panel {{ flex: 0 0 auto; max-width: 100%; position: static; max-height: none; }}
  .top-list {{ flex-direction: row; flex-wrap: wrap; gap: 8px; }}
  .top10-card {{ padding: 8px 10px; flex: 1 1 42%; min-width: 160px; }}
  .table-wrap {{ max-height: none; }}
  .matrix-table thead th, .alert-table th {{ position: static; }}
  /* 表头跨页重复（长矩阵/告警表分页后每页可读） */
  .matrix-table thead, .alert-table thead {{ display: table-header-group; }}
  .matrix-table tr, .alert-table tr {{ break-inside: avoid; }}
  .matrix-wide-layout .top-panel {{ display: none !important; }}
  .matrix-wide-layout .matrix-table {{ font-size: 8px !important; }}
  .matrix-wide-layout .matrix-table th, .matrix-wide-layout .matrix-table td {{ padding: 3px 5px !important; }}
  .matrix-wide-layout .sticky-col.col-host {{ min-width: 92px !important; max-width: 92px !important; }}
  .matrix-wide-layout .sticky-col.col-score {{ min-width: 34px !important; max-width: 34px !important; left: 92px !important; }}
  .matrix-wide-layout .matrix-host {{ font-size: 8px !important; max-width: 84px !important; }}
  .matrix-wide-layout .mii {{ display: block; margin: 1px 0; white-space: normal; }}
  .matrix-wide-layout .mii-name {{ font-size: 7px !important; }}
  .matrix-wide-layout .multi-cell {{ padding: 2px 4px !important; }}
  .matrix-wide-layout .matrix-table tr {{ break-inside: avoid; }}
  /* 告警状态/已恢复主机打印可读 */
  .status-unresolved {{ color: #da1e28 !important; font-weight: 600; }}
  .status-resolved {{ color: #0e6027 !important; font-weight: 600; }}
  .resolved-hosts {{ color: #8d8d8d !important; font-size: 9px; }}
}}
@page {{ size: A4 landscape; margin: 0.7cm 0.9cm; }}

/* ─── 移动端 ─────────────────────────────────────────── */
@media (max-width: 768px) {{
  .report-container {{ margin: 0; border-radius: 0; border: none; box-shadow: none; min-height: 100vh; }}
  body {{ font-size: 13px; }}
  .report-header {{ padding: 18px 20px 14px; }}
  .report-title {{ font-size: 16px; }}
  .logo-icon {{ width: 38px; height: 38px; flex-basis: 38px; font-size: 17px; }}
  .summary-cards {{ flex-wrap: wrap; padding: 18px 20px 0; }}
  .card {{ flex: 1 1 42%; }}
  .section {{ padding: 18px 20px 22px; }}
  .info-bar {{ flex-wrap: wrap; padding: 0 20px; }}
  .info-item {{ flex: 1 1 33%; padding: 10px 12px; }}
  .info-item:first-child {{ padding-left: 12px; }}
  .matrix-top-layout {{ flex-direction: column; align-items: stretch; }}
  .matrix-panel {{ flex: 0 0 auto; width: 100%; }}
  .matrix-top-layout .top-panel {{ flex: 0 0 auto; width: 100%; max-width: 100%; position: static; max-height: none; }}
  .top-list {{ flex-direction: row; flex-wrap: wrap; gap: 8px; }}
  .top10-card {{ flex: 1 1 45%; min-width: 150px; }}
  .sticky-col.col-host {{ min-width: 104px; max-width: 104px; }}
  .sticky-col.col-score {{ min-width: 42px; max-width: 42px; left: 104px; }}
  .matrix-wide-layout .sticky-col.col-host {{ min-width: 104px; max-width: 104px; }}
  .matrix-wide-layout .sticky-col.col-score {{ min-width: 42px; max-width: 42px; left: 104px !important; }}
  .matrix-host {{ font-size: 10px; max-width: 92px; }}
  .rpt-table-wrap table {{ min-width: 600px; }}
  .footer {{ padding: 12px 20px; flex-direction: column; gap: 4px; }}
  /* 告警表移动端转卡片 */
  .alert-table-wrap {{ border: none; border-radius: 0; }}
  .alert-table, .alert-table tbody, .alert-table tr, .alert-table td {{ display: block; width: 100%; }}
  .alert-table thead {{ display: none; }}
  .alert-table tr {{ margin-bottom: 10px; border: 1px solid var(--line); border-radius: 0; padding: 2px 12px; background: var(--card); }}
  .alert-table td {{ border: none; padding: 6px 0; display: flex; justify-content: space-between; align-items: center; white-space: normal; overflow-wrap: anywhere; }}
  .alert-table td::before {{ content: attr(data-label); font-weight: 600; color: var(--muted); margin-right: 12px; font-size: 10px; flex: 0 0 auto; }}
  .alert-table td.mono {{ font-size: 12px; }}
  .alert-table tbody tr:nth-child(even) td {{ background: transparent; }}
}}
@media (max-width: 560px) {{
  .info-item {{ flex: 1 1 50%; border-bottom: 1px solid var(--line-soft); }}
  .info-item:first-child {{ flex: 0 0 100%; border-right: none; }}
  .info-item:nth-child(odd) {{ border-right: none; }}
  .info-item:nth-last-child(-n+2) {{ border-bottom: none; }}
}}
@media (max-width: 520px) {{
  .matrix-top-layout .top10-card {{ flex: 1 1 100% !important; min-width: 0 !important; }}
}}
@media (min-width: 521px) and (max-width: 768px) {{
  .matrix-wide-layout .top10-card {{ min-width: 220px; }}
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
                    <div class="report-title">{escape(task_name)}{period_tag_html}</div>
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
        <h2>指标矩阵 <span style="font-size:12px;color:#525252;font-weight:400">&amp; TOP 排名</span></h2>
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
        <h2>异常告警 <span style="font-size:12px;color:#525252;font-weight:400">(巡检 {len(alert_entries)}条 | Zabbix {len(za)}条)</span></h2>
        {alert_html}
    </div>

    <!-- Capacity Forecast -->
    {capacity_html}


    <!-- Footer -->
    <div class="footer">
        <div class="footer-main">
            <div class="footer-brand">
                <span>{escape(system_title.strip() if system_title and system_title.strip() else get_product_name())}</span>
                <span class="footer-version mono">v{escape(get_product_version())}</span>
            </div>
            <div class="footer-desc">产品说明：{escape(PRODUCT_DESCRIPTION)}</div>
        </div>
        <span class="footer-time">{now_str}</span>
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

    def generate_json(self, task: InspectionTask, results: list[InspectionResult], zabbix_alerts: list | None = None) -> str:
        """生成 JSON 巡检报告（zabbix_alerts 与 HTML/PDF 报告同口径）"""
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
            "zabbix_alerts": [
                {
                    "source": a.get("source", "zabbix"),
                    "name": a.get("name", ""),
                    "severity": int(a.get("severity", 0) or 0),
                    "host_name": a.get("host_name", "—"),
                    "clock": a.get("clock", 0),
                    "acknowledged": bool(int(a.get("acknowledged", 0) or 0)),
                }
                for a in (zabbix_alerts or [])
            ],
            "devices": devices,
        }
        return json.dumps(data, ensure_ascii=False, indent=2, default=str)

report_service = ReportService()
