"""巡检报告统一视觉（邮件安全版）

三种报告（单次巡检记录 / 计划报告 / 全局综合报告）共用同一套品牌化、语义化样式。
设计对齐 Sentinel：蓝紫品牌 #4F6BED→#7C3AED，语义色 正常≥80/告警≥60/严重<60，
正常 #22D3A5 / 告警 #F59E0B / 严重 #F43F5E。

邮件客户端兼容约束（本模块只产出安全结构）：
  - 布局用 <table>，宽度固定 680px、容器内容用 %；禁用 flex/grid 依赖
  - 关键色直接内联（background/color/border），不使用 CSS 变量
  - 渐变仅作为增强（带纯色 bgcolor 兜底），Outlook/网易/QQ 降级为纯色
  - 圆角/内边距使用 border-radius + 内联 padding，坏渲染时退化为直角
  - 字体栈：Helvetica/Arial + 中文字体回退，数字/等宽用 monospace 栈
"""

from html import escape

# ─── 品牌与语义色（email 常量，勿用 CSS 变量） ───
BRAND = "#4F6BED"
BRAND_DEEP = "#3B57E0"
BRAND_VIOLET = "#7C3AED"
BRAND_SOFT = "#EEF0FD"
BRAND_BORDER = "#C7CFFA"

INK = "#0F172A"
TEXT = "#334155"
MUTED = "#64748B"
FAINT = "#94A3B8"
LINE = "#E2E8F0"
LINE_SOFT = "#F1F5F9"
BG_PAGE = "#F1F5FB"
SURFACE = "#FFFFFF"

OK = "#22D3A5"
WARN = "#F59E0B"
DANGER = "#F43F5E"
INFO = "#38BDF8"
HIGH = "#F97316"
MISSING = "#F43F5E"

FONT = ("-apple-system,'Helvetica Neue',Arial,'PingFang SC','Hiragino Sans GB',"
        "'Microsoft YaHei',sans-serif")
MONO = "'SFMono-Regular',Consolas,'Liberation Mono',Menlo,monospace"


# 周期文案（digest / plan / 单次报告共用单一真相源）
PERIOD_LABEL = {"daily": "日报", "weekly": "周报", "monthly": "月报"}


def score_color(v) -> str:
    """评分 → 语义色（正常≥80 / 告警 60-79 / 严重 <60）"""
    if v is None or v == "" or v == "-":
        return MUTED
    try:
        n = float(v)
    except (TypeError, ValueError):
        return MUTED
    return OK if n >= 80 else WARN if n >= 60 else DANGER


def delta_html(d) -> str:
    """环比差值 → 带符号内联 HTML（+n / -n）；None 渲染为 '-’。"""
    if d is None:
        return f'<span style="color:{MUTED}">-</span>'
    sign = "+" if d > 0 else ""
    return (f'<span style="color:{OK if d > 0 else DANGER if d < 0 else MUTED};font-weight:600">'
            f"{sign}{d}</span>")


SEV_COLOR = {
    "disaster": DANGER, "critical": DANGER, "error": DANGER, "high": HIGH,
    "warning": WARN, "info": INFO, "ok": OK,
}


def sev_color(sev: str) -> str:
    """告警级别 → 语义色；未知级别回落正文色。"""
    return SEV_COLOR.get((sev or "").lower(), TEXT)


# ─── 结构片断（全部 table 布局 + 内联样式） ───

def brand_bar(title: str, meta_lines: str) -> str:
    """顶部品牌条：纯色 bgcolor 兜底 + 渐变增强。"""
    t = escape(title)
    m = escape(meta_lines)
    return (
        '<tr>'
        '<td style="background-color:#4F6BED;background-image:linear-gradient(135deg,#4F6BED 0%,#7C3AED 100%);'
        'padding:22px 28px 18px;border-radius:14px 14px 0 0;">'
        '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
        '<tr>'
        '<td width="40" valign="top">'
        '<table cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
        '<tr><td align="center" width="36" height="36" style="background:#FFFFFF;border-radius:10px;font-family:'
        'Helvetica,Arial,sans-serif;font-size:17px;line-height:36px;height:36px;color:#4F6BED;font-weight:900;'
        'padding:0;">脉</td></tr>'
        '</table>'
        '</td>'
        '<td style="padding-left:14px">'
        f'<div style="font-size:17px;font-weight:800;color:#FFFFFF;line-height:1.35;">{t}</div>'
        f'<div style="font-size:12px;color:rgba(255,255,255,0.85);margin-top:4px;">{m}</div>'
        '</td>'
        '</tr>'
        '</table>'
        '</td>'
        '</tr>'
    )


def brand_header(title: str, meta_lines: str) -> str:
    """品牌头外壳，返回可直接放入 <table> 的行内容。"""
    return brand_bar(title, meta_lines)


