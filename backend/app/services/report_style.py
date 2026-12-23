"""巡检报告统一视觉（邮件安全版 · IBM Carbon 风格）

三种报告（单次巡检记录 / 计划报告 / 全局综合报告）共用同一套品牌化、语义化样式。
设计对齐 IBM Carbon Design System（设计稿：opendesign 项目 ai-ibm-a55b，
移植映射见其 DESIGN-NOTES.md）：
  - 唯一品牌/交互色 Blue 60 #0f62fe；语义色 正常 Green 50 #24a148 /
    警告 Yellow 30 #f1c21b（仅指示件：色块/圆点/pill 底）/ 严重 Red 60 #da1e28
  - 文字层级 Gray 100 #161616 / Gray 70 #525252 / Gray 50 #8d8d8d；警告级文字
    统一 Gray 100（黄字白底不可读），警示语义由指示件承载
  - 评分口径与全站 80/60 一致：≥80 正常绿 / 60-79 正文色 / <60 严重红
  - 直角 0 圆角（含标签/胶囊），无阴影无渐变，hairline 边框 #e0e0e0

邮件客户端兼容约束（本模块只产出安全结构）：
  - 布局用 <table>，邮件安全基线宽度 720px、桌面网页增强至 880px；
    容器内容用 %；禁用 flex/grid 依赖
  - 关键色直接内联（background/color/border），不使用 CSS 变量
  - 直角/hairline 不依赖圆角渲染，Outlook 等客户端表现一致
  - 字体栈：IBM Plex Sans 优先 + 中文字体回退，数字/等宽用 IBM Plex Mono 栈
"""

from html import escape

from app.services.product_info import (
    PRODUCT_DESCRIPTION, get_product_name, get_product_version,
)

# ─── 品牌与语义色（Carbon token；email 常量，勿用 CSS 变量） ───
BRAND = "#0f62fe"        # Blue 60 — 唯一品牌/交互色
BRAND_DEEP = "#0043ce"   # Blue 70 — hover/深色
BRAND_VIOLET = "#0043ce" # 旧渐变端色已废弃，统一 Blue 70
BRAND_SOFT = "#edf5ff"   # Blue 10 — 浅底
BRAND_BORDER = "#c6c6c6" # Gray 30 — 通用边框

INK = "#161616"          # Gray 100 — 正文/强调
TEXT = "#161616"         # Gray 100
MUTED = "#525252"        # Gray 70 — 次要文字
FAINT = "#8d8d8d"        # Gray 50 — 弱文字/图标
LINE = "#e0e0e0"         # Gray 20 — hairline 边框
LINE_SOFT = "#e0e0e0"    # Gray 20
BG_PAGE = "#f4f4f4"      # Gray 10 — 页面底色
SURFACE = "#FFFFFF"
GRAY_SOFT = "#f4f4f4"    # Gray 10 — 表头/横幅浅面
RED_SOFT = "#fff1f1"     # Red 10 — 严重 pill 底
GREEN_SOFT = "#defbe6"   # Green 10 — 正常 pill 底
GREEN_DEEP = "#0e6027"   # Green 70 — 深绿文字
YELLOW_SOFT = "#fdf6dd"  # Yellow 10 — 警告 pill 底

OK = "#24a148"           # Green 50 — 正常
WARN = "#f1c21b"         # Yellow 30 — 警告（仅指示件，勿作文本色）
DANGER = "#da1e28"       # Red 60 — 严重
INFO = "#0f62fe"         # Blue 60 — 提示
HIGH = "#da1e28"         # high 级并入 Red 60
MISSING = "#c6c6c6"      # Gray 30 — 未采集/缺失（矩阵灰格）

FONT = ("'IBM Plex Sans','PingFang SC','Microsoft YaHei',"
        "'Helvetica Neue',Arial,sans-serif")
MONO = "'IBM Plex Mono',Menlo,Consolas,monospace"


# 周期文案（digest / plan / 单次报告共用单一真相源）
PERIOD_LABEL = {"daily": "日报", "weekly": "周报", "monthly": "月报"}


