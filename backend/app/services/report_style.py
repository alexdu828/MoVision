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

from datetime import datetime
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


def score_color(v) -> str:
    """评分 → 语义色（正常≥80 / 告警 60-79 / 严重 <60）"""
    if v is None or v == "" or v == "-":
        return MUTED
    try:
        n = float(v)
    except (TypeError, ValueError):
        return MUTED
    return OK if n >= 80 else WARN if n >= 60 else DANGER


def score_label(v) -> str:
    """评分 → 文案标签（正常/告警/严重；空值返回 -）。"""
    if v is None or v == "" or v == "-":
        return "-"
    try:
        n = float(v)
    except (TypeError, ValueError):
        return "-"
    return "正常" if n >= 80 else "告警" if n >= 60 else "严重"


def delta_color(d) -> str:
    """环比差值 → 语义色（升=正常，降=严重，平/无=灰）。"""
    if d is None:
        return MUTED
    if d > 0:
        return OK
    if d < 0:
        return DANGER
    return MUTED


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
         bottom: bool = True, color: str = "") -> str:
    """单元格 HTML（宽/加粗/对齐/下边框/颜色可选）。"""
    w = f'width:{width};' if width else ""
    b = f'font-weight:600;' if bold else ""
    c = f'color:{color};' if color else ""
    bb = f"border-bottom:1px solid {LINE_SOFT};" if bottom else ""
    return (f'<td style="{w}{bb}{c}{b}text-align:{align};padding:7px 10px;">'
            f"{text_html}</td>")


def chip(text: str, color: str = BRAND, solid: bool = False) -> str:
    """胶囊徽章：solid=实心白字，否则描边淡底。"""
    if solid:
        style = (f"display:inline-block;padding:1px 8px;border-radius:999px;"
                 f"background:{color};color:#FFFFFF;font-size:10px;font-weight:700;")
    else:
        style = (f"display:inline-block;padding:1px 8px;border-radius:999px;"
                 f"border:1px solid {color}55;background:{color}18;color:{color};"
                 f"font-size:10px;font-weight:700;")
    return f'<span style="{style}">{escape(text)}</span>'


def gen_time() -> str:
    """当前时间文本（YYYY-MM-DD HH:MM）。"""
    return datetime.now().strftime("%Y-%m-%d %H:%M")


# 兼容旧入口名
def score_color_old(v) -> str:
    """旧入口名兼容：等价于 score_color。"""
    return score_color(v)
