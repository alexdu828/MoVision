"""Artifact 确定性渲染器（阶段三/四：文档与结构化表格）。

模型只提供 Markdown 正文；这里负责：
- 从 ``AnalysisResult`` 生成统一的 Markdown 文档（含元数据与截断警告）；
- Markdown → HTML 后经过严格白名单消毒，绝不直接信任模型 HTML；
- 生成固定模板的独立 HTML/PDF/DOCX 文档（无脚本、无外部资源）；
- 基于后端结构化问题数据生成多 Sheet XLSX（公式注入防护、行数限制）；
- 识别追问中的简单文件生成请求，供路由走确定性生成路径。

PDF 渲染器通过 ``_render_pdf_bytes`` 隔离，当前实现为 WeasyPrint：
生产镜像已安装 Pango/Cairo 与 WenQuanYi Zen Hei 中文字体，且无 Chromium；
后续替换渲染器只需改这一处，业务层不依赖具体库。
"""

from __future__ import annotations

import html
import io
import re
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
from typing import Any, Iterable

from app.config import settings
from app.services.ai_analyzer import AIAnalyzer
from app.services.ai.artifact_types import AnalysisResult, ArtifactSpec, ArtifactLimitError

TRUNCATED_WARNING = "源报告因模型输出上限被截断，文件内容可能不完整"
ALLOWED_FORMATS = ("md", "html", "pdf", "docx", "xlsx")
DEFAULT_TITLE = "深度根因分析报告"
XLSX_PREVIEW_ROWS = 20
XLSX_PREVIEW_COLS = 12

_ALLOWED_TAGS = {
    "p", "br", "strong", "em", "b", "i", "code", "pre", "del",
    "ul", "ol", "li", "blockquote", "h1", "h2", "h3", "h4", "hr",
    "span", "table", "thead", "tbody", "tr", "th", "td", "div",
}
_VOID_TAGS = {"br", "hr"}
_DANGEROUS_TAGS = {
    "script", "style", "iframe", "object", "embed", "svg", "math", "template",
    "noscript", "form", "input", "button", "textarea", "select", "option",
    "link", "meta", "base", "img", "video", "audio", "source", "canvas",
    "frame", "frameset", "applet",
}
# 这些危险标签没有闭合标签，不能累加 skip_depth，否则会吞掉后续正文
_DANGEROUS_VOID_TAGS = {
    "img", "input", "link", "meta", "base", "source", "embed", "frame",
}
_ALLOWED_CLASSES = {
    "md-table-wrap", "ai-table", "ai-list", "md-align-center", "md-align-right",
}
_SAFE_CLASS_RE = re.compile(r"^[A-Za-z0-9 _-]+$")


