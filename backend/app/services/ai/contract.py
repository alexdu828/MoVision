"""AI 一句话建议 — 统一契约（面板按需 / 报告落库 共用）。

解决历史「两套话术」问题：此前面板走 ``AIAnalyzer.analyze_suggestions``
（JSON 数组 prompt、截断 80），报告落库走 ``BriefSuggestionGenerator``
（单条 prompt、截断 60），prompt 与截断长度均不一致，导致同一类问题的
AI 建议口径不同。

本模块把「级别归一 / 输入归一 / prompt 构造 / 截断长度」收敛到唯一来源，
面板（``reports.py`` 的 ``ai-analyze`` 端点）与报告（``tasks.py`` 的
``BriefSuggestionGenerator``）都 import 这里，保证输出一致。
"""

import json
import re
from typing import Optional

# 单一截断长度：原面板 80 / 报告 60 不一致，统一为 80。
# （与 report_service.py 读取侧 P0-1 去截断后的全量展示保持一致）
MAX_SUGGESTION_LEN: int = 80

# 级别 → 中文 label 归一表。
# - 报告侧传入 enum.value（warning/error/critical/...）
# - 面板侧传入 Zabbix 标签（未分类/信息/警告/一般严重/严重/灾难）
# 两者归一为同一中文表述，使 prompt 中【级别】口径一致。
SEVERITY_LABELS = {
    "healthy": "健康",
    "warning": "告警",
    "error": "错误",
    "critical": "严重",
    "unknown": "未知",
    # 面板 Zabbix 标签原样兜底映射
    "未分类": "未分类",
    "信息": "信息",
    "警告": "告警",
    "一般严重": "严重",
    "灾难": "严重",
}


def normalize_severity(raw: Optional[str]) -> str:
    """把任意形态的级别（enum.value / 中文标签）归一为统一中文 label。"""
    if raw is None:
        return "未知"
    s = str(raw).strip()
    if not s:
        return "未知"
    return SEVERITY_LABELS.get(s, s)


def normalize_suggestion_problem(raw: dict) -> dict:
    """把两种输入形态统一为契约字段，供 prompt 构造消费。

    - 面板态（Zabbix 当前问题，聚合后）：
      ``{name, severity_label, hosts:[{name/host}], count}``
    - 报告态（巡检结果）：
      ``{id, severity(enum.value), host_name, check_name, current_value, unit}``
    """
    pid = raw.get("id") or raw.get("eventid") or 1
    sev = normalize_severity(raw.get("severity") or raw.get("severity_label"))

    # 面板态：hosts 可能含多台主机（聚合后），全部取出并去重拼接
    host_name = raw.get("host_name")
    if not host_name:
        names: list[str] = []
        for h in (raw.get("hosts") or []):
            if isinstance(h, dict):
                n = h.get("name") or h.get("host")
                if n and n not in names:
                    names.append(n)
        host_name = "、".join(names) if names else None

    check_name = raw.get("check_name") or raw.get("name") or "巡检问题"
    current_value = raw.get("current_value", "")
    unit = raw.get("unit", "")
    count = raw.get("count") or 1

    return {
        "id": pid,
        "severity": sev,
        "host_name": host_name or "未知主机",
        "check_name": check_name,
        "current_value": current_value,
        "unit": unit,
        "count": count,
    }


def build_suggestion_messages(problem: dict):
    """返回 (system_prompt, user_prompt)，面板与报告共用同一模板。

    P2 升级：要求模型只返回一个 JSON 对象（结构化建议卡片），
    禁止解释文字 / Markdown 代码块 / 多余符号。
    """
    sev = problem.get("severity") or "未知"
    host = problem.get("host_name") or "未知主机"
    check = problem.get("check_name") or "巡检问题"
    value = f"{problem.get('current_value', '')}{problem.get('unit', '')}"
    # value 为空（面板态不传当前值）时省略「当前值」片段，避免「当前值 ，」断句
    value_clause = f"当前值 {value}、" if value else ""
    system_prompt = (
        "你是一名资深 IT 运维专家。针对单条巡检告警，必须只返回一个 JSON 对象，"
        "禁止任何解释文字、禁止 Markdown 代码块、禁止多余符号。"
        "结构：{\"summary\":\"一句话处置结论(中文,≤80字,可操作)\","
        "\"risk_level\":\"low|medium|high|critical\","
        "\"key_findings\":[\"关键发现\"],\"recommendations\":[\"处置建议\"]}。"
        "仅输出 JSON 本身。"
    )
    count = problem.get("count") or 1
    if count and count > 1:
        user_prompt = (
            f"【{sev}】主机 {host} 的「{check}」{value_clause}"
            f"该告警同时影响 {count} 台主机（聚合分析），请给出上述结构的分析。"
        )
    else:
        user_prompt = f"【{sev}】主机 {host} 的「{check}」{value_clause}请给出上述结构的分析。"
    return system_prompt, user_prompt


# ─── 问题清单整体汇总（故障分析「查看汇总」）─────────────────────────

