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
        "你是一名资深 IT 运维专家。用户会给你一批从故障分析问题清单中筛选出的问题"
        "（可能同时包含巡检报告问题与 Zabbix 活跃告警）。请对这批问题做整体分析，"
        "而不是逐条复述或罗列原始清单。必须只返回一个 JSON 对象，禁止任何解释文字、"
        "禁止 Markdown 代码块、禁止多余符号。结构："
        "{\"summary\":\"整体结论(中文,2-3句话,≤160字,概括整体风险与主要矛盾)\","
        "\"risk_level\":\"low|medium|high|critical\","
        "\"key_findings\":[\"跨问题的共性根因/风险链/影响面归纳,最多5条,不要逐条重复原始问题\"],"
        "\"recommendations\":[\"按优先级排序的整体处置建议,最多5条,可执行\"]}。"
        "summary、key_findings 与 recommendations 一律使用纯文本，不要 Markdown 标记、编号或项目符号。"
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