def email_head(title: str) -> str:
    """邮件报告 <head>：基础文档声明 + 渐进增强的桌面/窄屏/打印样式。

    邮件客户端兼容约束不变：关键布局与颜色仍全部内联在 table 中；
    ``<style>`` 只做网页、移动客户端和打印的渐进增强（桌面宽度 880px、
    移动端 KPI 两列、数据表局部横滚、打印表头重复），被客户端忽略时
    自动退化为 720px 内联布局，不依赖 flex/grid。
    """
    return (
        '<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n'
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
        f"<title>{escape(title)}</title>\n"
        '<style>\n'
        'body{-webkit-text-size-adjust:100%;}\n'
        '.rpt-table-wrap{overflow-x:auto;-webkit-overflow-scrolling:touch;}\n'
        '.rpt-sec-body .md-table-wrap{max-width:100%;overflow-x:auto;'
        '-webkit-overflow-scrolling:touch;}\n'
        '.rpt-sec-body .ai-table{border-collapse:collapse;font-size:12px;min-width:520px;}\n'
        '.rpt-sec-body .ai-table th,.rpt-sec-body .ai-table td{'
        'border:1px solid #e0e0e0;padding:6px 8px;text-align:left;}\n'
        '@media screen and (min-width:960px){\n'
        '  .rpt-shell{max-width:880px !important;}\n'
        '  .rpt-pad{padding-left:32px !important;padding-right:32px !important;}\n'
        '}\n'
        '@media screen and (max-width:720px){\n'
        '  .rpt-page{padding:8px 4px !important;}\n'
        '  .rpt-shell{table-layout:fixed !important;}\n'
        '  .rpt-pad{padding-left:12px !important;padding-right:12px !important;}\n'
        '  .rpt-kpi,.rpt-kpi tbody,.rpt-kpi tr{display:block !important;width:100% !important;}\n'
        '  .rpt-kpi td{display:inline-block !important;width:50% !important;'
        'box-sizing:border-box !important;border-right:0 !important;'
        'border-bottom:1px solid #e0e0e0 !important;vertical-align:top !important;}\n'
        '  .rpt-kpi td:nth-child(odd){border-right:1px solid #e0e0e0 !important;}\n'
        '  .rpt-kpi td:nth-child(odd):last-child{border-right:0 !important;}\n'
        '  .rpt-table-wrap > table{min-width:600px;}\n'
        '}\n'
        '@media screen and (max-width:360px){\n'
        '  .rpt-cards,.rpt-cards tbody,.rpt-cards tr{display:block !important;width:100% !important;}\n'
        '  .rpt-cards td{display:inline-block !important;width:50% !important;'
        'box-sizing:border-box !important;border-right:0 !important;'
        'border-bottom:1px solid #e0e0e0 !important;vertical-align:top !important;}\n'
        '  .rpt-cards td:nth-child(odd){border-right:1px solid #e0e0e0 !important;}\n'
        '  .rpt-cards td:nth-child(odd):last-child{border-right:0 !important;}\n'
        '}\n'
        '@page{size:A4;margin:10mm 12mm;'
        '@top-left{content:"Zabbix 智能巡检平台";font-size:9px;color:#525252;}'
        '@top-right{content:counter(page) " / " counter(pages);font-size:9px;color:#525252;}'
        '@bottom-center{content:"本报告由系统自动生成";font-size:9px;color:#8d8d8d;}}\n'
        '@media print{\n'
        '  body{background:#ffffff !important;-webkit-print-color-adjust:exact;'
        'print-color-adjust:exact;}\n'
        '  .rpt-page{padding:0 !important;background:#ffffff !important;}\n'
        '  .rpt-shell{max-width:100% !important;border:0 !important;}\n'
        '  .rpt-table-wrap,.rpt-sec-body .md-table-wrap{overflow:visible !important;}\n'
        '  .rpt-data thead{display:table-header-group;}\n'
        '  .rpt-data tr{break-inside:avoid;}\n'
        '}\n'
        '</style>\n</head>\n'
    )