SUMMARY_LEVEL_LABELS = {
    "crit": "严重/高风险",
    "high": "错误/较高",
    "warn": "警告",
    "info": "信息",
}
SUMMARY_SOURCE_LABELS = {
    "patrol": "巡检报告",
    "zabbix": "Zabbix 活跃告警",
}
MAX_SUMMARY_PROBLEMS = 200


def _clip_text(value, limit: int) -> str:
    """压缩空白并截断，避免模型输入被超长字段/控制字符污染。"""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


def normalize_summary_problem(raw: dict) -> dict:
    """把前端问题清单行归一为整体分析输入（兼容巡检问题与 Zabbix 聚合问题）。"""
    source = _clip_text(raw.get("source"), 20).lower()
    if source not in SUMMARY_SOURCE_LABELS:
        source = "zabbix" if source == "zabbix" else "patrol"
    level = _clip_text(raw.get("level"), 20).lower()
    if level not in SUMMARY_LEVEL_LABELS:
        level = "info"
    return {
        "source": source,
        "title": _clip_text(raw.get("title"), 140),
        "level": level,
        "level_label": _clip_text(raw.get("level_label"), 20) or SUMMARY_LEVEL_LABELS[level],
        "hosts": _clip_text(raw.get("hosts"), 140),
        "value": _clip_text(raw.get("value"), 100),
        "context": _clip_text(raw.get("context"), 140),
        "time": _clip_text(raw.get("time"), 40),
    }


def summarize_problem_stats(problems: list[dict]) -> dict:
    """汇总统计：给前端展示分析范围，也作为模型判断影响面的依据。"""
    by_level = {k: 0 for k in SUMMARY_LEVEL_LABELS}
    by_source = {k: 0 for k in SUMMARY_SOURCE_LABELS}
    for p in problems:
        level = p.get("level") or "info"
        source = p.get("source") or "patrol"
        by_level[level] = by_level.get(level, 0) + 1
        by_source[source] = by_source.get(source, 0) + 1
    return {"total": len(problems), "by_level": by_level, "by_source": by_source}


def build_summary_messages(problems: list[dict], stats: dict):
    """构造「整体分析」prompt：要求归并共性问题，而不是逐条复述清单。"""
    items = [{
        "来源": SUMMARY_SOURCE_LABELS.get(p.get("source"), p.get("source", "")),
        "级别": p.get("level_label") or p.get("level", ""),
        "问题": p.get("title", ""),
        "影响对象": p.get("hosts", ""),
        "数值/次数": p.get("value", ""),
        "上下文": p.get("context", ""),
        "发生时间": p.get("time", ""),
    } for p in problems]
    payload = json.dumps({"统计": stats, "问题": items}, ensure_ascii=False)
    system_prompt = (
        "你是一名资深 IT 运维与 SRE 专家，负责输出专业化的故障链分析报告。"
        "用户会给你一批从故障分析问题清单中筛选出的问题（可能同时包含巡检报告问题与 Zabbix 活跃告警）。"
        "请归并共性问题、识别共性根因与传导路径，形成故障链分析报告，而不是逐条复述原始清单。"
        "必须只返回一个 JSON 对象，禁止解释文字、禁止用 Markdown 代码块包裹。结构："
        "{\"summary\":\"一句话核心结论(中文,≤80字,概括整体风险与主要矛盾)\","
        "\"risk_level\":\"low|medium|high|critical\","
        "\"report_markdown\":\"Markdown 格式的故障链分析报告\"}。"
        "report_markdown 必须使用标准 Markdown 语法（## 二级标题、- 无序列表、1. 有序列表、**加粗**、`代码`），"
        "严格按以下五个章节组织：\n"
        "## 一、故障概览\n（3-4 句话说明整体态势、主要矛盾与风险等级判断依据）\n"
        "## 二、故障链分析\n（用有序列表归纳 2-4 条主要故障链；每条按“根因 → 传导路径 → 影响面”描述，"
        "写清跨问题的共性根因与可能的扩散路径，不要逐条复述原始问题）\n"
        "## 三、影响范围与风险\n（用无序列表列出受影响对象/业务、扩散风险及需优先确认的边界）\n"
        "## 四、处置建议\n（按 P0/P1/P2 优先级用有序列表给出 4-6 条可执行动作，每条包含动作与验证点）\n"
        "## 五、验证与复盘\n（用无序列表给出 2-3 条验证方式、监控/防复发与复盘要点）\n"
        "要求：中文、专业、精炼，总量约 600-900 字；不要输出原始问题清单，不要输出 HTML 标签。"
        "仅输出 JSON 本身。"
    )
    user_prompt = (
        f"以下是筛选出的 {len(problems)} 条问题及其统计信息。请归并同类问题、识别共性根因、"
        f"风险等级、影响面与可能的故障链，并给出整体处置优先级；不要输出问题清单。"
        f"数据：{payload}"
    )
    return system_prompt, user_prompt


