"""调度任务 Schema"""

from datetime import datetime
from pydantic import BaseModel, Field


class ScheduleCreate(BaseModel):
    """创建调度任务"""
    name: str = Field(..., min_length=1, max_length=200)
    template_id: int = Field(..., gt=0)
    schedule_type: str = "cron"
    cron_expression: str = "0 8 * * *"
    interval_seconds: int = 3600
    run_at: datetime | None = None
    enabled: bool = True


class ScheduleUpdate(BaseModel):
    """更新调度任务"""
    name: str | None = None
    template_id: int | None = None
    schedule_type: str | None = None
    cron_expression: str | None = None
    interval_seconds: int | None = None
    run_at: datetime | None = None
    enabled: bool | None = None


class ScheduleOut(BaseModel):
    """调度任务输出"""
    id: int
    name: str
    template_id: int | None = None
    kind: str = "inspection"
    plan_id: int | None = None   # 归属汇总分析计划（前端行内展开按此分组）
    template_name: str | None = None
    schedule_type: str
    cron_expression: str | None = None
    interval_seconds: int | None = None
    run_at: datetime | None = None
    enabled: bool
    last_run_at: datetime | None = None
    last_run_status: str | None = None
    last_run_error: str | None = None
    next_run_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