class _WhitelistHTMLSanitizer(HTMLParser):
    """只保留白名单标签和受控 class 的 HTML 片段消毒器。

    不保留任何事件属性、style、href/src 或模型自定义属性；危险标签的内容
    （script/style 等）整体丢弃，其余未知标签仅剥掉标签、保留文本。
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._out: list[str] = []
        self._stack: list[str] = []
        self._skip_depth = 0

    def _safe_class(self, tag: str, attrs: list[tuple[str, str | None]]) -> str:
        for name, value in attrs:
            if name.lower() != "class" or not value:
                continue
            tokens = [tok for tok in value.split() if tok in _ALLOWED_CLASSES]
            if not tokens:
                return ""
            # 仅允许转换器实际会输出的 class，避免模型注入任意样式钩子
            if tag == "div" and tokens == ["md-table-wrap"]:
                return ' class="md-table-wrap"'
            if tag == "table" and tokens == ["ai-table"]:
                return ' class="ai-table"'
            if tag in ("ul", "ol") and tokens == ["ai-list"]:
                return ' class="ai-list"'
            if tag in ("th", "td"):
                align_tokens = [t for t in tokens if t in ("md-align-center", "md-align-right")]
                if len(align_tokens) == 1:
                    return f' class="{align_tokens[0]}"'
        return ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        name = tag.lower()
        if name in _DANGEROUS_TAGS:
            if name not in _DANGEROUS_VOID_TAGS:
                self._skip_depth += 1
            return
        if self._skip_depth or name not in _ALLOWED_TAGS:
            return
        if name in _VOID_TAGS:
            self._out.append(f"<{name}>")
            return
        cls = self._safe_class(name, attrs)
        self._out.append(f"<{name}{cls}>")
        self._stack.append(name)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        name = tag.lower()
        if name in _DANGEROUS_TAGS:
            return
        if self._skip_depth or name not in _ALLOWED_TAGS:
            return
        if name in _VOID_TAGS:
            self._out.append(f"<{name}>")
            return
        # 非 void 的自闭合标签按空元素处理，保持输出确定
        cls = self._safe_class(name, attrs)
        self._out.append(f"<{name}{cls}></{name}>")

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        if name in _DANGEROUS_TAGS:
            if name not in _DANGEROUS_VOID_TAGS and self._skip_depth:
                self._skip_depth -= 1
            return
        if self._skip_depth or name not in _ALLOWED_TAGS or name in _VOID_TAGS:
            return
        if name in self._stack:
            while self._stack:
                top = self._stack.pop()
                self._out.append(f"</{top}>")
                if top == name:
                    break

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        self._out.append(html.escape(data, quote=False))

    def handle_entityref(self, name: str) -> None:
        if not self._skip_depth:
            self._out.append(html.escape(f"&{name};", quote=False))

    def handle_charref(self, name: str) -> None:
        if not self._skip_depth:
            self._out.append(html.escape(f"&#{name};", quote=False))

    def handle_comment(self, data: str) -> None:
        return

    def handle_decl(self, decl: str) -> None:
        return

    def handle_pi(self, data: str) -> None:
        return

    def unknown_decl(self, data: str) -> None:
        return

    def get_html(self) -> str:
        while self._stack:
            self._out.append(f"</{self._stack.pop()}>")
        return "".join(self._out)


def sanitize_html_fragment(fragment: str | None) -> str:
    """白名单消毒 HTML 片段；所有模型输出/预览内容都必须经过此函数。"""
    if not fragment:
        return ""
    parser = _WhitelistHTMLSanitizer()
    parser.feed(fragment)
    parser.close()
    return parser.get_html()


def _markdown_to_safe_fragment(markdown: str) -> str:
    """复用现有 Markdown 转换器，再叠加严格白名单消毒。"""
    analyzer = AIAnalyzer("http://artifact.invalid", "", "")
    return sanitize_html_fragment(analyzer._markdown_to_html(markdown))


def build_html_document(title: str, body_html: str) -> str:
    """构造无脚本、无外部资源的独立 HTML 文档。"""
    safe_title = html.escape(title or DEFAULT_TITLE, quote=False)
    safe_body = sanitize_html_fragment(body_html)
    return (
        "<!doctype html>\n"
        '<html lang="zh-CN">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"  <title>{safe_title}</title>\n"
        "  <style>\n"
        "    @page{size:A4;margin:18mm 16mm;}\n"
        "    body{margin:0;padding:28px;background:#f6f7f9;color:#1f2933;"
        "font:14px/1.75 -apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC',"
        "'Microsoft YaHei','WenQuanYi Zen Hei',sans-serif;}\n"
        "    main.doc{max-width:960px;margin:0 auto;padding:28px 32px;background:#fff;"
        "border:1px solid #e4e7ec;box-shadow:0 1px 3px rgba(16,24,40,.06);}\n"
        "    h1{font-size:22px;line-height:1.4;margin:0 0 14px;}\n"
        "    h2{font-size:18px;line-height:1.45;margin:22px 0 10px;}\n"
        "    h3{font-size:15px;line-height:1.5;margin:18px 0 8px;padding-left:8px;"
        "border-left:3px solid #7c5cff;}\n"
        "    h4{font-size:14px;margin:14px 0 6px;}\n"
        "    p{margin:0 0 10px;} ul,ol{margin:0 0 10px;padding-left:22px;}"
        "li{margin:4px 0;}\n"
        "    blockquote{margin:10px 0;padding:6px 12px;border-left:3px solid #7c5cff;"
        "background:#f6f7f9;color:#52606d;}\n"
        "    code{padding:1px 4px;background:#f6f7f9;border:1px solid #e4e7ec;"
        "font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;}\n"
        "    pre{margin:10px 0;padding:10px 12px;background:#f6f7f9;"
        "border:1px solid #e4e7ec;overflow-x:auto;}\n"
        "    pre code{padding:0;border:0;background:transparent;}\n"
        "    hr{margin:14px 0;border:0;border-top:1px solid #e4e7ec;}\n"
        "    .md-table-wrap{margin:10px 0;max-width:100%;overflow-x:auto;"
        "border:1px solid #e4e7ec;}\n"
        "    .ai-table{width:100%;border-collapse:collapse;font-size:12px;line-height:1.6;}\n"
        "    .ai-table th,.ai-table td{padding:6px 8px;border-right:1px solid #e4e7ec;"
        "border-bottom:1px solid #e4e7ec;text-align:left;vertical-align:top;"
        "overflow-wrap:anywhere;}\n"
        "    .ai-table th{background:#f6f7f9;font-weight:600;white-space:nowrap;}\n"
        "    .ai-table tr:last-child td{border-bottom:0;}\n"
        "    .ai-table th:last-child,.ai-table td:last-child{border-right:0;}\n"
        "    .md-align-center{text-align:center;} .md-align-right{text-align:right;}\n"
        "    @media print{body{padding:0;background:#fff;}main.doc{max-width:none;border:0;"
        "box-shadow:none;padding:0;}tr{page-break-inside:avoid;}thead{display:table-header-group;}}\n"
        "    @media(max-width:640px){body{padding:0;}main.doc{padding:18px 16px;border:0;}}\n"
        "  </style>\n"
        "</head>\n"
        "<body>\n"
        f'  <main class="doc">{safe_body}</main>\n'
        "</body>\n"
        "</html>\n"
    )


def _dedupe(items: Iterable[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item or "").strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def collect_warnings(result: AnalysisResult, spec: ArtifactSpec | None = None) -> list[str]:
    warnings = list(result.warnings or [])
    if spec and spec.warnings:
        warnings.extend(spec.warnings)
    if result.truncated:
        warnings.append(TRUNCATED_WARNING)
    return _dedupe(warnings)


def _risk_label(risk: str) -> str:
    return {
        "low": "低风险",
        "medium": "中风险",
        "high": "高风险",
        "critical": "严重风险",
    }.get((risk or "").strip().lower(), risk or "未知")


def _format_stats(stats: dict) -> list[str]:
    if not isinstance(stats, dict) or not stats:
        return []
    lines: list[str] = []
    total = stats.get("total")
    if total is not None:
        lines.append(f"- 问题总数：{total}")
    by_level = stats.get("by_level")
    if isinstance(by_level, dict) and by_level:
        lines.append(
            "- 级别分布：严重/高 {crit_high} · 警告 {warn} · 信息 {info}".format(
                crit_high=int(by_level.get("crit", 0) or 0) + int(by_level.get("high", 0) or 0),
                warn=int(by_level.get("warn", 0) or 0),
                info=int(by_level.get("info", 0) or 0),
            )
        )
    by_source = stats.get("by_source")
    if isinstance(by_source, dict) and by_source:
        lines.append(
            "- 来源分布：巡检报告 {patrol} · Zabbix {zabbix}".format(
                patrol=int(by_source.get("patrol", 0) or 0),
                zabbix=int(by_source.get("zabbix", 0) or 0),
            )
        )
    return lines


def build_markdown_document(result: AnalysisResult, spec: ArtifactSpec | None = None) -> str:
    """从 AnalysisResult 确定性生成 Markdown 文档正文。"""
    title = (spec.title if spec and spec.title else result.title) or DEFAULT_TITLE
    body = (result.markdown_report or "").strip() or (result.summary or "").strip()
    if not body:
        raise ArtifactLimitError("没有可生成文件的分析内容")

    warnings = collect_warnings(result, spec)
    lines = [f"# {title}", ""]
    if result.analysis_id:
        lines.append(f"- 分析 ID：{result.analysis_id}")
    structured = result.structured_data if isinstance(result.structured_data, dict) else {}
    risk = structured.get("risk_level") or ""
    if risk:
        lines.append(f"- 风险等级：{_risk_label(str(risk))}（{risk}）")
    if result.scope:
        lines.append(f"- 分析范围：{result.scope}")
    lines.extend(_format_stats(structured.get("stats") or {}))
    lines.append(f"- 生成时间：{result.created_at.strftime('%Y-%m-%d %H:%M:%S')}")
    if warnings:
        lines.extend(["", "> **注意**：" + "；".join(warnings)])
    lines.extend(["", "---", "", body])
    return "\n".join(lines).rstrip() + "\n"


def normalize_format(fmt: str) -> str:
    value = (fmt or "").strip().lower()
    value = {
        "markdown": "md",
        "htm": "html",
        "word": "docx",
        "excel": "xlsx",
    }.get(value, value)
    if value in ALLOWED_FORMATS:
        return value
    raise ArtifactLimitError(f"暂不支持文件格式：{fmt}")


def kind_for_format(fmt: str) -> str:
    return "spreadsheet" if normalize_format(fmt) == "xlsx" else "document"


def normalize_kind(kind: str, fmt: str) -> str:
    """按格式确定 Artifact kind；允许 xlsx 调用方沿用默认 document。"""
    expected = kind_for_format(fmt)
    value = (kind or "").strip().lower()
    if value in ("", expected) or (value == "document" and expected == "spreadsheet"):
        return expected
    raise ArtifactLimitError(f"文件类型与格式不匹配：{kind}/{fmt}")


def default_extension(fmt: str) -> str:
    return normalize_format(fmt)


def mime_for_format(fmt: str) -> str:
    return {
        "md": "text/markdown; charset=utf-8",
        "html": "text/html; charset=utf-8",
        "pdf": "application/pdf",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    }[normalize_format(fmt)]


def default_filename(title: str, fmt: str, created_at) -> str:
    base = (title or DEFAULT_TITLE).strip()
    # 去掉标题里已有的扩展名，避免生成 xxx.md_2026...md
    for ext in (".md", ".markdown", ".html", ".htm", ".pdf", ".docx", ".xlsx"):
        if base.lower().endswith(ext):
            base = base[: -len(ext)].rstrip()
    stamp = created_at.strftime("%Y%m%d_%H%M%S")
    return f"{base or DEFAULT_TITLE}_{stamp}.{default_extension(fmt)}"


@dataclass
class RenderedArtifact:
    format: str
    content: bytes
    preview_body_html: str
    mime: str
    extension: str
    filename: str
    warnings: list[str]
    kind: str = "document"
    preview_json: dict[str, Any] | None = None


def _render_pdf_bytes(html_document: str) -> bytes:
    """WeasyPrint PDF 渲染入口；替换渲染器只需替换本函数实现。"""
    try:
        from weasyprint import HTML
    except Exception as exc:
        raise ArtifactLimitError("PDF 渲染器不可用，请检查 WeasyPrint 依赖与系统字体") from exc
    try:
        return HTML(string=html_document).write_pdf()
    except Exception as exc:
        raise ArtifactLimitError(f"PDF 渲染失败：{exc}") from exc


class _DocxHTMLParser(HTMLParser):
    """把白名单 HTML 片段转换为 DOCX 段落、列表与表格。"""

    def __init__(self, document) -> None:
        super().__init__(convert_charrefs=True)
        self.doc = document
        self._para = None
        self._bold = 0
        self._italic = 0
        self._code = 0
        self._pre = 0
        self._quote = 0
        self._list_stack: list[str] = []
        self._in_table = False
        self._table_rows: list[list[tuple[list[tuple[str, bool, bool, bool]], bool]]] = []
        self._row = None
        self._cell_runs = None
        self._cell_header = False

    def _new_paragraph(self, style: str | None = None):
        if style:
            try:
                return self.doc.add_paragraph(style=style)
            except KeyError:
                pass
        return self.doc.add_paragraph()

    def _ensure_para(self):
        if self._para is None:
            style = "Quote" if self._quote else None
            self._para = self._new_paragraph(style)
        return self._para

    def _append_text(self, text: str, *, bold: bool, italic: bool, code: bool) -> None:
        if self._cell_runs is not None:
            self._cell_runs.append((text, bold, italic, code))
            return
        para = self._ensure_para()
        run = para.add_run(text)
        run.bold = bool(bold)
        run.italic = bool(italic)
        if code:
            run.font.name = "Consolas"

    def _flush_table(self) -> None:
        rows = [row for row in self._table_rows if row]
        if not rows:
            return
        cols = max(len(row) for row in rows)
        table = self.doc.add_table(rows=len(rows), cols=cols)
        table.style = "Table Grid"
        for r_idx, row in enumerate(rows):
            for c_idx, (runs, is_header) in enumerate(row):
                para = table.cell(r_idx, c_idx).paragraphs[0]
                for text, bold, italic, code in runs:
                    run = para.add_run(text)
                    run.bold = bool(bold or is_header)
                    run.italic = bool(italic)
                    if code:
                        run.font.name = "Consolas"

    def handle_starttag(self, tag: str, attrs) -> None:
        name = tag.lower()
        if name in ("h1", "h2", "h3", "h4"):
            self._para = self._new_paragraph(f"Heading {name[1]}")
            return
        if name == "p":
            self._para = None if self._cell_runs is not None else self._new_paragraph(
                "Quote" if self._quote else None
            )
            return
        if name in ("ul", "ol"):
            self._list_stack.append("bullet" if name == "ul" else "number")
            return
        if name == "li":
            depth = min(len(self._list_stack), 3)
            kind = self._list_stack[-1] if self._list_stack else "bullet"
            base = "List Bullet" if kind == "bullet" else "List Number"
            self._para = self._new_paragraph(base if depth <= 1 else f"{base} {depth}")
            return
        if name in ("strong", "b"):
            self._bold += 1
            return
        if name in ("em", "i"):
            self._italic += 1
            return
        if name == "code":
            self._code += 1
            return
        if name == "pre":
            self._pre += 1
            self._para = self.doc.add_paragraph()
            return
        if name == "blockquote":
            self._quote += 1
            return
        if name == "br":
            if self._cell_runs is not None:
                self._cell_runs.append(("\n", False, False, False))
            else:
                self._ensure_para().add_run().add_break()
            return
        if name == "hr":
            self._para = self._new_paragraph()
            self._para.add_run("—" * 20)
            return
        if name == "table":
            self._in_table = True
            self._table_rows = []
            self._row = None
            self._cell_runs = None
            return
        if name == "tr":
            if self._in_table:
                self._row = []
            return
        if name in ("th", "td"):
            if self._in_table:
                self._cell_runs = []
                self._cell_header = name == "th"
            return

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        if name in ("h1", "h2", "h3", "h4", "p", "li"):
            self._para = None
            return
        if name in ("ul", "ol"):
            if self._list_stack:
                self._list_stack.pop()
            return
        if name in ("strong", "b"):
            self._bold = max(0, self._bold - 1)
            return
        if name in ("em", "i"):
            self._italic = max(0, self._italic - 1)
            return
        if name == "code":
            self._code = max(0, self._code - 1)
            return
        if name == "pre":
            self._pre = max(0, self._pre - 1)
            self._para = None
            return
        if name == "blockquote":
            self._quote = max(0, self._quote - 1)
            return
        if name in ("th", "td"):
            if self._in_table and self._row is not None and self._cell_runs is not None:
                self._row.append((self._cell_runs, self._cell_header))
            self._cell_runs = None
            return
        if name == "tr":
            if self._in_table and self._row is not None:
                self._table_rows.append(self._row)
            self._row = None
            return
        if name == "table":
            if self._in_table:
                self._flush_table()
            self._in_table = False
            self._table_rows = []
            self._para = None
            return

    def handle_startendtag(self, tag: str, attrs) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        if self._cell_runs is not None:
            text = data if self._pre else re.sub(r"\s+", " ", data)
            if text.strip():
                self._append_text(
                    text,
                    bold=self._bold > 0,
                    italic=self._italic > 0,
                    code=self._code > 0 or self._pre > 0,
                )
            return
        if self._pre:
            para = self._ensure_para()
            for idx, line in enumerate(data.split("\n")):
                if idx:
                    para.add_run().add_break()
                if line:
                    self._append_text(
                        line, bold=self._bold > 0, italic=self._italic > 0, code=True
                    )
            return
        text = re.sub(r"\s+", " ", data)
        if not text.strip():
            return
        self._append_text(
            text,
            bold=self._bold > 0,
            italic=self._italic > 0,
            code=self._code > 0,
        )


def _render_docx_bytes(title: str, body_html: str) -> bytes:
    try:
        from docx import Document
        from docx.oxml.ns import qn
        from docx.shared import Pt
    except Exception as exc:
        raise ArtifactLimitError("DOCX 渲染器不可用，请检查 python-docx 依赖") from exc
    doc = Document()
    doc.core_properties.title = title or DEFAULT_TITLE
    normal = doc.styles["Normal"]
    normal.font.name = "Microsoft YaHei"
    normal.font.size = Pt(10.5)
    try:
        normal._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    except Exception:
        pass
    for level in range(1, 5):
        try:
            style = doc.styles[f"Heading {level}"]
            style.font.name = "Microsoft YaHei"
            style._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
        except Exception:
            pass
    parser = _DocxHTMLParser(doc)
    parser.feed(body_html or "")
    parser.close()
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _safe_excel_value(value: Any) -> Any:
    """防止 Excel 公式注入：危险前缀一律转为文本，并额外加单引号。"""
    if value is None:
        return ""
    if isinstance(value, (int, float, bool)):
        return value
    text = str(value)
    if text and text.lstrip()[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def _set_excel_cell(ws, row: int, col: int, value: Any):
    cell = ws.cell(row=row, column=col)
    safe = _safe_excel_value(value)
    cell.value = safe
    if isinstance(safe, str):
        cell.data_type = "s"
    return cell


def _sheet_preview(ws) -> dict[str, Any]:
    rows: list[list[str]] = []
    max_row = min(int(ws.max_row or 1), XLSX_PREVIEW_ROWS + 1)
    max_col = min(int(ws.max_column or 1), XLSX_PREVIEW_COLS)
    for row in ws.iter_rows(min_row=1, max_row=max_row, max_col=max_col, values_only=True):
        rows.append(["" if value is None else str(value) for value in row])
    return {
        "name": ws.title,
        "rows": rows,
        "total_rows": int(ws.max_row or 0),
        "total_cols": int(ws.max_column or 0),
    }


def _render_xlsx(
    result: AnalysisResult,
    spec: ArtifactSpec,
    title: str,
    base_warnings: list[str],
) -> tuple[bytes, dict[str, Any], list[str]]:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except Exception as exc:
        raise ArtifactLimitError("XLSX 渲染器不可用，请检查 openpyxl 依赖") from exc

    structured = result.structured_data if isinstance(result.structured_data, dict) else {}
    dataset = (spec.dataset_ref or "selected_problems").strip()
    if dataset not in ("selected_problems", "conversation"):
        raise ArtifactLimitError(f"未知的结构化数据来源：{dataset}")
    problems = structured.get("problems")
    if not isinstance(problems, list) or not problems:
        raise ArtifactLimitError("当前分析结果缺少结构化问题清单，无法生成 Excel")
    max_rows = max(1, int(settings.ARTIFACT_MAX_XLSX_ROWS))
    extra_warnings: list[str] = []
    if len(problems) > max_rows:
        problems = problems[:max_rows]
        extra_warnings.append(f"问题清单超过 {max_rows} 行，仅导出前 {max_rows} 行")
    warnings = _dedupe([*base_warnings, *extra_warnings])

    wb = Workbook()
    wb.properties.title = title or DEFAULT_TITLE
    stats = structured.get("stats") if isinstance(structured.get("stats"), dict) else {}
    risk = str(structured.get("risk_level") or "")
    by_level = stats.get("by_level") if isinstance(stats.get("by_level"), dict) else {}
    by_source = stats.get("by_source") if isinstance(stats.get("by_source"), dict) else {}

    ws_stats = wb.active
    ws_stats.title = "统计概览"
    stats_rows = [
        ["项目", "值"],
        ["分析 ID", result.analysis_id or ""],
        ["分析范围", result.scope or ""],
        ["风险等级", _risk_label(risk)],
        ["问题总数", stats.get("total", len(problems))],
        ["严重/高风险", int(by_level.get("crit", 0) or 0) + int(by_level.get("high", 0) or 0)],
        ["警告", int(by_level.get("warn", 0) or 0)],
        ["信息", int(by_level.get("info", 0) or 0)],
        ["巡检报告", int(by_source.get("patrol", 0) or 0)],
        ["Zabbix", int(by_source.get("zabbix", 0) or 0)],
        ["生成时间", result.created_at.strftime("%Y-%m-%d %H:%M:%S")],
        ["注意", "；".join(warnings)],
    ]
    for r_idx, row in enumerate(stats_rows, start=1):
        for c_idx, value in enumerate(row, start=1):
            _set_excel_cell(ws_stats, r_idx, c_idx, value)

    ws_problems = wb.create_sheet("问题清单")
    problem_rows = [["序号", "来源", "级别", "问题", "影响对象", "数值/次数", "上下文", "发生时间"]]
    exported = 0
    for problem in problems:
        if not isinstance(problem, dict):
            continue
        exported += 1
        source = str(problem.get("source") or "")
        source_label = {"patrol": "巡检报告", "zabbix": "Zabbix"}.get(source, source or "巡检报告")
        problem_rows.append([
            exported,
            source_label,
            problem.get("level_label") or problem.get("level") or "",
            problem.get("title") or "",
            problem.get("hosts") or "",
            problem.get("value") or "",
            problem.get("context") or "",
            problem.get("time") or "",
        ])
    if exported == 0:
        raise ArtifactLimitError("当前分析结果缺少结构化问题清单，无法生成 Excel")
    for r_idx, row in enumerate(problem_rows, start=1):
        for c_idx, value in enumerate(row, start=1):
            _set_excel_cell(ws_problems, r_idx, c_idx, value)

    ws_report = wb.create_sheet("报告摘要")
    report_rows: list[list[Any]] = [["章节", "内容"]]
    if result.summary:
        report_rows.append(["摘要", result.summary])
    report_text = (result.markdown_report or "").strip()
    for idx in range(0, len(report_text), 30000):
        report_rows.append([
            "报告正文" if idx == 0 else "报告正文（续）",
            report_text[idx:idx + 30000],
        ])
    if warnings:
        report_rows.append(["注意", "；".join(warnings)])
    for r_idx, row in enumerate(report_rows, start=1):
        for c_idx, value in enumerate(row, start=1):
            _set_excel_cell(ws_report, r_idx, c_idx, value)

    header_fill = PatternFill("solid", fgColor="EEF2F7")
    widths = {
        "统计概览": [22, 72],
        "问题清单": [7, 12, 10, 42, 28, 24, 36, 20],
        "报告摘要": [18, 100],
    }
    for ws in (ws_stats, ws_problems, ws_report):
        for cell in ws[1]:
            cell.font = Font(bold=True)
            cell.fill = header_fill
        for row in ws.iter_rows():
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=True)
        for idx, width in enumerate(widths.get(ws.title, []), start=1):
            ws.column_dimensions[get_column_letter(idx)].width = width
        ws.freeze_panes = "A2"
    ws_problems.auto_filter.ref = ws_problems.dimensions

    preview_json = {
        "sheets": [
            _sheet_preview(ws_stats),
            _sheet_preview(ws_problems),
            _sheet_preview(ws_report),
        ]
    }
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), preview_json, warnings


def build_xlsx_preview_document(title: str, preview_json: dict[str, Any] | None) -> str:
    """把持久化的 XLSX 前 N 行结构渲染为安全 HTML 表格预览。"""
    preview = preview_json if isinstance(preview_json, dict) else {}
    sheets = preview.get("sheets") if isinstance(preview.get("sheets"), list) else []
    parts: list[str] = []
    for sheet in sheets:
        if not isinstance(sheet, dict):
            continue
        name = str(sheet.get("name") or "Sheet")
        rows = sheet.get("rows") if isinstance(sheet.get("rows"), list) else []
        parts.append(f"<h2>{html.escape(name)}</h2>")
        if not rows:
            parts.append("<p>（无数据）</p>")
            continue
        parts.append('<div class="md-table-wrap"><table class="ai-table"><tbody>')
        for r_idx, row in enumerate(rows):
            cells = row if isinstance(row, list) else [row]
            tag = "th" if r_idx == 0 else "td"
            parts.append(
                "<tr>"
                + "".join(f"<{tag}>{html.escape(str(cell))}</{tag}>" for cell in cells)
                + "</tr>"
            )
        parts.append("</tbody></table></div>")
        total_rows = int(sheet.get("total_rows") or 0)
        shown = max(0, len(rows) - 1)
        if total_rows > shown + 1:
            parts.append(f"<p>仅预览前 {shown} 行，完整内容请下载文件查看。</p>")
    if not parts:
        parts.append("<p>（暂无表格预览）</p>")
    return build_html_document(title, "".join(parts))


def build_download_only_document(title: str, filename: str, fmt: str) -> str:
    label = {"pdf": "PDF", "docx": "Word"}.get((fmt or "").lower(), (fmt or "文件").upper())
    body = (
        f"<h1>{html.escape(title or DEFAULT_TITLE, quote=False)}</h1>"
        f"<p>该文件为 {html.escape(label)} 格式，当前以下载查看为主，不在线渲染内容。</p>"
        f"<p>文件名：{html.escape(filename or '', quote=False)}</p>"
    )
    return build_html_document(title, body)


def render_artifact(result: AnalysisResult, spec: ArtifactSpec) -> RenderedArtifact:
    """渲染单个 Artifact；支持文档 md/html/pdf/docx 与表格 xlsx。"""
    fmt = normalize_format(spec.format)
    kind = normalize_kind(spec.kind, fmt)
    if spec.source_ref not in ("summary_report", "last_answer", "selected_problems", "conversation"):
        raise ArtifactLimitError(f"未知的内容来源：{spec.source_ref}")
    title = (spec.title or result.title or DEFAULT_TITLE).strip() or DEFAULT_TITLE
    warnings = collect_warnings(result, spec)
    if fmt == "xlsx":
        content, preview_json, xlsx_warnings = _render_xlsx(result, spec, title, warnings)
        return RenderedArtifact(
            format=fmt,
            content=content,
            preview_body_html="",
            mime=mime_for_format(fmt),
            extension=default_extension(fmt),
            filename=(spec.filename or default_filename(title, fmt, result.created_at)).strip(),
            warnings=xlsx_warnings,
            kind=kind,
            preview_json=preview_json,
        )

    markdown = build_markdown_document(result, spec)
    body_html = _markdown_to_safe_fragment(markdown)
    if fmt == "md":
        content = markdown.encode("utf-8")
        preview_json = {"body_html": body_html}
        preview_body_html = body_html
    elif fmt == "html":
        content = build_html_document(title, body_html).encode("utf-8")
        preview_json = {"body_html": body_html}
        preview_body_html = body_html
    elif fmt == "pdf":
        content = _render_pdf_bytes(build_html_document(title, body_html))
        preview_json = {"download_only": True, "format": fmt}
        preview_body_html = ""
    else:  # docx
        content = _render_docx_bytes(title, body_html)
        preview_json = {"download_only": True, "format": fmt}
        preview_body_html = ""
    return RenderedArtifact(
        format=fmt,
        content=content,
        preview_body_html=preview_body_html,
        mime=mime_for_format(fmt),
        extension=default_extension(fmt),
        filename=(spec.filename or default_filename(title, fmt, result.created_at)).strip(),
        warnings=warnings,
        kind=kind,
        preview_json=preview_json,
    )


def build_analysis_result(
    *,
    analysis_id: str,
    markdown_report: str,
    summary: str = "",
    scope: str = "",
    risk_level: str = "",
    stats: dict | None = None,
    problems: list | None = None,
    truncated: bool = False,
    finish_reason: str = "",
    warnings: list[str] | None = None,
    title: str = DEFAULT_TITLE,
    created_at: datetime | None = None,
) -> AnalysisResult:
    return AnalysisResult(
        analysis_id=analysis_id or "",
        markdown_report=markdown_report or "",
        structured_data={
            "stats": stats or {},
            "problems": problems or [],
            "risk_level": risk_level or "",
        },
        truncated=bool(truncated),
        finish_reason=finish_reason or "",
        warnings=list(warnings or []),
        summary=summary or "",
        scope=scope or "",
        title=title or DEFAULT_TITLE,
        created_at=created_at or datetime.now(),
    )


def analysis_result_from_context(
    context: dict,
    *,
    analysis_id: str = "",
    last_answer: str = "",
    source_ref: str = "summary_report",
) -> AnalysisResult:
    """从追问上下文重建 AnalysisResult；不依赖模型输出。"""
    if not isinstance(context, dict):
        raise ValueError("初步分析上下文格式无效")
    report = (context.get("report_markdown") or context.get("markdown_report") or "").strip()
    summary = (context.get("summary") or "").strip()
    if source_ref == "last_answer" and (last_answer or "").strip():
        report = (last_answer or "").strip()
    if not report:
        report = summary
    if not report:
        raise ValueError("当前分析结果缺少可生成文件的报告内容")
    structured = context.get("structured_data") if isinstance(context.get("structured_data"), dict) else {}
    stats = context.get("stats") or structured.get("stats") or {}
    risk = context.get("risk_level") or structured.get("risk_level") or ""
    problems = context.get("problems") or structured.get("problems") or []
    warnings = context.get("warnings") if isinstance(context.get("warnings"), list) else []
    title = "追问回答" if source_ref == "last_answer" else DEFAULT_TITLE
    return build_analysis_result(
        analysis_id=(context.get("analysis_id") or analysis_id or "").strip(),
        markdown_report=report,
        summary=summary,
        scope=(context.get("scope") or "").strip(),
        risk_level=str(risk or ""),
        stats=stats if isinstance(stats, dict) else {},
        problems=problems if isinstance(problems, list) else [],
        truncated=bool(context.get("truncated")),
        finish_reason=str(context.get("finish_reason") or ""),
        warnings=[str(w) for w in warnings if str(w).strip()],
        title=title,
    )


_ACTION_RE = re.compile(
    r"(生成|导出|输出|保存|制作|提供|给我|下载|转成|转换成|转为|做成|"
    r"generate|export|save|create|output|download|convert)",
    re.I,
)
_FORMAT_MD_RE = re.compile(r"(markdown|\.md\b|(?<![A-Za-z0-9])md(?![A-Za-z0-9]))", re.I)
_FORMAT_HTML_RE = re.compile(r"(html|\.html?\b|htm\b|网页|web\s*page)", re.I)
_NEGATIVE_RE = re.compile(r"(不要|不用|无需|别|不需要).{0,8}(生成|导出|输出|保存|制作|下载|文件)", re.I)
_HOWTO_RE = re.compile(r"^(如何|怎么|怎样|为什么|what|how)\b", re.I)


_FORMAT_PDF_RE = re.compile(r"(pdf\b|\.pdf\b)", re.I)
_FORMAT_DOCX_RE = re.compile(r"(docx\b|(?<![A-Za-z])word(?![A-Za-z])|\.docx\b)", re.I)
_FORMAT_XLSX_RE = re.compile(r"(xlsx\b|(?<![A-Za-z])excel(?![A-Za-z])|\.xlsx\b|电子表格)", re.I)


def detect_artifact_request(question: str) -> list[str]:
    """识别追问中的简单文件生成请求，返回需要生成的格式列表。

    仅处理明确请求（生成/导出/下载 + 格式或文件），不处理解释类问题；
    阶段四仍不引入完整 ReAct，识别成功后由后端确定性渲染。
    """
    q = (question or "").strip()
    if not q or len(q) > 500:
        return []
    if _NEGATIVE_RE.search(q):
        return []
    if _HOWTO_RE.search(q) or re.search(r"(如何|怎么|怎样)(生成|导出|输出|制作|保存)", q):
        return []
    if not _ACTION_RE.search(q):
        return []
    formats: list[str] = []
    if _FORMAT_MD_RE.search(q):
        formats.append("md")
    if _FORMAT_HTML_RE.search(q):
        formats.append("html")
    if _FORMAT_PDF_RE.search(q):
        formats.append("pdf")
    if _FORMAT_DOCX_RE.search(q):
        formats.append("docx")
    if _FORMAT_XLSX_RE.search(q):
        formats.append("xlsx")
    if formats:
        return formats
    # 泛化“生成文件/导出报告”默认给 Markdown；其他格式必须显式指定
    if re.search(r"(文件|文档|报告|file|document|report)", q, re.I):
        return ["md"]
    return []


def wants_last_answer(question: str) -> bool:
    """判断用户是否要求把“刚才的回答”而不是初步报告生成文件。"""
    q = (question or "")
    return bool(re.search(r"(刚才|上一条|上一轮|你刚才|最近).{0,8}(回答|回复|分析)", q)
                or re.search(r"(回答|回复).{0,6}(生成|导出|保存|转成)", q))
