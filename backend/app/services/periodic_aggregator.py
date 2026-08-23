"""周期性报告聚合引擎（日/周/月）"""

from datetime import datetime
from typing import Any
from sqlalchemy.orm import Session

from app.models.models import InspectionTask, InspectionResult, TaskStatus


class PeriodicAggregator:
    """聚合指定时间范围内的巡检数据

    template_id 用于按巡检模板过滤，确保每个巡检计划的周期报告只包含
    该计划关联模板的巡检数据，不会混入其他模板的任务。
    """

    def __init__(self, db: Session, plan_ids: list[int], date_start: datetime, date_end: datetime,
                 template_id: int | None = None):
        self.db = db
        self.plan_ids = plan_ids
        self.date_start = date_start
        self.date_end = date_end
        self.template_id = template_id

    def aggregate(self) -> dict[str, Any]:
        """执行聚合，返回统计数据"""
        # 查询时间范围内的所有已完成的巡检任务（按 template_id 过滤）
        q = self.db.query(InspectionTask).filter(
            InspectionTask.finished_at >= self.date_start,
            InspectionTask.finished_at <= self.date_end,
            InspectionTask.status == TaskStatus.COMPLETED,
        )
        if self.template_id is not None:
            # 按模板过滤（build_periodic_report 路径）
            q = q.filter(InspectionTask.template_id == self.template_id)
        elif self.plan_ids:
            # 按巡检计划ID过滤（generate_report 路径，plan_ids 为 schedule_job_id 列表）
            pids = self.plan_ids if isinstance(self.plan_ids, list) else [self.plan_ids]
            q = q.filter(InspectionTask.schedule_job_id.in_(pids))
        tasks = q.all()
        if not tasks:
            return self._empty_result()

        task_ids = [t.id for t in tasks]
        results = self.db.query(InspectionResult).filter(
            InspectionResult.task_id.in_(task_ids)
        ).all()

        # 基础统计
        scores = [t.overall_score for t in tasks if t.overall_score is not None]
        avg_score = round(sum(scores) / len(scores), 1) if scores else 0

        # 去重主机
        unique_hosts = set(r.host_name for r in results)

        # 问题去重：相同 host_name + check_name 只计一次
        seen = set()
        issues = 0
        recovered = 0
        recurring = {}
        for r in results:
            key = (r.host_name, r.check_name)
            if r.severity in ("warning", "error", "critical"):
                if key not in seen:
                    seen.add(key)
                    issues += 1
                    recurring[key] = 1
                else:
                    recurring[key] = recurring.get(key, 0) + 1
            elif r.severity == "healthy" and key in seen:
                recovered += 1

        # 日趋势数据（评分按天）
        daily_scores = {}
        for t in tasks:
            if t.finished_at and t.overall_score is not None:
                day = t.finished_at.strftime("%m-%d")
                if day not in daily_scores:
                    daily_scores[day] = []
                daily_scores[day].append(t.overall_score)
        trend = [
            {"date": day, "score": round(sum(s) / len(s), 1)}
            for day, s in sorted(daily_scores.items())
        ]

        # 主机评分趋势（取所有主机，按日均分排序）
        host_scores = {}
        for r in results:
            if isinstance(r, InspectionResult) and r.host_name:
                host_scores.setdefault(r.host_name, []).append(
                    {"healthy": 100, "warning": 60, "error": 30, "critical": 0, "unknown": 50}.get(r.severity, 50)
                )
        host_ranking = [
            {"host_name": h, "score": round(sum(s) / len(s), 1)}
            for h, s in sorted(host_scores.items(), key=lambda x: sum(x[1]) / len(x[1]))
        ]

        # 反复问题（出现≥3次）
        recurring_issues = [
            {"host_name": k[0], "check_name": k[1], "count": v}
            for k, v in sorted(recurring.items(), key=lambda x: -x[1]) if v >= 3
        ]

        return {
            "avg_score": avg_score,
            "total_tasks": len(tasks),
            "total_hosts": len(unique_hosts),
            "total_issues": issues,
            "recovered_count": recovered,
            "trend": trend,
            "host_ranking": host_ranking[:10],
            "recurring_issues": recurring_issues[:10],
            "daily_scores": daily_scores,
        }

    def calc_delta(self, prev_result: dict | None) -> dict:
        """计算环比变化"""
        if not prev_result:
            return {"score_delta": None, "issue_delta": None}
        return {
            "score_delta": round((self.aggregate().get("avg_score", 0) or 0) - (prev_result.get("avg_score", 0) or 0), 1),
            "issue_delta": (self.aggregate().get("total_issues", 0) or 0) - (prev_result.get("total_issues", 0) or 0),
        }

    def _empty_result(self) -> dict:
        return {
            "avg_score": 0, "total_tasks": 0, "total_hosts": 0,
            "total_issues": 0, "recovered_count": 0,
            "trend": [], "host_ranking": [], "recurring_issues": [],
            "daily_scores": {},
        }
