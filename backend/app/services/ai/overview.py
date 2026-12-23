"""单次巡检报告 AI 概览。

在巡检结果落库后同步生成，成功写入 ``InspectionTask.ai_overview``；AI 未启用、
配置不完整、调用失败或超时均写入静态汇总，报告始终有可读内容，且不会把
失败结果伪装成 AI 成功内容。
"""

from __future__ import annotations

import asyncio
import logging
from html import escape
from typing import Optional

from app.models.models import InspectionResult, InspectionTask
from app.services.ai.config import load_ai_config
from app.services.thresholds import get_health_score_level

logger = logging.getLogger(__name__)


def _severity_value(value) -> str:
    return getattr(value, "value", str(value))


def _build_single_inputs(task: InspectionTask, results: list[InspectionResult]):
    """由单次巡检结果构造 AIAnalyzer 输入。"""
    task_summary = {
        "total_hosts": task.total_hosts or 0,
        "total_checks": task.total_checks or len(results),
        "healthy": task.healthy_count or 0,
        "warning": task.warning_count or 0,
        "error": task.error_count or 0,
        "critical": task.critical_count or 0,
        "overall_score": task.overall_score or 0,
    }
    alerts = [
        {
            "host_name": r.host_name,
            "check_name": r.check_name,
            "severity": _severity_value(r.severity),
            "current_value": r.current_value,
            "unit": r.unit,
        }
        for r in results
        if _severity_value(r.severity) in ("warning", "error", "critical")
    ]
    # 主机指标概览：取平均健康分最低的前 5 台（与报告主机评分口径一致）
    score_map = {"healthy": 100, "warning": 60, "error": 30, "critical": 0, "unknown": 50}
    host_scores: dict[str, list[int]] = {}
    for r in results:
        host_scores.setdefault(r.host_name, []).append(score_map.get(_severity_value(r.severity), 50))
    host_metrics = [
        {"host_name": h, "metrics_summary": f"平均健康分 {round(sum(s) / len(s), 1)}"}
        for h, s in sorted(host_scores.items(), key=lambda x: sum(x[1]) / len(x[1]))[:5]
    ]
    return task_summary, alerts, host_metrics


def build_static_overview_html(task: InspectionTask, results: list[InspectionResult]) -> str:
    """静态汇总兜底（AI 未启用/失败/历史报告无概览时使用）。"""
    total = task.total_checks or len(results)
    hosts_n = task.total_hosts or len({r.host_name for r in results})
    healthy = task.healthy_count or 0
    warning = task.warning_count or 0
    error = task.error_count or 0
    critical = task.critical_count or 0
    score = task.overall_score

    score_text = ""
    if score is not None:
        score_text = f"综合评分 <strong>{escape(str(score))}</strong> 分（{escape(get_health_score_level(score))}）。"

    items: list[str] = []
    for r in results:
        sev = _severity_value(r.severity)
        if sev not in ("warning", "error", "critical"):
            continue
        items.append(
            "<li>"
            f"{escape(r.host_name or '')} — {escape(r.check_name or '')}："
            f"{escape(str(r.current_value or ''))}{escape(r.unit or '')}"
            f"（{escape({'warning': '告警', 'error': '错误', 'critical': '严重'}.get(sev, sev))}）"
            "</li>"
        )
        if len(items) >= 8:
            break

    if items:
        anomaly_html = f"<h3>异常摘要</h3><ul>{''.join(items)}</ul>"
    else:
        anomaly_html = "<h3>异常摘要</h3><p>本次巡检未发现需要关注的异常项。</p>"

    return (
        "<p><strong>静态概览：</strong>AI 分析未启用或暂不可用，以下为本次巡检的静态汇总。</p>"
        "<h3>巡检概况</h3>"
        f"<p>本次巡检覆盖 <strong>{hosts_n}</strong> 台主机、<strong>{total}</strong> 项检查指标。"
        f"健康 <strong>{healthy}</strong> 项、告警 <strong>{warning}</strong> 项、"
        f"错误 <strong>{error}</strong> 项、严重 <strong>{critical}</strong> 项。"
        f"{score_text}</p>"
        f"{anomaly_html}"
        "<h3>处理建议</h3>"
        "<ul><li>优先处理严重/错误级别告警，并在 Zabbix 中确认根因。</li>"
        "<li>对告警项检查阈值是否合理，避免长期噪声。</li></ul>"
    )


async def generate_overview_html(db, task: InspectionTask, results: list[InspectionResult]) -> Optional[str]:
    """调用 AIAnalyzer 生成整段概览 HTML；未启用/失败返回 None。"""
    cfg = load_ai_config(db)
    if not cfg or not cfg["use_overview"]:
        return None
    task_summary, alerts, host_metrics = _build_single_inputs(task, results)
    try:
        from app.services.ai_analyzer import AIAnalyzer

        analyzer = AIAnalyzer(
            cfg["api_url"], cfg["api_key"], cfg["model"],
            temperature=cfg["temperature"],
            max_tokens=cfg["max_tokens"],
            timeout=cfg["timeout"],
            prompt_overview=cfg["prompt_overview"],
        )
        html = await asyncio.wait_for(
            analyzer.analyze(task_summary, alerts, host_metrics),
            timeout=cfg["timeout"] + 5,
        )
        if analyzer.last_status().get("ok") is True and html:
            return html
    except Exception as e:
        logger.warning("单次巡检 AI 概览生成失败（已降级为静态汇总）: %s", e)
    return None


async def generate_task_overview(db, task: InspectionTask, results: list[InspectionResult]) -> str:
    """同步生成单次巡检概览并落库；失败时写入静态汇总。"""
    fallback = build_static_overview_html(task, results)
    html = await generate_overview_html(db, task, results)
    content = html or fallback
    try:
        task.ai_overview = content
        db.commit()
        db.refresh(task)
    except Exception as e:
        db.rollback()
        logger.warning("单次巡检 AI 概览落库失败 task_id=%s: %s", getattr(task, "id", None), e)
    return content
