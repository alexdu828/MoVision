"""巡检执行 Schema"""

from datetime import datetime
from pydantic import BaseModel


class InspectionTaskOut(BaseModel):
    """巡检任务记录输出"""
    id: int
    template_id: int | None = None   # 0016 起删模板置 NULL，历史任务保留
    plan_id: int | None = None
    template_name: str
    status: str
    trigger_type: str
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_seconds: float | None = None
    total_hosts: int = 0
    total_checks: int = 0
    healthy_count: int = 0
    warning_count: int = 0
    error_count: int = 0
    critical_count: int = 0
    overall_score: float | None = None
    score_detail: dict | None = None
    ai_overview: str | None = None
    error_message: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class InspectionResultOut(BaseModel):
    """巡检单项结果输出"""
    id: int
    task_id: int
    host_id: int
    host_name: str
    host_ip: str
    check_type: str
    check_name: str
    item_key: str
    instance: str | None = None
    current_value: str
    raw_value: float | None = None
    unit: str
    severity: str
    warning_threshold: str
    error_threshold: str
    trend_value: float | None = None
    trend_deviation: float | None = None
    has_anomaly: bool = False
    anomaly_detail: dict | None = None
    checked_at: datetime

    model_config = {"from_attributes": True}


class InspectionDetailOut(BaseModel):
    """巡检详情（任务 + 结果列表）"""
    task: InspectionTaskOut
    results: list[InspectionResultOut]