def score_color(v) -> str:
    """评分 → 语义色（正常绿 / 告警正文色 / 严重红；阈值默认 80/60 可配）"""
    if v is None or v == "" or v == "-":
        return MUTED
    try:
        n = float(v)
    except (TypeError, ValueError):
        return MUTED
    from app.services.thresholds import score_thresholds
    ok, warn = score_thresholds()
    return OK if n >= ok else TEXT if n >= warn else DANGER


def delta_html(d) -> str:
    """环比差值 → 带符号内联 HTML（+n / -n）；None 渲染为 '-’。"""
    if d is None:
        return f'<span style="color:{MUTED}">-</span>'
    sign = "+" if d > 0 else ""
    return (f'<span style="color:{OK if d > 0 else DANGER if d < 0 else MUTED};font-weight:600">'
            f"{sign}{d}</span>")


SEV_COLOR = {
    "disaster": DANGER, "critical": DANGER, "error": DANGER, "high": HIGH,
    "warning": TEXT, "info": INFO, "ok": OK,
}


def sev_color(sev: str) -> str:
    """告警级别 → 语义色；警告级文字用正文色（黄字白底不可读），
    未知级别回落正文色。"""
    return SEV_COLOR.get((sev or "").lower(), TEXT)


# ─── 结构片断（全部 table 布局 + 内联样式） ───

def brand_bar(title: str, meta_lines: str) -> str:
    """顶部品牌条：Carbon 深色 masthead（纯色 #161616 无渐变；品牌方块 + 标题 + meta）。

    标题与 meta 上下排布，避免长统计周期/口径说明在窄容器中挤压标题。
    """
    t = escape(title)
    m = escape(meta_lines)
    return (
        '<tr>'
        '<td class="rpt-pad" style="background-color:#161616;padding:16px 24px;">'
        '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
        '<tr>'
        '<td width="12" valign="middle">'
        '<table cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
        '<tr><td width="12" height="12" bgcolor="#0f62fe" style="background:#0f62fe;font-size:0;'
        'line-height:12px;height:12px;padding:0;">&nbsp;</td></tr>'
        '</table>'
        '</td>'
        '<td valign="middle" style="padding-left:12px;">'
        f'<div style="font-size:18px;font-weight:600;color:#FFFFFF;letter-spacing:0.16px;'
        f'line-height:1.35;">{t}</div>'
        f'<div style="font-size:12px;color:#c6c6c6;letter-spacing:0.16px;'
        f'line-height:1.6;margin-top:4px;">{m}</div>'
        '</td>'
        '</tr>'
        '</table>'
        '</td>'
        '</tr>'
    )


def brand_header(title: str, meta_lines: str) -> str:
    """品牌头外壳，返回可直接放入 <table> 的行内容。"""
    return brand_bar(title, meta_lines)


def body_open(width: int = 720) -> str:
    """邮件正文外壳开头（Gray 10 页面底色 + 居中白色直角容器，宽度可调默认 720）。

    ``rpt-page`` / ``rpt-shell`` 是桌面与窄屏媒体的渐进增强钩子；桌面网页
    在 ``email_head`` 的 960px+ 媒体查询中扩展到 880px，邮件客户端忽略该规则
    时仍按内联 720px 渲染。
    """
    return (
        f'<body style="margin:0;padding:0;background:#f4f4f4;font-family:{FONT};'
        f'font-size:14px;line-height:22px;color:{TEXT};">'
        '<table class="rpt-page" width="100%" cellpadding="0" cellspacing="0" border="0" '
        'style="background:#f4f4f4;padding:16px 8px;">'
        '<tr><td align="center">'
        '<table class="rpt-shell" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="border-collapse:collapse;max-width:{width}px;width:100%;background:#FFFFFF;'
        'border:1px solid #e0e0e0;">'
    )