def body_open(width: int = 680) -> str:
    """邮件正文外壳开头（页面底色 + 居中白色卡片容器，宽度可调默认 680）。"""
    return (
        '<body style="margin:0;padding:0;background:#F1F5FB;">'
        f'<table width="100%" cellpadding="0" cellspacing="0" border="0" '
        'style="background:#F1F5FB;padding:16px 8px;">'
        '<tr><td align="center">'
        '<table width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="border-collapse:collapse;max-width:{width}px;width:100%;background:#FFFFFF;'
        'border-radius:14px;border:1px solid #E2E8F0;">'
    )


def body_close(footer_note: str = "") -> str:
    """白色主体结束 + 页脚。"""
    f = (
        '<tr><td style="padding:16px 28px;border-top:1px solid #E2E8F0;">'
        '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
        '<tr>'
        '<td style="font-size:11px;color:#94A3B8;line-height:1.7;">'
        f'{footer_note or "本报告由 Zabbix 智能巡检平台（Sentinel）自动生成。"}'
        '</td>'
        '</tr>'
        '</table>'
        '</td></tr>'
        '</table>'
        '</td></tr>'
        '</table>'
        '</body>'
    )
    return f


def section(title: str, body_html: str, top: int = 6) -> str:
    """分区标题 + 内容，统一左侧品牌竖条。"""
    return (
        '<tr><td style="padding:0 28px;">'
        '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
        '<tr>'
        f'<td width="3" bgcolor="#4F6BED" style="background:#4F6BED;border-radius:2px;">&nbsp;</td>'
        f'<td style="padding-left:10px;font-size:14px;font-weight:700;color:#0F172A;'
        f'line-height:1.4;padding-top:{top}px;">{title}</td>'
        '</tr>'
        '</table>'
        '<div style="margin-top:10px;font-size:13px;color:#334155;line-height:1.75;">'
        f'{body_html}</div>'
        '</td></tr>'
    )


def kpi_row(items) -> str:
    """KPI 行：items=[(name, value_html, color)]，自动按数量均分列宽。"""
    cells = ""
    unit = 100 // max(1, len(items))
    for name, value, color in items:
        cells += (
            f'<td width="{unit}%" style="padding:5px;">'
            '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
            '<tr><td align="center" style="border:1px solid #E2E8F0;border-radius:10px;'
            'background:#FFFFFF;padding:12px 6px;">'
            f'<div style="font-size:11px;color:#64748B;white-space:nowrap;">{escape(str(name))}</div>'
            f'<div style="font-size:22px;font-weight:800;color:{color};margin-top:3px;'
            f'line-height:1.2;">{value}</div>'
            '</td></tr>'
            '</table>'
            '</td>'
        )
    return (
        '<tr><td style="padding:14px 24px 0;">'
        '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
        f'<tr>{cells}</tr></table></td></tr>'
    )


def data_table(headers, rows_html: str, align_last_left: bool = False) -> str:
    """数据表骨架：表头行 + 预渲染好的行 HTML。"""
    head_cells = ""
    for i, h in enumerate(headers):
        head_cells += (
            '<td style="padding:7px 10px;font-size:11px;font-weight:700;color:#64748B;'
            f'background-color:#EEF0FD;letter-spacing:0.03em;">{escape(str(h))}</td>'
        )
    return (
        '<table width="100%" cellpadding="0" cellspacing="0" border="0" '
        'style="border-collapse:collapse;margin-top:6px;font-size:12px;color:#334155;">'
        f'<tr>{head_cells}</tr>{rows_html}'
        '</table>'
    )


def cell(text_html: str, width: str = "", bold: bool = False, align: str = "left",
         bottom: bool = True, color: str = "", mono: bool = False, colspan: int = 0) -> str:
    """单元格 HTML（宽/加粗/对齐/下边框/颜色/等宽/colspan 可选；加粗统一 700）。"""
    w = f'width:{width};' if width else ""
    b = 'font-weight:700;' if bold else ""
    c = f'color:{color};' if color else ""
    m = f'font-family:{MONO};font-size:11px;' if mono else ""
    bb = f"border-bottom:1px solid {LINE_SOFT};" if bottom else ""
    cs = f' colspan="{colspan}"' if colspan else ""
    return (f'<td{cs} style="{bb}{w}{c}{b}{m}text-align:{align};padding:7px 10px;">'
            f"{text_html}</td>")



