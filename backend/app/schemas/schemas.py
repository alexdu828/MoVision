"""Pydantic 请求/响应 Schema 定义"""

from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field


# ─── 认证 ───────────────────────────────────────────────

class LoginRequest(BaseModel):
    """登录请求"""
    username: str = Field(..., description="Zabbix 用户名")
    password: str = Field(..., description="Zabbix 密码")


class LoginResponse(BaseModel):
    """登录响应"""
    access_token: str = Field(..., description="JWT Token")
    token_type: str = "bearer"
    username: str = Field(..., description="用户名")
    role: str = Field(default="viewer", description="角色")


class TokenPayload(BaseModel):
    """JWT Token 载荷"""
    sub: str = Field(..., description="用户名")
    jti: str | None = Field(default=None, description="JWT 会话 ID（服务端会话态关联键）")
    zabbix_token: str | None = Field(default=None, description="Zabbix API Token（服务端会话态回填，不存于 JWT 明文）")
    exp: int = Field(..., description="过期时间")
    role: str = Field(default="viewer", description="角色 admin/operator/viewer")


# ─── 主机/主机组 ────────────────────────────────────────

class HostGroupOut(BaseModel):
    """主机组输出"""
    groupid: str
    name: str
    internal: bool = False

    model_config = {"from_attributes": True}


class HostOut(BaseModel):
    """主机输出"""
    hostid: str
    host: str
    name: str
    status: str
    groups: list[HostGroupOut] = []

    model_config = {"from_attributes": True}


# ─── 巡检模板 ───────────────────────────────────────────

class CheckItemSchema(BaseModel):
    """检查项配置"""
    type: str = Field(..., description="检查类型 e.g. cpu_usage")
    name: str = Field(..., description="检查项显示名称")
    item_key: str = Field(default="", description="Zabbix 监控项 key")
    unit: str = Field(default="", description="显示单位，留空则自动从 Zabbix 获取")
    params: dict = Field(default_factory=dict, description="额外参数")
    value_map: list[dict[str, str]] | None = Field(default=None, description="值映射，如 [{\"value\":\"0\",\"label\":\"离线\"},{\"value\":\"1\",\"label\":\"在线\"}]")
    warning: dict | None = Field(default=None, description="告警阈值配置")
    error: dict | None = Field(default=None, description="严重阈值配置")
    enabled: bool = True
    trend_analysis: bool = False


class WeightConfig(BaseModel):
    """权重配置"""
    dimensions: dict = Field(
        default_factory=lambda: {
            "infra": {"weight": 40, "label": "基础设施"},
            "service": {"weight": 30, "label": "服务可用性"},
            "security": {"weight": 20, "label": "安全合规"},
            "capacity": {"weight": 10, "label": "容量风险"},
        }
    )


class TemplateCreate(BaseModel):
    """创建巡检模板"""
    name: str = Field(..., min_length=1, max_length=200)
    description: str = ""
    host_group_ids: list[int] = Field(..., min_length=1)
    host_ids: list[int] = Field(default_factory=list, description="选中的具体主机ID，为空时检查全部主机")
    checks: list[CheckItemSchema] = Field(..., min_length=1)
    weight_config: WeightConfig | None = None
    enabled: bool = True


class TemplateUpdate(BaseModel):
    """更新巡检模板"""
    name: str | None = None
    description: str | None = None
    host_group_ids: list[int] | None = None
    host_ids: list[int] | None = None
    checks: list[CheckItemSchema] | None = None
    weight_config: WeightConfig | None = None
    enabled: bool | None = None


class TemplateOut(BaseModel):
    """巡检模板输出"""
    id: int
    name: str
    description: str
    host_group_ids: list[int]
    host_group_names: list[str] | None = None
    host_ids: list[int] | None = None
    host_names: list[str] | None = None
    host_count: int = 0
    schedule_names: list[str] = []
    checks: list[CheckItemSchema]
    weight_config: dict | None = None
    enabled: bool
    created_by: str
    notify_method: str = ""
    notify_target: str = ""
    report_period: str = ""
    report_day_of_week: int = 0
    report_day_of_month: int = 1
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


# ─── 调度任务 ───────────────────────────────────────────

class ScheduleCreate(BaseModel):
    """创建调度任务"""
    name: str = Field(..., min_length=1, max_length=200)
    template_id: int = Field(..., gt=0)
    schedule_type: str = "cron"
    cron_expression: str = "0 8 * * *"
    interval_seconds: int = 3600
    enabled: bool = True
    notify_method: str = ""
    notify_target: str = ""
    report_period: str = ""
    report_day_of_week: int = 0
    report_day_of_month: int = 1


class ScheduleUpdate(BaseModel):
    """更新调度任务"""
    name: str | None = None
    cron_expression: str | None = None
    interval_seconds: int | None = None
    enabled: bool | None = None
    notify_method: str | None = None
    notify_target: str | None = None
    report_period: str | None = None
    report_day_of_week: int | None = None
    report_day_of_month: int | None = None


class ScheduleOut(BaseModel):
    """调度任务输出"""
    id: int
    name: str
    template_id: int
    template_name: str | None = None
    schedule_type: str
    cron_expression: str | None = None
    interval_seconds: int | None = None
    enabled: bool
    notify_method: str = ""
    notify_target: str = ""
    report_period: str = ""
    report_day_of_week: int = 0
    report_day_of_month: int = 1
    last_run_at: datetime | None = None
    last_run_status: str | None = None
    last_run_error: str | None = None
    next_run_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


# ─── 巡检执行 ───────────────────────────────────────────

class InspectionTaskOut(BaseModel):
    """巡检任务记录输出"""
    id: int
    template_id: int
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
    ai_suggestion: str = ""

    model_config = {"from_attributes": True}


class InspectionDetailOut(BaseModel):
    """巡检详情（任务 + 结果列表）"""
    task: InspectionTaskOut
    results: list[InspectionResultOut]


# ─── 健康度评分 ─────────────────────────────────────────

class HealthScoreSummary(BaseModel):
    """健康度评分概览"""
    overall_score: float
    level: str  # 健康/亚健康/告警/严重
    dimension_scores: dict = {}
    host_scores: list[dict] = []
    trend: list[dict] = []  # 历史评分趋势


# ─── 通用 ───────────────────────────────────────────────

class PaginatedResponse(BaseModel):
    """分页响应"""
    items: list
    total: int
    page: int
    page_size: int
    total_pages: int
