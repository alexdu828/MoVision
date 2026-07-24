"""AI 智能分析服务 — 调用 OpenAI 兼容 API

分析编排与纯逻辑（prompt 构造 / markdown 转换 / 建议解析）保留在本类；
具体 LLM HTTP 调用下沉到 ``services/ai/provider.OpenAICompatibleProvider``。
运行状态仅保留实例级 ``self._last_status``（无模块级全局态）。
"""

import json
import logging
import time
from datetime import datetime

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

    def _markdown_to_html(self, md: str) -> str:
        """简单 Markdown → HTML 转换"""
        lines = md.split('\n')
        html_lines = []
        in_list = False

        for line in lines:
            line = line.strip()
            if not line:
                if in_list:
                    html_lines.append('</ul>')
                    in_list = False
                continue

            # Headers
            if line.startswith('### '):
                if in_list:
                    html_lines.append('</ul>')
                    in_list = False
                html_lines.append(f'<h4>{self._e(line[4:])}</h4>')
            elif line.startswith('## '):
                if in_list:
                    html_lines.append('</ul>')
                    in_list = False
                html_lines.append(f'<h3>{self._e(line[3:])}</h3>')
            # List items
            elif line.startswith('- ') or line.startswith('* '):
                if not in_list:
                    html_lines.append('<ul class="ai-list">')
                    in_list = True
                html_lines.append(f'<li>{self._e(line[2:])}</li>')
            # Bold
            elif '**' in line:
                line = line.replace('**', '<strong>', 1)
                line = line.replace('**', '</strong>', 1)
                html_lines.append(f'<p>{self._e(line)}</p>')
            else:
                if in_list:
                    html_lines.append('</ul>')
                    in_list = False
                html_lines.append(f'<p>{self._e(line)}</p>')

        if in_list:
            html_lines.append('</ul>')

        return '\n'.join(html_lines)

    def _e(self, text: str) -> str:
        """Escape HTML"""
        return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')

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