def verdict_banner(score, issues: int = 0, missing: int = 0) -> str:
    """红黄绿总体判定条（结论先行，置于 KPI 之前）。

    判定口径与全站 80/60 一致：≥80 正常 / 60-79 告警 / <60 严重；
    缺失模板或严重问题存在时降级提示。score 为 None（无数据）灰色。
    """
    if score is None or score == "" or score == "-":
        color, bg, label, note = MUTED, "#F1F5F9", "暂无数据", "本周期无可用巡检评分"
    else:
        try:
            n = float(score)
        except (TypeError, ValueError):
            n = 0
        if n >= 80:
            color, bg, label = OK, "#ECFDF5", "正常"
        elif n >= 60:
            color, bg, label = WARN, "#FFFBEB", "告警"
        else:
            color, bg, label = DANGER, "#FEF2F2", "严重"
        note = f"综合均分 {score}"
    extras = []
    if missing:
        extras.append(f"{missing} 个模板缺失")
    if issues:
        extras.append(f"{issues} 个问题待关注")
    extra_txt = (" · " + "，".join(extras)) if extras else ""
    return (
        '<tr><td style="padding:14px 24px 0;">'
        f'<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
        f'<tr><td style="background:{bg};border:1px solid {color}33;border-radius:10px;padding:10px 14px;">'
        f'<span style="display:inline-block;width:10px;height:10px;border-radius:50%;background:{color};'
        f'margin-right:8px;vertical-align:middle;"></span>'
        f'<span style="font-size:14px;font-weight:800;color:{color};vertical-align:middle;">总体判定：{label}</span>'
        f'<span style="font-size:12px;color:{TEXT};margin-left:10px;vertical-align:middle;">{escape(note)}{escape(extra_txt)}</span>'
        '</td></tr></table></td></tr>'
    )


def category_section(categories: dict) -> str:
    """分类分析段：三维度得分卡 + 各维度问题主机/Top 异常（邮件安全 table 布局）。

    categories 为 category_aggregator 输出（infra/service/capacity）；
    空 dict / 全零检查数返回空串（聚合降级时不渲染）。
    """
    if not categories:
        return ""
    order = ["infra", "service", "capacity"]
    cats = [(k, categories[k]) for k in order if k in categories]
    cats += [(k, v) for k, v in categories.items() if k not in order]
    if not any(c.get("total_checks") for _, c in cats):
        return ""
    # 维度得分卡（三列均分）
    cards = ""
    unit = 100 // max(1, len(cats))
    for _key, c in cats:
        sc = c.get("score")
        clr = score_color(sc)
        issues = (c.get("warning", 0) + c.get("error", 0) + c.get("critical", 0))
        cards += (
            f'<td width="{unit}%" style="padding:5px;">'
            '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
            '<tr><td align="center" style="border:1px solid #E2E8F0;border-radius:10px;background:#FFFFFF;padding:12px 6px;">'
            f'<div style="font-size:11px;color:#64748B;">{escape(str(c.get("label", "")))}</div>'
            f'<div style="font-size:22px;font-weight:800;color:{clr};margin-top:3px;line-height:1.2;">{sc if sc is not None else "—"}</div>'
            f'<div style="font-size:10px;color:#94A3B8;margin-top:2px;">{c.get("total_checks", 0)} 项 · {issues} 异常</div>'
            '</td></tr></table></td>'
        )
    body = (
        '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
        f'<tr>{cards}</tr></table>'
    )
    # 各维度问题明细（仅渲染有异常的维度，避免空表刷屏）
    for _key, c in cats:
        tops = c.get("top_issues") or []
        hosts = c.get("host_stats") or []
        bad_hosts = [h for h in hosts if h.get("issues")]
        if not tops and not bad_hosts:
            continue
        rows = ""
        for h in bad_hosts[:5]:
            rows += "<tr>" + (
                cell(escape(str(h.get("host", ""))), bold=True)
                + cell(f'{h.get("score", "—")}', color=score_color(h.get("score")), align="right")
                + cell(escape("；".join(h.get("issues", [])[:3])), color=MUTED)
            ) + "</tr>"
        if rows:
            body += (
                f'<div style="margin-top:10px;font-size:12px;font-weight:700;color:{TEXT};">'
                f'{escape(str(c.get("label", "")))} · 问题主机</div>'
                + data_table(["主机", "得分", "异常项"], rows)
            )
    return section("分类分析", body)