def body_close(footer_note: str = "", *, system_title: str = "") -> str:
    """白色主体结束 + 页脚（Gray 10 底：产品名称/版本/说明 + 报告上下文说明）。"""
    product_name = escape(
        system_title.strip() if system_title and system_title.strip()
        else get_product_name()
    )
    version = escape(get_product_version())
    description = escape(PRODUCT_DESCRIPTION)
    note = footer_note or "本报告由 Zabbix 智能巡检平台自动生成。"
    f = (
        '<tr><td class="rpt-pad" style="padding:14px 24px;background:#f4f4f4;border-top:1px solid #e0e0e0;">'
        '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
        '<tr>'
        '<td style="font-size:12px;color:#161616;line-height:1.6;letter-spacing:0.32px;font-weight:600;">'
        f'{product_name}'
        f'<span style="margin-left:8px;font-family:{MONO};font-size:10px;'
        f'font-weight:400;color:#525252;letter-spacing:0.32px;">v{version}</span>'
        '</td>'
        '</tr>'
        '<tr>'
        '<td style="padding-top:4px;font-size:11px;color:#525252;line-height:1.6;letter-spacing:0.32px;">'
        f'{description}'
        '</td>'
        '</tr>'
        '<tr>'
        '<td style="padding-top:6px;font-size:11px;color:#525252;line-height:1.6;letter-spacing:0.32px;">'
        f'{note}'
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


def section(title: str, body_html: str, top: int = 6, note: str = "") -> str:
    """分区标题 + 内容，Carbon 标题样式（2px Blue 60 左竖条 + 16px/600 标题）。

    ``note`` 为层级更低的 12px 说明文字，避免长口径说明混进 16px 粗体标题。
    """
    note_html = (
        f'<div style="font-size:12px;font-weight:400;color:#525252;'
        f'letter-spacing:0.16px;line-height:1.5;margin-top:3px;">{escape(note)}</div>'
        if note else ''
    )
    return (
        '<tr><td class="rpt-pad" style="padding:0 24px 16px;">'
        '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
        '<tr>'
        f'<td width="2" bgcolor="#0f62fe" style="background:#0f62fe;">&nbsp;</td>'
        f'<td style="padding-left:12px;padding-top:{top}px;">'
        f'<div style="font-size:16px;font-weight:600;color:#161616;letter-spacing:0;'
        f'line-height:1.4;">{title}</div>{note_html}</td>'
        '</tr>'
        '</table>'
        '<div class="rpt-sec-body" style="margin-top:12px;font-size:14px;color:#161616;line-height:1.6;'
        'letter-spacing:0.16px;">'
        f'{body_html}</div>'
        '</td></tr>'
    )


def kpi_row(items) -> str:
    """KPI 行：items=[(name, value_html, color)]，Carbon 平面瓷砖
    （共享 1px hairline 外框 + 列分隔线，直角，Mono 大数字）。"""
    cells = ""
    unit = 100 // max(1, len(items))
    n = len(items)
    num_size = 26 if n > 6 else 28
    for idx, (name, value, color) in enumerate(items):
        sep = 'border-right:1px solid #e0e0e0;' if idx < n - 1 else ''
        cells += (
            f'<td width="{unit}%" valign="top" style="{sep}padding:14px 10px;">'
            f'<div style="font-size:12px;color:#525252;letter-spacing:0.32px;'
            f'white-space:nowrap;">{escape(str(name))}</div>'
            f'<div style="font-family:{MONO};font-size:{num_size}px;font-weight:400;color:{color};'
            f'margin-top:6px;line-height:1.2;letter-spacing:0;white-space:nowrap;">{value}</div>'
            '</td>'
        )
    return (
        '<tr><td class="rpt-pad" style="padding:14px 24px 16px;">'
        '<table class="rpt-kpi" width="100%" cellpadding="0" cellspacing="0" border="0" '
        'style="border-collapse:collapse;'
        'border:1px solid #e0e0e0;background:#ffffff;">'
        f'<tr>{cells}</tr></table></td></tr>'
    )


def data_table(headers, rows_html: str, align_last_left: bool = False) -> str:
    """数据表骨架：Carbon DataTable（Gray 20 表头 + hairline 分隔，直角）。

    ``headers`` 元素可为字符串或 ``(主标题, 副标题)`` 二元组；副标题以 11px
    次要文字显示在表头第二行，避免长表头在窄列中硬换行。
    """
    head_cells = ""
    for h in headers:
        if isinstance(h, (tuple, list)) and len(h) == 2:
            main, sub = h
            sub_html = (
                f'<div style="display:block;font-size:11px;font-weight:400;color:#525252;'
                f'line-height:1.4;margin-top:1px;">{escape(str(sub))}</div>'
                if sub else ''
            )
            content = f'{escape(str(main))}{sub_html}'
            title_text = f"{main} {sub}".strip()
        else:
            content = escape(str(h))
            title_text = str(h)
        head_cells += (
            '<td title="{title}" style="padding:10px 8px;font-size:12px;font-weight:600;'
            'color:#161616;letter-spacing:0.16px;background-color:#e0e0e0;'
            'border-top:1px solid #e0e0e0;border-bottom:1px solid #e0e0e0;'
            'vertical-align:bottom;white-space:nowrap;">{content}</td>'
        ).format(title=escape(title_text), content=content)
    return (
        '<div class="rpt-table-wrap">'
        '<table class="rpt-data" width="100%" cellpadding="0" cellspacing="0" border="0" '
        'style="border-collapse:collapse;margin-top:6px;font-size:13px;color:#161616;'
        'line-height:1.5;letter-spacing:0.16px;">'
        f'<thead><tr>{head_cells}</tr></thead>'
        f'<tbody>{rows_html}</tbody>'
        '</table>'
        '</div>'
    )


def cell(text_html: str, width: str = "", bold: bool = False, align: str = "left",
         bottom: bool = True, color: str = "", mono: bool = False, colspan: int = 0,
         nowrap: bool = False) -> str:
    """单元格 HTML（宽/加粗/对齐/下边框/颜色/等宽/colspan/nowrap 可选；加粗统一 600，
    等宽继承表格字号，hairline 下边框）。"""
    w = f'width:{width};' if width else ""
    b = 'font-weight:600;' if bold else ""
    c = f'color:{color};' if color else ""
    m = f'font-family:{MONO};' if mono else ""
    bb = f"border-bottom:1px solid {LINE_SOFT};" if bottom else ""
    cs = f' colspan="{colspan}"' if colspan else ""
    nw = 'white-space:nowrap;' if nowrap else ""
    return (f'<td{cs} style="{bb}{w}{c}{b}{m}text-align:{align};padding:10px 8px;'
            f'line-height:1.5;{nw}">'
            f"{text_html}</td>")



def verdict_banner(score, issues: int = 0, missing: int = 0, critical: int = 0,
                   unknown: int = 0) -> str:
    """红黄绿总体判定条（结论先行，置于 KPI 之前）。

    判定口径与全站阈值一致：正常 / 告警 / 严重；
    缺失模板或严重问题存在时由「正常」降级为「告警」。score 为 None（无数据）灰色。
    """
    if score is None or score == "" or score == "-":
        color, label, note = MUTED, "暂无数据", "本周期无可用巡检评分"
    else:
        try:
            n = float(score)
        except (TypeError, ValueError):
            n = 0
        from app.services.thresholds import score_level_labels, score_thresholds
        ok, warn = score_thresholds()
        normal_label, warn_label, severe_label = score_level_labels()
        if n >= ok:
            color, label = OK, normal_label
        elif n >= warn:
            color, label = WARN, warn_label
        else:
            color, label = DANGER, severe_label
        if label == normal_label and (missing or critical or unknown):
            color, label = WARN, warn_label
        note = f"综合均分 {score}"
    extras = []
    if missing:
        extras.append(f"{missing} 个模板缺失")
    if critical:
        extras.append(f"{critical} 个严重问题")
    if unknown:
        extras.append(f"{unknown} 项未知（数据陈旧/无法判定）")
    if issues:
        extras.append(f"{issues} 个问题待关注")
    extra_txt = (" · " + "，".join(extras)) if extras else ""
    return (
        '<tr><td class="rpt-pad" style="padding:14px 24px 12px;">'
        '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse">'
        '<tr>'
        f'<td width="3" bgcolor="{color}" style="background:{color};font-size:0;'
        f'line-height:0;">&nbsp;</td>'
        '<td style="background:#f4f4f4;padding:14px 18px;">'
        f'<span style="font-size:14px;font-weight:600;color:#161616;">总体判定：{label}</span>'
        f'<span style="font-size:14px;color:#525252;margin-left:8px;">{escape(note)}{escape(extra_txt)}</span>'
        '</td>'
        '</tr></table></td></tr>'
    )


def category_section(categories: dict, include_top_issues: bool = False) -> str:
    """分类分析段：三维度得分卡 + 各维度问题主机/Top 异常（邮件安全 table 布局）。

    categories 为 category_aggregator 输出（infra/service/capacity）；
    空 dict / 全零检查数返回空串（聚合降级时不渲染）。
    include_top_issues=True 时追加跨分类「重点异常」表（全局综合报告无单独
    异常明细段，用它避免仅展示前 5 台主机导致严重问题被截断）。
    """
    if not categories:
        return ""
    order = ["availability", "performance", "capacity", "hardware", "alert", "infra", "service"]
    cats = [(k, categories[k]) for k in order if k in categories]
    cats += [(k, v) for k, v in categories.items() if k not in order]
    if not any(c.get("total_checks") for _, c in cats):
        return ""
    # 维度得分卡（三列均分；Carbon 平面瓷砖：hairline 边框直角，Mono 大数字）
    cards = ""
    unit = 100 // max(1, len(cats))
    n = len(cats)
    for idx, (_key, c) in enumerate(cats):
        sc = c.get("score") if c.get("total_checks") else None
        clr = score_color(sc)
        issues = (c.get("warning", 0) + c.get("error", 0) + c.get("critical", 0))
        total_checks = c.get("total_checks", 0)
        unknown = c.get("unknown")
        if unknown is None:
            unknown = max(0, total_checks - c.get("healthy", 0) - issues)
        sep = 'border-right:1px solid #e0e0e0;' if idx < n - 1 else ''
        abn_clr = DANGER if issues else FAINT
        unk_txt = (f' · <span style="color:{MUTED};">{unknown} 未知</span>'
                   if unknown else '')
        cards += (
            f'<td width="{unit}%" valign="top" style="{sep}padding:16px 14px;">'
            f'<div style="font-size:12px;color:#525252;letter-spacing:0.32px;">{escape(str(c.get("label", "")))}</div>'
            f'<div style="font-family:{MONO};font-size:32px;font-weight:400;color:{clr};'
            f'margin-top:6px;line-height:1.2;letter-spacing:0;">{sc if sc is not None else "—"}</div>'
            f'<div style="font-size:12px;color:#8d8d8d;margin-top:6px;letter-spacing:0.16px;">'
            f'{total_checks} 项 · <span style="color:{abn_clr};">{issues} 异常</span>{unk_txt}</div>'
            '</td>'
        )
    body = (
        '<table class="rpt-cards" width="100%" cellpadding="0" cellspacing="0" border="0" '
        'style="border-collapse:collapse;'
        'border:1px solid #e0e0e0;background:#ffffff;">'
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
                + cell(f'{h.get("score", "—")}', color=score_color(h.get("score")),
                       align="right", nowrap=True)
                + cell(escape("；".join(h.get("issues", [])[:3])), color=MUTED)
            ) + "</tr>"
        if rows:
            body += (
                f'<div style="margin-top:12px;font-size:12px;font-weight:600;color:#161616;'
                f'letter-spacing:0.16px;">'
                f'{escape(str(c.get("label", "")))} · 问题主机</div>'
                + data_table(["主机", "得分", "异常项"], rows)
            )
    if include_top_issues:
        rank = {"critical": 0, "error": 1, "warning": 2}
        all_issues = []
        for _key, c in cats:
            for item in (c.get("top_issues") or []):
                all_issues.append((c.get("label", ""), item))
        all_issues.sort(key=lambda pair: rank.get(str(pair[1].get("severity", "")).lower(), 3))
        issue_rows = ""
        for label, item in all_issues[:15]:
            sev = str(item.get("severity", ""))
            value = f'{item.get("value", "")}{item.get("unit", "")}'
            issue_rows += "<tr>" + (
                cell(escape(str(label)), color=MUTED)
                + cell(f'<b style="color:{sev_color(sev)}">{escape(sev.upper())}</b>',
                       nowrap=True)
                + cell(escape(str(item.get("host", ""))), bold=True)
                + cell(escape(str(item.get("check", ""))))
                + cell(escape(value), mono=True, color=MUTED, nowrap=True)
                + cell(escape(str(item.get("threshold") or "—")), mono=True,
                       color=MUTED, nowrap=True)
            ) + "</tr>"
        if issue_rows:
            body += (
                '<div style="margin-top:12px;font-size:12px;font-weight:600;color:#161616;'
                'letter-spacing:0.16px;">重点异常（按严重级别排序）</div>'
                + data_table(["分类", "级别", "主机", "检查项", "当前值", "阈值"], issue_rows)
            )
    return section("分类分析", body)


def trend_svg(trend: list, width: int = 660, height: int = 230) -> str:
    """逐日趋势纯 SVG 折线图（Carbon 图表：Blue 60 折线 + Gray 30 虚线参考线
    + 浅灰问题柱，无 JS 依赖）。

    trend: [{date, avg_score, total_issues, ...}]；空/单点返回空串。
    邮件客户端与 weasyprint 均原生渲染 SVG； Outlook 桌面降级为不显示（表格仍在）。
    """
    pts = [t for t in (trend or []) if t.get("avg_score") is not None]
    if len(pts) < 2:
        return ""
    pad_l, pad_r, pad_t, pad_b = 38, 14, 16, 30
    iw, ih = width - pad_l - pad_r, height - pad_t - pad_b
    n = len(pts)
    max_issues = max([t.get("total_issues", 0) for t in pts], default=0) or 1

    def x(i):
        return pad_l + (iw * i / (n - 1))

    def y(score):
        return pad_t + ih * (1 - max(0, min(100, float(score))) / 100)

    # 问题柱（底部浅灰 Gray 20，高度按问题数占比）
    bars = ""
    bw = max(4, min(18, iw / n * 0.5))
    for i, t in enumerate(pts):
        bh = ih * (t.get("total_issues", 0) / max_issues) * 0.35
        if bh > 0:
            bars += (f'<rect x="{x(i) - bw / 2:.1f}" y="{pad_t + ih - bh:.1f}" '
                     f'width="{bw:.1f}" height="{bh:.1f}" fill="#e0e0e0"/>')
    # 顶/底轴线 + 100/评分阈值参考线（Gray 30 虚线，Carbon 图表规范）
    from app.services.thresholds import score_thresholds
    _ok, _warn = score_thresholds()
    refs = (f'<line x1="{pad_l}" y1="{y(100):.1f}" x2="{width - pad_r}" y2="{y(100):.1f}" '
            f'stroke="#e0e0e0" stroke-width="1"/>'
            f'<line x1="{pad_l}" y1="{y(0):.1f}" x2="{width - pad_r}" y2="{y(0):.1f}" '
            f'stroke="#c6c6c6" stroke-width="1"/>')
    for val, lbl in [(100, "100"), (_ok, str(_ok)), (_warn, str(_warn))]:
        yy = y(val)
        if val != 100:
            refs += (f'<line x1="{pad_l}" y1="{yy:.1f}" x2="{width - pad_r}" y2="{yy:.1f}" '
                     f'stroke="#c6c6c6" stroke-width="1" stroke-dasharray="4 4"/>')
        refs += (f'<text x="{pad_l - 8}" y="{yy + 4:.1f}" font-size="12" fill="#525252" '
                 f'text-anchor="end" font-family="{MONO}">{lbl}</text>')
    # 均分折线（Blue 60）+ 数据点（末点加大 + 分值标注）
    poly = " ".join(f"{x(i):.1f},{y(t['avg_score']):.1f}" for i, t in enumerate(pts))
    last = len(pts) - 1
    dots = ""
    for i, t in enumerate(pts):
        rr = 4 if i == last else 3
        dots += (f'<circle cx="{x(i):.1f}" cy="{y(t["avg_score"]):.1f}" r="{rr}" '
                 f'fill="{BRAND}" stroke="#FFFFFF" stroke-width="1.5"/>')
    last_t = pts[last]
    score_note = (f'<text x="{x(last):.1f}" y="{y(last_t["avg_score"]) - 11:.1f}" '
                  f'font-size="13" fill="#161616" text-anchor="middle" '
                  f'font-family="{MONO}">{last_t["avg_score"]}</text>')
    # X 轴日期标签（最多 8 个，避免拥挤）
    step = max(1, n // 8)
    labels = "".join(
        f'<text x="{x(i):.1f}" y="{height - 12}" font-size="12" fill="#525252" text-anchor="middle">{escape(str(t.get("date", ""))[-5:])}</text>'
        for i, t in enumerate(pts) if i % step == 0 or i == n - 1)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" style="display:block;max-width:100%;height:auto;'
        f'font-family:{FONT};">'
        f'{bars}{refs}'
        f'<polyline points="{poly}" fill="none" stroke="{BRAND}" stroke-width="2" '
        f'stroke-linejoin="round" stroke-linecap="round"/>'
        f'{dots}{score_note}{labels}'
        '</svg>'
    )


def capacity_table(forecasts: list) -> str:
    """容量风险预警内容（耗尽倒计时表 + 说明注，最紧迫在前），无预测项返回空串。

    forecasts: capacity_forecast.forecast_from_results 输出
    [{host, check, instance, current, days_left, exhaust_date, slope, level}]。
    level: critical ≤7天（红）/ warning ≤30天（琥珀）/ notice ≤90天（蓝）。
    邮件版用 capacity_section（带 section 外壳）；网页版（report_service）由调用方
    自行包 .section 容器——邮件 <tr>/<td> 外壳混入 div 页面会被解析器丢弃、整段左移。
    """
    if not forecasts:
        return ""
    # level → Carbon pill（浅底 + 可读前景；警告级 Yellow 10 底 + Gray 100 字）
    level_pill = {
        "critical": ("紧急", RED_SOFT, DANGER),
        "warning": ("关注", YELLOW_SOFT, "#161616"),
        "notice": ("提示", BRAND_SOFT, BRAND),
    }
    rows = ""
    for f in forecasts:
        lbl, pbg, pfg = level_pill.get(f.get("level", "notice"), level_pill["notice"])
        name = str(f.get("check", ""))
        inst = f.get("instance")
        if inst and name != str(inst) and not name.endswith(f" · {inst}"):
            name += f' · {inst}'
        days = f.get("days_left")
        days_txt = "已满" if days == 0 else f"{days} 天"
        rows += "<tr>" + (
            cell(escape(str(f.get("host", ""))), bold=True)
            + cell(escape(name))
            + cell(f'{f.get("current", "—")}%', align="right", mono=True, nowrap=True)
            + cell(f'+{f.get("slope", "—")}%/天', align="right", mono=True,
                   color=MUTED, nowrap=True)
            + cell(f'<b style="color:#161616">{days_txt}</b>', align="right", nowrap=True)
            + cell(escape(str(f.get("exhaust_date", "—"))), mono=True,
                   color=MUTED, nowrap=True)
            + cell(f'<span style="background:{pbg};color:{pfg};padding:1px 8px 2px;'
                   f'border-radius:0;font-size:12px;line-height:16px;'
                   f'white-space:nowrap;">{lbl}</span>', nowrap=True)
        ) + "</tr>"
    note = ('<div style="font-size:12px;color:#525252;margin-top:8px;letter-spacing:0.16px;">'
            '按近 7 日日均增速线性外推；仅展示拟合可信（R²≥0.6）且 90 天内耗尽的项。'
            '预测供容量规划参考，实际增速受业务变化影响。</div>')
    return data_table(
        ["主机", "检查项", "当前", "增速", "预计耗尽", "耗尽日期", "级别"], rows) + note


def capacity_section(forecasts: list) -> str:
    """邮件版容量风险预警段：Carbon section 外壳 + capacity_table 内容。"""
    content = capacity_table(forecasts)
    if not content:
        return ""
    return section("容量风险预警", content)