def parse_suggestion_json(raw: str) -> dict:
    """把 LLM 返回的任意文本健壮解析为结构化建议 dict。

    与 ``build_suggestion_messages`` 同文件 = 同一 JSON 真相源。
    保证：无论模型返不返合规 JSON，都返回含 ``summary`` 的 dict，绝不抛异常。

    - 去 ```json / ``` 围栏；
    - 截取首个 ``{`` 到最后一个 ``}``；
    - json.loads；
    - 缺 summary → 整段原始文本当 summary，risk_level 默认 medium，列表空；
    - 完全非 JSON（解析失败）→ 整段当 summary 兜底，risk_level=medium，其余空数组。
    """
    fallback = {"summary": "", "risk_level": "medium",
                "key_findings": [], "recommendations": []}
    if not raw or not raw.strip():
        return fallback
    text = raw.strip()

    # 1. 去 ```json / ``` 围栏（兼容有无换行）
    text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
    text = re.sub(r"\s*```$", "", text)

    # 2. 截取首个 { 到最后一个 }
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        # 5. 完全非 JSON → 兜底
        return {"summary": raw.strip(), "risk_level": "medium",
                "key_findings": [], "recommendations": []}

    json_str = text[start:end + 1]
    try:
        data = json.loads(json_str)
    except Exception:
        return {"summary": raw.strip(), "risk_level": "medium",
                "key_findings": [], "recommendations": []}

    if not isinstance(data, dict):
        return {"summary": raw.strip(), "risk_level": "medium",
                "key_findings": [], "recommendations": []}

    # 4. 缺 summary → 整段当 summary，其余按兜底（risk_level 默认 medium）
    if not data.get("summary"):
        return {"summary": raw.strip(), "risk_level": "medium",
                "key_findings": [], "recommendations": []}

    # 归一 risk_level（不在合法集合则默认 medium）
    valid_levels = {"low", "medium", "high", "critical"}
    if data.get("risk_level") not in valid_levels:
        data["risk_level"] = "medium"

    # 保证列表字段存在且为 list
    if not isinstance(data.get("key_findings"), list):
        data["key_findings"] = []
    if not isinstance(data.get("recommendations"), list):
        data["recommendations"] = []

    data["summary"] = str(data["summary"])
    return data


def _clean_markdown_summary(md: str) -> str:
    """从 Markdown 报告提取第一段纯文本作为摘要（用于模型直接返回 Markdown 的兜底）。"""
    for line in (md or "").splitlines():
        text = line.strip()
        if not text or text.startswith("#") or re.match(r'^(?:[-*+]|\d+[.)])\s+', text):
            continue
        text = re.sub(r'\*\*(.+?)\*\*', r'\1', text)
        text = re.sub(r'`(.+?)`', r'\1', text)
        return text[:160]
    return ""


def _one_line_item(value) -> str:
    """把结构化字段收敛为单行 Markdown 列表项，避免模型自带列表前缀造成重复标记。"""
    text = re.sub(r'\s+', ' ', str(value)).strip()
    return re.sub(r'^(?:[-*+]|\d+[.)])\s+', '', text)


def parse_summary_report(raw: str) -> dict:
    """解析整体故障链分析结果。

    优先读取 ``report_markdown``（标准 Markdown 报告）；兼容旧契约的
    ``summary/key_findings/recommendations`` 字段，以及模型直接返回 Markdown
    文本的情况。任何异常均返回可展示的 dict，不向调用方抛异常。
    """
    result = {
        "summary": "", "risk_level": "medium",
        "key_findings": [], "recommendations": [], "report_markdown": "",
    }
    if not raw or not raw.strip():
        return result
    text = raw.strip()
    text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end >= start:
        try:
            data = json.loads(text[start:end + 1])
        except Exception:
            data = None
        if isinstance(data, dict):
            detail = parse_suggestion_json(text)
            md = data.get("report_markdown") or data.get("markdown") or data.get("report")
            md = md.strip() if isinstance(md, str) else ""
            if md and not str(data.get("summary") or "").strip():
                detail["summary"] = _clean_markdown_summary(md) or md[:160]
            return {**result, **detail, "report_markdown": md}
    # 非 JSON：按 Markdown 报告兜底直接展示
    md = text.strip()
    return {**result, "summary": _clean_markdown_summary(md) or md[:160], "report_markdown": md}


def build_summary_markdown(detail: dict) -> str:
    """生成规范化 Markdown 报告：优先使用模型报告，旧契约字段则补齐标准分节。"""
    md = detail.get("report_markdown")
    if isinstance(md, str) and md.strip():
        return md.strip()
    summary = str(detail.get("summary") or "").strip()
    findings = [_one_line_item(x) for x in (detail.get("key_findings") or [])]
    recs = [_one_line_item(x) for x in (detail.get("recommendations") or [])]
    findings = [x for x in findings if x]
    recs = [x for x in recs if x]
    parts = []
    if summary:
        parts += ["## 一、故障概览", "", summary, ""]
    if findings:
        parts += ["## 二、故障链分析", ""] + [f"- {x}" for x in findings] + [""]
    if recs:
        parts += ["## 三、处置建议", ""] + [f"{i}. {x}" for i, x in enumerate(recs, 1)] + [""]
    return "\n".join(parts).strip()