def trend_svg(trend: list, width: int = 620, height: int = 180) -> str:
    """逐日趋势纯 SVG 折线图（均分折线 + 80/60 参考线 + 问题数柱，无 JS 依赖）。

    trend: [{date, avg_score, total_issues, ...}]；空/单点返回空串。
    邮件客户端与 weasyprint 均原生渲染 SVG； Outlook 桌面降级为不显示（表格仍在）。
    """
    pts = [t for t in (trend or []) if t.get("avg_score") is not None]
    if len(pts) < 2:
        return ""
    pad_l, pad_r, pad_t, pad_b = 34, 12, 14, 26
    iw, ih = width - pad_l - pad_r, height - pad_t - pad_b
    n = len(pts)
    max_issues = max([t.get("total_issues", 0) for t in pts], default=0) or 1

    def x(i):
        return pad_l + (iw * i / (n - 1))

    def y(score):
        return pad_t + ih * (1 - max(0, min(100, float(score))) / 100)

    # 问题柱（底部浅红，高度按问题数占比）
    bars = ""
    bw = max(4, min(18, iw / n * 0.5))
    for i, t in enumerate(pts):
        bh = ih * (t.get("total_issues", 0) / max_issues) * 0.35
        if bh > 0:
            bars += (f'<rect x="{x(i) - bw / 2:.1f}" y="{pad_t + ih - bh:.1f}" '
                     f'width="{bw:.1f}" height="{bh:.1f}" fill="#FEE2E2" rx="2"/>')
    # 80/60 参考线
    refs = ""
    for val, clr, lbl in [(80, OK, "80"), (60, WARN, "60")]:
        yy = y(val)
        refs += (f'<line x1="{pad_l}" y1="{yy:.1f}" x2="{width - pad_r}" y2="{yy:.1f}" '
                 f'stroke="{clr}" stroke-width="1" stroke-dasharray="4 3" opacity="0.55"/>'
                 f'<text x="{pad_l - 6}" y="{yy + 3:.1f}" font-size="9" fill="{clr}" text-anchor="end">{lbl}</text>')
    # 均分折线 + 数据点
    poly = " ".join(f"{x(i):.1f},{y(t['avg_score']):.1f}" for i, t in enumerate(pts))
    dots = "".join(
        f'<circle cx="{x(i):.1f}" cy="{y(t["avg_score"]):.1f}" r="3" fill="{score_color(t["avg_score"])}" stroke="#FFFFFF" stroke-width="1"/>'
        for i, t in enumerate(pts))
    # X 轴日期标签（最多 8 个，避免拥挤）
    step = max(1, n // 8)
    labels = "".join(
        f'<text x="{x(i):.1f}" y="{height - 8}" font-size="9" fill="{MUTED}" text-anchor="middle">{escape(str(t.get("date", ""))[-5:])}</text>'
        for i, t in enumerate(pts) if i % step == 0 or i == n - 1)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" style="max-width:100%;height:auto;font-family:{FONT};">'
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#FFFFFF" rx="8"/>'
        f'{bars}{refs}'
        f'<polyline points="{poly}" fill="none" stroke="{BRAND}" stroke-width="2" stroke-linejoin="round"/>'
        f'{dots}{labels}'
        f'<text x="{pad_l}" y="{height - 8}" font-size="9" fill="{FAINT}">均分折线 · 浅红柱=问题数</text>'
        '</svg>'
    )


def capacity_section(forecasts: list) -> str:
    """容量风险预警段：耗尽倒计时表（最紧迫在前），无预测项返回空串。

    forecasts: capacity_forecast.forecast_from_results 输出
    [{host, check, instance, current, days_left, exhaust_date, slope, level}]。
    level: critical ≤7天（红）/ warning ≤30天（琥珀）/ notice ≤90天（蓝）。
    """
    if not forecasts:
        return ""
    level_color = {"critical": DANGER, "warning": WARN, "notice": INFO}
    level_label = {"critical": "紧急", "warning": "关注", "notice": "提示"}
    rows = ""
    for f in forecasts:
        clr = level_color.get(f.get("level", "notice"), INFO)
        lbl = level_label.get(f.get("level", "notice"), "提示")
        name = f.get("check", "")
        if f.get("instance"):
            name += f' · {f["instance"]}'
        days = f.get("days_left")
        days_txt = "已满" if days == 0 else f"{days} 天"
        rows += "<tr>" + (
            cell(escape(str(f.get("host", ""))), bold=True)
            + cell(escape(name))
            + cell(f'{f.get("current", "—")}%', align="right", mono=True)
            + cell(f'+{f.get("slope", "—")}%/天', align="right", mono=True, color=MUTED)
            + cell(f'<b style="color:{clr}">{days_txt}</b>', align="right")
            + cell(escape(str(f.get("exhaust_date", "—"))), mono=True, color=MUTED)
            + cell(f'<span style="color:{clr};font-weight:700;">{lbl}</span>')
        ) + "</tr>"
    note = ('<div style="font-size:11px;color:#94A3B8;margin-top:6px;">'
            '按近 7 日日均增速线性外推；仅展示拟合可信（R²≥0.6）且 90 天内耗尽的项。'
            '预测供容量规划参考，实际增速受业务变化影响。</div>')
    return section("容量风险预警", data_table(
        ["主机", "检查项", "当前", "增速", "预计耗尽", "耗尽日期", "级别"], rows) + note)
