"""AI 整段巡检概览生成（报告真 AI）。

复用 ``ai_analyzer.AIAnalyzer`` 生成「AI 智能分析」整段 HTML，落库到
``InspectionTask.ai_overview`` / ``PeriodicReportTask.ai_overview``，
由 ``report_service.generate_html`` 作为 ``ai_html`` 注入报告。

降级硬约束（与刀二防护一致）：
- 任何异常 / AI 不可用 / 未开启 -> 返回 None，报告回退静态概览，绝不抛异常。
- 单次巡检：``generate_overview_for_task`` 后台 fire-and-forget，自建 Session。
- 周期报告：``generate_overview_for_periodic`` 在调用方 await 后落库。
"""

import logging
from datetime import datetime, timedelta
from typing import Optional

from app.models.models import InspectionResult, InspectionTask, SystemSetting

logger = logging.getLogger(__name__)


def _setting(db, key: str, default: str = "") -> str:
    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    return row.value if row and row.value is not None else default


def _setting_num(db, key: str, default, cast):
    """把 SystemSetting 的字符值安全转成数值；空/非法回退 default。"""
    try:
        v = _setting(db, key, "")
        return cast(v) if v != "" else default
    except (TypeError, ValueError):
        return default


def _ai_overview_ready(db) -> bool:
    """概览生成前置条件：AI 总开关开 + 概览开关开 + 已配 API Key。"""
    if _setting(db, "ai_enabled", "false") != "true":
        return False
    if _setting(db, "ai_use_overview", "true") != "true":
        return False
    if not _setting(db, "ai_api_key", ""):
        return False
    return True


async def generate_overview_html(db, task_summary: dict, alerts: list,
                                 host_metrics: Optional[list] = None) -> Optional[str]:
    """调用 AIAnalyzer 生成整段概览 HTML；不可用/失败返回 None。"""
    if not _ai_overview_ready(db):
        return None
    api_url = _setting(db, "ai_api_url", "")
    api_key = _setting(db, "ai_api_key", "")
    model = _setting(db, "ai_model", "")
    prompt_overview = _setting(db, "ai_prompt_overview", "")
    temperature = _setting_num(db, "ai_temperature", 0.3, float)
    max_tokens = _setting_num(db, "ai_max_tokens", 1500, int)
    timeout = _setting_num(db, "ai_timeout", 60, int)
    try:
        # 复用既有 AIAnalyzer（返回已转义的 HTML 片段）
        from app.services.ai_analyzer import AIAnalyzer
        analyzer = AIAnalyzer(
            api_url, api_key, model,
            temperature=temperature, max_tokens=max_tokens, timeout=timeout,
            prompt_overview=prompt_overview,
        )
        return await analyzer.analyze(task_summary, alerts, host_metrics or [])
    except Exception as e:  # 刀二防护：绝不阻断主流程
        logger.warning("AI 概览生成失败（已降级）: %s", e)
        return None


def _build_single_inputs(task, results):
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
            "severity": getattr(r.severity, "value", str(r.severity)),
            "current_value": r.current_value,
            "unit": r.unit,
        }
        for r in results
        if (getattr(r.severity, "value", str(r.severity))) in ("warning", "error", "critical")
    ]
    # 主机指标概览：取健康分最低的前 5 台（粗略评分）
    _score = {"healthy": 100, "warning": 60, "error": 30, "critical": 0, "unknown": 50}
    host_scores: dict = {}
    for r in results:
        sev = getattr(r.severity, "value", str(r.severity))
        host_scores.setdefault(r.host_name, []).append(_score.get(sev, 50))
    host_metrics = [
        {"host_name": h, "metrics_summary": f"平均健康分 {round(sum(s) / len(s), 1)}"}
        for h, s in sorted(host_scores.items(), key=lambda x: sum(x[1]) / len(x[1]))[:5]
    ]
    return task_summary, alerts, host_metrics


def _build_periodic_inputs(db, period: str, data: dict):
    """由周期聚合数据与同区间全部巡检结果构造 AIAnalyzer 输入。"""
    days = {"daily": 1, "weekly": 7, "monthly": 30}.get(period, 1)
    now = datetime.now()
    date_start = now - timedelta(days=days)
    # 与 PeriodicAggregator.aggregate 口径一致：取区间内已完成巡检
    tasks = db.query(InspectionTask).filter(
        InspectionTask.finished_at >= date_start,
        InspectionTask.finished_at <= now,
        InspectionTask.status == "completed",
    ).all()
    task_ids = [t.id for t in tasks]
    results = (
        db.query(InspectionResult).filter(InspectionResult.task_id.in_(task_ids)).all()
        if task_ids else []
    )
    counts = {"healthy": 0, "warning": 0, "error": 0, "critical": 0}
    alerts = []
    for r in results:
        sev = getattr(r.severity, "value", str(r.severity))
        if sev in counts:
            counts[sev] += 1
        if sev in ("warning", "error", "critical"):
            alerts.append({
                "host_name": r.host_name,
                "check_name": r.check_name,
                "severity": sev,
                "current_value": r.current_value,
                "unit": r.unit,
            })
    task_summary = {
        "total_hosts": data.get("total_hosts", 0),
        "total_checks": len(results),
        "healthy": counts["healthy"],
        "warning": counts["warning"],
        "error": counts["error"],
        "critical": counts["critical"],
        "overall_score": data.get("avg_score", 0) or 0,
    }
    _score = {"healthy": 100, "warning": 60, "error": 30, "critical": 0, "unknown": 50}
    host_scores: dict = {}
    for r in results:
        sev = getattr(r.severity, "value", str(r.severity))
        host_scores.setdefault(r.host_name, []).append(_score.get(sev, 50))
    host_metrics = [
        {"host_name": h, "metrics_summary": f"平均健康分 {round(sum(s) / len(s), 1)}"}
        for h, s in sorted(host_scores.items(), key=lambda x: sum(x[1]) / len(x[1]))[:5]
    ]
    return task_summary, alerts, host_metrics


async def generate_overview_for_task(task_id: int) -> None:
    """后台：为某次巡检生成并落库整段 AI 概览（fire-and-forget）。"""
    from app.database import SessionLocal
    from app.models.models import InspectionTask, InspectionResult
    db = None
    try:
        db = SessionLocal()
        task = db.query(InspectionTask).filter(InspectionTask.id == task_id).first()
        if not task:
            return
        results = db.query(InspectionResult).filter(InspectionResult.task_id == task_id).all()
        if not results:
            return
        task_summary, alerts, host_metrics = _build_single_inputs(task, results)
        html = await generate_overview_html(db, task_summary, alerts, host_metrics)
        if html:
            task.ai_overview = html
            db.commit()
    except Exception as e:  # 刀二防护
        logger.warning("巡检概览落库失败 task_id=%s: %s", task_id, e)
    finally:
        if db is not None:
            db.close()


async def generate_overview_for_periodic(db, period: str, data: dict) -> Optional[str]:
    """周期报告概览：调用方 await 后落库 PeriodicReportTask.ai_overview。"""
    if not _ai_overview_ready(db):
        return None
    try:
        task_summary, alerts, host_metrics = _build_periodic_inputs(db, period, data)
        if not task_summary["total_checks"]:
            return None
        return await generate_overview_html(db, task_summary, alerts, host_metrics)
    except Exception as e:  # 刀二防护
        logger.warning("周期报告概览生成失败（已降级）: %s", e)
        return None
