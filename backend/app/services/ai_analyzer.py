"""AI 智能分析服务 — 调用 OpenAI 兼容 API

分析编排与纯逻辑（prompt 构造 / markdown 转换 / 建议解析）保留在本类；
具体 LLM HTTP 调用下沉到 ``services/ai/provider.OpenAICompatibleProvider``。
运行状态仅保留实例级 ``self._last_status``（无模块级全局态）。
"""

import json
import logging
import time
from datetime import datetime

import html
import re

from app.services.ai.provider import OpenAICompatibleProvider

logger = logging.getLogger(__name__)

# 实例级默认状态模板（不可变，_record_status 每次整体替换）
_DEFAULT_STATUS: dict = {
    "ok": None,
    "error": "",
    "elapsed": 0.0,
    "mode": "",
    "at": None,
}


class AIAnalyzer:
    """基于 LLM 的巡检数据分析

    支持 OpenAI 兼容 API（OpenAI / DeepSeek / Qwen / 本地模型）。
    具体网络调用委托给 ``AIProvider`` 实现，本类聚焦 prompt 构造与结果解析。

    temperature / max_tokens / timeout / prompt_overview / prompt_suggestion
    均为可选入参，缺失时回退到代码内置默认值，保证旧调用方向后兼容。
    """

    # 内置默认提示词（与后端 DEFAULT_SETTINGS 保持一致，作为兜底）
    DEFAULT_PROMPT_OVERVIEW = (
        "你是一名资深的IT运维专家。根据巡检数据生成简洁、准确的分析报告和可操作的优化建议。"
        "使用中文回复，语言精炼，不用客套话。返回 Markdown 格式。"
    )
    DEFAULT_PROMPT_SUGGESTION = (
        "你是一名资深IT运维专家。我将给出若干巡检问题，请为每一个问题生成一条"
        "精炼、可操作的处理建议（中文，不超过30字）。"
        "你必须且只能返回一个 JSON 数组，不要任何额外说明文字。"
        '格式严格为：[{"id": 问题序号, "suggestion": "建议内容"}]'
    )

    def __init__(
        self,
        api_url: str,
        api_key: str,
        model: str,
        temperature: float = 0.3,
        max_tokens: int = 1500,
        timeout: int = 60,
        prompt_overview: str = "",
        prompt_suggestion: str = "",
    ):
        # 兼容旧调用方可能读取 analyzer.api_url（provider 内部也会自行 rstrip）
        self.api_url = api_url.rstrip("/") + "/chat/completions"
        self.api_key = api_key
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.prompt_overview = prompt_overview or self.DEFAULT_PROMPT_OVERVIEW
        self.prompt_suggestion = prompt_suggestion or self.DEFAULT_PROMPT_SUGGESTION
        # 具体 LLM 调用委托给 provider（默认 OpenAI 兼容实现）
        self._provider = OpenAICompatibleProvider(api_url, api_key, model, timeout=timeout)
        # 仅实例级运行状态，无模块级全局态
        self._last_status = dict(_DEFAULT_STATUS)

    def _record_status(self, ok: bool, mode: str, error: str = "", elapsed: float = 0.0) -> None:
        """记录本次调用状态到实例属性（内存态，不落库；无模块级全局态）。"""
        self._last_status = {
            "ok": ok,
            "error": error,
            "elapsed": round(elapsed, 2),
            "mode": mode,
            "at": datetime.now().isoformat(timespec="seconds"),
        }

    def last_status(self) -> dict:
        """返回最近一次调用的状态（内存态，不落库）。"""
        return dict(self._last_status)

    async def analyze(self, task_summary: dict, alerts: list[dict], host_metrics: list[dict]) -> str:
        """分析巡检数据，返回 HTML 格式（Markdown 简单转换）的智能分析报告。"""
        prompt = self._build_prompt(task_summary, alerts, host_metrics)
        messages = [
            {"role": "system", "content": self.prompt_overview},
            {"role": "user", "content": prompt},
        ]
        start = time.monotonic()
        try:
            content = await self._provider.chat_completion(
                messages,
                temperature=self.temperature,
                max_tokens=self.max_tokens,
            )
            self._record_status(True, "overview", elapsed=time.monotonic() - start)
            # 转成 HTML（简单替换 Markdown 标记）
            return self._markdown_to_html(content)
        except Exception as e:
            logger.error(f"AI 分析失败: {e}")
            self._record_status(False, "overview", error=str(e), elapsed=time.monotonic() - start)
            # 降级：返回兜底 HTML，避免拖垮调用方主流程（如 AI 连接测试 / 报告预览）
            return self._markdown_to_html("⚠️ AI 分析暂不可用，请检查 AI 配置或稍后重试。")

    def _build_prompt(self, task_summary: dict, alerts: list[dict], host_metrics: list[dict]) -> str:
        """构建分析 Prompt"""
        hosts_n = task_summary.get("total_hosts", 0)
        total = task_summary.get("total_checks", 0)
        healthy = task_summary.get("healthy", 0)
        warning = task_summary.get("warning", 0)
        error = task_summary.get("error", 0)
        critical = task_summary.get("critical", 0)
        score = task_summary.get("overall_score", 0)

        prompt = f"## 巡检概况\n\n"
        prompt += f"- 覆盖主机：{hosts_n} 台\n"
        prompt += f"- 检查指标：{total} 项\n"
        prompt += f"- 健康：{healthy} | 告警：{warning} | 错误：{error} | 严重：{critical}\n"
        prompt += f"- 综合评分：{score}/100\n\n"

        if alerts:
            prompt += "## 异常告警\n\n"
            for a in alerts[:10]:
                if isinstance(a, str):
                    prompt += f"- {a}\n"
                else:
                    severity = a.get("severity", "")
                    prompt += f"- [{severity}] {a.get('host_name', '')} — {a.get('check_name', a.get('name', ''))}：{a.get('current_value', '')}{a.get('unit', '')}\n"

        if host_metrics:
            prompt += "\n## 主机指标概览（TOP 5）\n\n"
            for hm in host_metrics[:5]:
                prompt += f"- {hm.get('host_name', '')}：{hm.get('metrics_summary', '')}\n"

        prompt += "\n请你根据以上数据，生成简洁的分析报告，包含：数据总结、风险评估、3条可操作的优化建议。用中文，精炼，不超过500字。"

        return prompt

    # 允许 LLM 直接输出的安全 HTML 标签（其余标签一律转义，防 XSS）
    _ALLOWED_TAGS = {
        "p", "br", "strong", "em", "b", "i", "code", "pre",
        "ul", "ol", "li", "blockquote", "h3", "h4", "span",
    }
    _TAG_RE = re.compile(r'(</?[\w-]+(?:\s+[^>]*)?>)')

    def _sanitize_tag(self, tag: str) -> str:
        """白名单标签保留（仅 class 属性），其余转义。"""
        m = re.match(r'</?([\w-]+)', tag)
        name = m.group(1).lower() if m else ""
        if name not in self._ALLOWED_TAGS:
            return html.escape(tag, quote=False)
        cls = ""
        cm = re.search(r'class="([^"]*)"', tag)
        if cm:
            cls = cm.group(1)
        if tag.startswith("</"):
            return "</" + name + ">"
        if cls:
            return '<' + name + ' class="' + cls + '">'
        return '<' + name + '>'

    def _render_inline(self, text: str) -> str:
        """文本节点：转义后做行内 Markdown，并把 LLM 写的白名单 HTML 标签还原。"""
        parts = self._TAG_RE.split(text)
        out = []
        for idx, part in enumerate(parts):
            if idx % 2 == 1:  # 标签
                out.append(self._sanitize_tag(part))
            else:  # 纯文本：先转义，再 **加粗** / *斜体* / `代码`
                esc = html.escape(part, quote=False)
                esc = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', esc)
                esc = re.sub(r'(?<!\*)\*(?!\*)(.+?)\*(?!\*)', r'<em>\1</em>', esc)
                esc = re.sub(r'`(.+?)`', r'<code>\1</code>', esc)
                out.append(esc)
        return "".join(out)

    def _markdown_to_html(self, md: str) -> str:
        """Markdown（含 LLM 直接输出的安全 HTML 标签）→ 报告用 HTML。

        设计：标题统一映射为 <h3>（外层 section 已是 h2，内部小节用 h3 以匹配
        报告 .ai-content h3 蓝色样式）；列表映射为 <ul class="ai-list">；
        行内 **加粗** 与 LLM 直接写的 <strong> 均渲染为加粗，文本做 HTML 转义。
        """
        if not md:
            return ""
        lines = [ln.rstrip() for ln in md.strip().split("\n")]
        out = []
        list_type = None
        i, n = 0, len(lines)
        while i < n:
            raw = lines[i]
            stripped = raw.strip()
            # 代码块
            if stripped.startswith("```"):
                buf = []
                i += 1
                while i < n and not lines[i].strip().startswith("```"):
                    buf.append(lines[i])
                    i += 1
                i += 1  # 跳过结束 ```
                code_html = html.escape("\n".join(buf), quote=False)
                out.append(f'<pre><code>{code_html}</code></pre>')
                list_type = None
                continue
            # 标题 # ~ #### -> h3
            hm = re.match(r'^(#{1,4})\s+(.*)$', raw)
            if hm:
                if list_type:
                    out.append(f"</{list_type}>"); list_type = None
                out.append(f"<h3>{self._render_inline(hm.group(2))}</h3>")
                i += 1
                continue
            # 引用
            if stripped.startswith(">"):
                if list_type:
                    out.append(f"</{list_type}>"); list_type = None
                out.append(f"<blockquote>{self._render_inline(stripped[1:].strip())}</blockquote>")
                i += 1
                continue
            # 无序列表 - / *
            um = re.match(r'^[-*]\s+(.*)$', raw)
            if um:
                if list_type != "ul":
                    if list_type:
                        out.append(f"</{list_type}>")
                    out.append('<ul class="ai-list">')
                    list_type = "ul"
                out.append(f"<li>{self._render_inline(um.group(1))}</li>")
                i += 1
                continue
            # 有序列表 1.
            om = re.match(r'^\d+\.\s+(.*)$', raw)
            if om:
                if list_type != "ol":
                    if list_type:
                        out.append(f"</{list_type}>")
                    out.append('<ol class="ai-list">')
                    list_type = "ol"
                out.append(f"<li>{self._render_inline(om.group(1))}</li>")
                i += 1
                continue
            # 空行
            if stripped == "":
                list_type = None
                i += 1
                continue
            # 普通段落（合并连续非空、非块级行）
            para = [raw]
            i += 1
            while (i < n and lines[i].strip() != ""
                   and not lines[i].lstrip().startswith(("#", "-", "*", ">", "```"))
                   and not re.match(r'^\d+\.\s', lines[i])):
                para.append(lines[i].rstrip())
                i += 1
            out.append(f"<p>{self._render_inline(' '.join(para))}</p>")
            list_type = None
        if list_type:
            out.append(f"</{list_type}>")
        return "\n".join(out)

    def _e(self, text: str) -> str:
        """HTML 转义（保留以兼容潜在调用）。"""
        return html.escape(text, quote=False)

    async def analyze_suggestions(self, problems):
        """为一组巡检问题生成结构化处理建议。

        强制模型返回 JSON 数组，并对解析失败做多策略兜底，
        保证返回与输入等长的列表（按 id 归位）。
        """
        if not problems:
            return []
        items = []
        for p in problems:
            items.append(
                f"{p['id']}. [{p.get('severity', '')}] {p.get('host_name', '')} "
                f"— {p.get('check_name', '')}: {p.get('current_value', '')}{p.get('unit', '')}"
            )
        user = "请为以下问题生成建议：\n" + "\n".join(items)

        messages = [
            {"role": "system", "content": self.prompt_suggestion},
            {"role": "user", "content": user},
        ]
        start = time.monotonic()
        try:
            content = await self._provider.chat_completion(
                messages,
                temperature=self.temperature,
                max_tokens=self.max_tokens,
                response_format={"type": "json_object"},
            )
        except Exception as e:
            logger.error(f"AI suggestions request failed: {e}")
            self._record_status(False, "suggestion", error=str(e), elapsed=time.monotonic() - start)
            return [{"id": p["id"], "suggestion": "AI 分析暂不可用，请在 Zabbix 中人工排查"} for p in problems]

        parsed = self._parse_suggestions(content, problems)
        result = self._normalize_suggestions(parsed, problems)
        self._record_status(True, "suggestion", elapsed=time.monotonic() - start)
        return result

    def _parse_suggestions(self, content, problems):
        """多策略解析 AI 返回。"""
        content = (content or "").strip()
        try:
            data = json.loads(content)
            if isinstance(data, list):
                return data
            if isinstance(data, dict) and "suggestions" in data:
                return data["suggestions"]
        except Exception:
            pass
        m = re.search(r"\[.*\]", content, re.DOTALL)
        if m:
            try:
                return json.loads(m.group())
            except Exception:
                pass
        out = []
        for line in content.splitlines():
            line = line.strip()
            if not line:
                continue
            mm = re.match(r"^\D*(\d+)\D*\.?\s*(.*)$", line)
            if mm:
                out.append({"id": int(mm.group(1)), "suggestion": mm.group(2).strip()})
        return out

    def _normalize_suggestions(self, parsed, problems):
        """将解析结果按 id 归位，缺失项给兜底建议。"""
        by_id = {}
        for item in parsed:
            try:
                by_id[int(item.get("id"))] = str(item.get("suggestion", "")).strip()
            except Exception:
                continue
        result = []
        for p in problems:
            pid = p["id"]
            sug = by_id.get(pid) or "请在 Zabbix 中查看该项详情并人工排查"
            result.append({"id": pid, "suggestion": sug[:80]})
        return result
