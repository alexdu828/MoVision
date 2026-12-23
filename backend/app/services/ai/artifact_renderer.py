"""Artifact 确定性渲染器（阶段三：Markdown / HTML）。

模型只提供 Markdown 正文；这里负责：
- 从 ``AnalysisResult`` 生成统一的 Markdown 文档（含元数据与截断警告）；
- Markdown → HTML 后经过严格白名单消毒，绝不直接信任模型 HTML；
- 生成固定模板的独立 HTML 文档（无脚本、无外部资源）；
- 识别追问中的简单文件生成请求，供路由走确定性生成路径。
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
from typing import Iterable

from app.services.ai_analyzer import AIAnalyzer
from app.services.ai.artifact_types import AnalysisResult, ArtifactSpec, ArtifactLimitError

TRUNCATED_WARNING = "源报告因模型输出上限被截断，文件内容可能不完整"
ALLOWED_FORMATS = ("md", "html")
DEFAULT_TITLE = "深度根因分析报告"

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
        "    body{margin:0;padding:28px;background:#f6f7f9;color:#1f2933;"
        "font:14px/1.75 -apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC',"
        "'Microsoft YaHei',sans-serif;}\n"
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
    if value in ("md", "markdown"):
        return "md"
    if value in ("html", "htm"):
        return "html"
    raise ArtifactLimitError(f"阶段三暂不支持文件格式：{fmt}")


def default_extension(fmt: str) -> str:
    return normalize_format(fmt)


def mime_for_format(fmt: str) -> str:
    return {
        "md": "text/markdown; charset=utf-8",
        "html": "text/html; charset=utf-8",
    }[normalize_format(fmt)]


def default_filename(title: str, fmt: str, created_at) -> str:
    base = (title or DEFAULT_TITLE).strip()
    # 去掉标题里已有的扩展名，避免生成 xxx.md_2026...md
    for ext in (".md", ".markdown", ".html", ".htm"):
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


def render_artifact(result: AnalysisResult, spec: ArtifactSpec) -> RenderedArtifact:
    """渲染单个 Artifact；阶段三仅支持 document 的 md/html。"""
    if spec.kind != "document":
        raise ArtifactLimitError(f"阶段三暂不支持文件类型：{spec.kind}")
    fmt = normalize_format(spec.format)
    if spec.source_ref not in ("summary_report", "last_answer", "selected_problems", "conversation"):
        raise ArtifactLimitError(f"未知的内容来源：{spec.source_ref}")
    markdown = build_markdown_document(result, spec)
    warnings = collect_warnings(result, spec)
    title = (spec.title or result.title or DEFAULT_TITLE).strip() or DEFAULT_TITLE
    body_html = _markdown_to_safe_fragment(markdown)
    if fmt == "md":
        content = markdown.encode("utf-8")
    else:
        content = build_html_document(title, body_html).encode("utf-8")
    return RenderedArtifact(
        format=fmt,
        content=content,
        preview_body_html=body_html,
        mime=mime_for_format(fmt),
        extension=default_extension(fmt),
        filename=(spec.filename or default_filename(title, fmt, result.created_at)).strip(),
        warnings=warnings,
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


def detect_artifact_request(question: str) -> list[str]:
    """识别追问中的简单文件生成请求，返回需要生成的格式列表。

    仅处理明确请求（生成/导出/下载 + 格式或文件），不处理解释类问题；
    阶段三不引入完整 ReAct，识别成功后由后端确定性渲染。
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
    wants_md = bool(_FORMAT_MD_RE.search(q))
    wants_html = bool(_FORMAT_HTML_RE.search(q))
    if wants_md and wants_html:
        return ["md", "html"]
    if wants_html:
        return ["html"]
    if wants_md:
        return ["md"]
    # 泛化“生成文件/导出报告”默认给 Markdown；HTML 必须显式指定
    if re.search(r"(文件|文档|报告|file|document|report)", q, re.I):
        return ["md"]
    return []


def wants_last_answer(question: str) -> bool:
    """判断用户是否要求把“刚才的回答”而不是初步报告生成文件。"""
    q = (question or "")
    return bool(re.search(r"(刚才|上一条|上一轮|你刚才|最近).{0,8}(回答|回复|分析)", q)
                or re.search(r"(回答|回复).{0,6}(生成|导出|保存|转成)", q))
