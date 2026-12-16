"""Pydantic 请求/响应 Schema 定义"""

from datetime import datetime
from pydantic import BaseModel, Field, field_validator, model_validator


# ─── 认证 ───────────────────────────────────────────────

class LoginRequest(BaseModel):
    """登录请求（巡检系统本地账号）

    长度边界防止超长输入写爆 LoginLog（username 列 100）或在 DB 层触发 DataError。
    """
    username: str = Field(..., min_length=1, max_length=100, description="巡检系统账号")
    password: str = Field(..., min_length=1, max_length=256, description="巡检系统密码")


class LoginResponse(BaseModel):
    """登录响应"""
    access_token: str = Field(..., description="JWT Token")
    token_type: str = "bearer"
    username: str = Field(..., description="用户名")
    role: str = Field(default="viewer", description="角色")
    must_change_password: bool = Field(default=False, description="是否强制修改密码")
    needs_setup: bool = Field(default=False, description="是否需先完成首次配置向导")


class TokenPayload(BaseModel):
    """JWT Token 载荷"""
    sub: str = Field(..., description="用户名")
    jti: str | None = Field(default=None, description="JWT 会话 ID")
    exp: int = Field(..., description="过期时间")
    role: str = Field(default="viewer", description="角色 admin/operator/viewer")
    pv: int = Field(default=0, description="password_version，用于改密即踢校验")


# ─── 用户管理 ───────────────────────────────────────────

class UserCreate(BaseModel):
    """创建用户（admin）"""
    username: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., description="初始密码")
    role: str = Field(default="viewer", description="admin/operator/viewer")

    @field_validator("role")
    @classmethod
    def _check_role(cls, v: str) -> str:
        if v not in ("admin", "operator", "viewer"):
            raise ValueError("角色必须是 admin/operator/viewer 之一")
        return v

    @field_validator("password")
    @classmethod
    def _check_password(cls, v: str) -> str:
        if not v or len(v) < 8:
            raise ValueError("密码长度至少 8 位")
        return v


class UserOut(BaseModel):
    """用户输出（绝不含 password_hash）"""
    username: str
    role: str
    is_active: bool = True
    must_change_password: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = {"from_attributes": True}


class UserRoleUpdate(BaseModel):
    """修改角色"""
    role: str = Field(..., description="admin/operator/viewer")

    @field_validator("role")
    @classmethod
    def _check_role(cls, v: str) -> str:
        if v not in ("admin", "operator", "viewer"):
            raise ValueError("角色必须是 admin/operator/viewer 之一")
        return v


class UserResetPassword(BaseModel):
    """管理员重置密码（无需旧密码）"""
    new_password: str = Field(..., description="新密码")

    @field_validator("new_password")
    @classmethod
    def _check_password(cls, v: str) -> str:
        if not v or len(v) < 8:
            raise ValueError("密码长度至少 8 位")
        return v


class UserChangePassword(BaseModel):
    """用户自助改密（校验旧密码）"""
    old_password: str = Field(..., description="旧密码")
    new_password: str = Field(..., description="新密码")

    @field_validator("new_password")
    @classmethod
    def _check_password(cls, v: str) -> str:
        if not v or len(v) < 8:
            raise ValueError("密码长度至少 8 位")
        return v


class ChangePasswordResponse(BaseModel):
    """自助改密响应（返回新 JWT，避免旧 token 被踢出）"""
    access_token: str = Field(..., description="新 JWT Token")
    token_type: str = "bearer"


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
    matched_items: list[str] | None = Field(default=None, description="选中的匹配实例列表（instance 标签），用于多实例指标筛选；为空则不筛选")


class WeightConfig(BaseModel):
    """权重配置"""
    dimensions: dict = Field(
        default_factory=lambda: {
            "infra": {"weight": 40, "label": "基础设施"},
            "service": {"weight": 40, "label": "服务可用性"},
            "capacity": {"weight": 20, "label": "容量风险"},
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


class ScheduleUpdate(BaseModel):
    """更新调度任务"""
    name: str | None = None
    template_id: int | None = None
    cron_expression: str | None = None
    interval_seconds: int | None = None
    enabled: bool | None = None


class ScheduleOut(BaseModel):
    """调度任务输出"""
    id: int
    name: str
    template_id: int
    plan_id: int | None = None   # 归属汇总分析计划（前端行内展开按此分组）
    template_name: str | None = None
    schedule_type: str
    cron_expression: str | None = None
    interval_seconds: int | None = None
    enabled: bool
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
    template_id: int | None = None   # 0016 起删模板置 NULL，历史任务保留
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


# ─── 汇总分析计划（v1.5.0）───────────────────────────────

VALID_PLAN_PERIODS = ("daily", "weekly", "monthly")
VALID_NOTIFY_METHODS = {"email", "wechat", "dingtalk", ""}


def _norm_days(v, lo: int, hi: int, default: list[int], label: str):
    """发送日归一：None/标量/列表都接受；去重排序并校验范围。"""
    if v is None or v == "":
        return list(default)
    items = v if isinstance(v, (list, tuple)) else [v]
    try:
        days = sorted({int(x) for x in items})
    except (TypeError, ValueError):
        raise ValueError(f"{label} 取值非法")
    if not days or any(d < lo or d > hi for d in days):
        raise ValueError(f"{label} 需在 {lo}~{hi} 内且至少选 1 个")
    return days


class ReportPlanBase(BaseModel):
    """计划基础字段模型：模板组 + 周期/发送时刻 + 多发送日 + 通知配置；含各字段归一化与范围校验。"""
    name: str = Field(..., min_length=1, max_length=200)
    description: str = ""
    template_ids: list[int] = Field(default_factory=list, description="关联模板ID（target_type=templates 时至少 1 个）")
    target_type: str = Field(default="templates", pattern="^(templates|chain)$", description="巡检对象：templates=设备模板组 / chain=业务链")
    chain_id: int | None = Field(default=None, gt=0, description="业务链ID（target_type=chain 时必填）")
    period_type: str = "daily"
    send_time: str = "18:30"
    day_of_week: list[int] = Field(default_factory=lambda: [0],
                                   description="weekly 发送日列表（0=周一…6=周日），可多选如 [2,4]")
    day_of_month: list[int] = Field(default_factory=lambda: [1],
                                    description="monthly 发送日列表（1~28），可多选")
    exec_lead_minutes: int = Field(60, ge=5, le=720)
    notify_method: str = ""
    notify_target: str = Field("", max_length=500)   # 对齐列 String(500)，超长 422 而非 DataError 500

    @field_validator("period_type")
    @classmethod
    def _check_period(cls, v: str) -> str:
        if v not in VALID_PLAN_PERIODS:
            raise ValueError(f"period_type 必须为 {'/'.join(VALID_PLAN_PERIODS)}")
        return v

    @field_validator("send_time")
    @classmethod
    def _check_send_time(cls, v: str) -> str:
        import re
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v or ""):
            raise ValueError("send_time 格式应为 HH:MM")
        return v

    @field_validator("day_of_week", mode="before")
    @classmethod
    def _check_dow(cls, v):
        return _norm_days(v, lo=0, hi=6, default=[0], label="周发送日（0=周一…6=周日）")

    @field_validator("day_of_month", mode="before")
    @classmethod
    def _check_dom(cls, v):
        return _norm_days(v, lo=1, hi=28, default=[1], label="月发送日（1~28）")

    @field_validator("template_ids")
    @classmethod
    def _check_tpl_ids(cls, v: list[int]) -> list[int]:
        if any(i <= 0 for i in v):
            raise ValueError("模板ID非法")
        # 去重保序，避免前端重复勾选落库
        return sorted(set(v))

    @field_validator("notify_method")
    @classmethod
    def _check_notify(cls, v: str) -> str:
        parts = {p.strip() for p in (v or "").split(",") if p.strip()}
        bad = parts - VALID_NOTIFY_METHODS
        if bad:
            raise ValueError(f"不支持的通知渠道: {','.join(sorted(bad))}")
        return ",".join(sorted(parts))


class ReportPlanCreate(ReportPlanBase):
    """创建计划入参：在基础字段之上补充 enabled（默认启用）与巡检对象跨字段约束。

    跨字段约束只放本入参模型：出参 ReportPlanOut 继承同一 Base，若共享此校验，
    删除业务链后 FK SET NULL 留下的孤儿计划（target_type='chain'、chain_id=NULL）
    序列化即 500（2026-12-16 生产故障）——存量孤儿行必须可读出、可删除。
    """
    enabled: bool = True

    @model_validator(mode="after")
    def _check_target(self):
        if self.target_type == "chain":
            if not self.chain_id:
                raise ValueError("target_type=chain 时 chain_id 必填")
        elif not self.template_ids:
            raise ValueError("target_type=templates 时 template_ids 至少 1 个")
        return self


class ReportPlanUpdate(BaseModel):
    """部分字段更新；template_ids 变更时后端同步重排执行任务。"""
    name: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = None
    template_ids: list[int] | None = None
    target_type: str | None = Field(default=None, pattern="^(templates|chain)$")
    chain_id: int | None = Field(default=None, gt=0)
    period_type: str | None = None
    send_time: str | None = None
    day_of_week: list[int] | int | None = None
    day_of_month: list[int] | int | None = None
    exec_lead_minutes: int | None = Field(None, ge=5, le=720)
    notify_method: str | None = None
    notify_target: str | None = Field(None, max_length=500)
    enabled: bool | None = None

    # 与 Create 同口径校验；None（未传）直接放行
    @field_validator("period_type")
    @classmethod
    def _check_period(cls, v):
        if v is not None and v not in VALID_PLAN_PERIODS:
            raise ValueError(f"period_type 必须为 {'/'.join(VALID_PLAN_PERIODS)}")
        return v

    @field_validator("day_of_week", mode="before")
    @classmethod
    def _check_dow(cls, v):
        if v is None:
            return v
        return _norm_days(v, lo=0, hi=6, default=[0], label="周发送日（0=周一…6=周日）")

    @field_validator("day_of_month", mode="before")
    @classmethod
    def _check_dom(cls, v):
        if v is None:
            return v
        return _norm_days(v, lo=1, hi=28, default=[1], label="月发送日（1~28）")

    @field_validator("send_time")
    @classmethod
    def _check_send_time(cls, v):
        import re
        if v is not None and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
            raise ValueError("send_time 格式应为 HH:MM")
        return v

    @field_validator("template_ids")
    @classmethod
    def _check_tpl_ids(cls, v):
        if v is None:
            return v
        if any(i <= 0 for i in v):
            raise ValueError("模板ID非法")
        return sorted(set(v))

    @field_validator("notify_method")
    @classmethod
    def _check_notify(cls, v):
        if v is None:
            return v
        parts = {p.strip() for p in (v or "").split(",") if p.strip()}
        bad = parts - VALID_NOTIFY_METHODS
        if bad:
            raise ValueError(f"不支持的通知渠道: {','.join(sorted(bad))}")
        return ",".join(sorted(parts))


class ReportPlanOut(ReportPlanBase):
    """计划出参：基础字段 + id/启停/时间戳 + 路由层附带的模板名与跨计划引用提示。"""
    id: int
    enabled: bool
    created_at: datetime | None = None
    updated_at: datetime | None = None
    # 附加信息（路由层计算）：模板名列表与跨计划引用提醒（同模板允许多计划引用，仅提示）
    template_names: list[str] = []
    shared_templates: list[dict] = []  # [{template_id, template_name, other_plans:[名]}]
    chain_name: str = ""  # target_type=chain 时的业务链名（路由层附带）

    model_config = {"from_attributes": True}


# ─── 业务链（业务视图 P1）─────────────────────────────────

class BizChainCreate(BaseModel):
    """创建业务链（空图；节点/边经整体保存写入）"""
    name: str = Field(..., min_length=1, max_length=200)
    description: str = Field(default="", max_length=500)
    critical: bool = False
    sort_order: int = 0


class BizNodeIn(BaseModel):
    """整体保存的节点入参：id 缺省/负数 = 新建（负数为前端临时 id，后端映射真实 id）"""
    id: int | None = None
    name: str = Field(..., min_length=1, max_length=200)
    node_type: str = Field(default="device", pattern="^(device|application)$")
    host_id: int | None = None
    host_name: str = ""
    template_ids: list[int] = Field(default_factory=list)
    checks: list[dict] = Field(default_factory=list)
    app_items: list[dict] = Field(default_factory=list)  # [{itemid,key_,name}]（0019 监控项选择）
    pos_x: float = 0.0
    pos_y: float = 0.0


class BizEdgeIn(BaseModel):
    """整体保存的边入参：source 依赖 target；source/target 可为同批负数临时 id"""
    id: int | None = None
    source_id: int
    target_id: int
    strength: str = Field(default="strong", pattern="^(strong|weak)$")
    item_links: list[dict] = Field(default_factory=list)  # [{source_key,target_key}]；空=节点级关联
    source_side: str | None = Field(default=None, pattern="^(top|right|bottom|left)$")  # 连接点边；空=自动
    target_side: str | None = Field(default=None, pattern="^(top|right|bottom|left)$")
    style: dict | None = None  # 线条样式 {shape,color,width,dash}；空=默认


class BizChainSave(BaseModel):
    """整体保存：未提供的链级字段保留；nodes/edges 全量 diff（未出现的旧节点/边删除）"""
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    critical: bool | None = None
    sort_order: int | None = None
    root_node_ids: list[int] | None = None
    nodes: list[BizNodeIn] = Field(default_factory=list)
    edges: list[BizEdgeIn] = Field(default_factory=list)


class BizNodeStateOut(BaseModel):
    """节点现算状态（传播引擎输出）"""
    base: str = "unknown"
    final: str = "unknown"
    blame_path: list[int] = Field(default_factory=list)
    score: float | None = None


class BizChainStatusOut(BaseModel):
    """链现算状态（服务状态 = 根节点最严重者）"""
    status: str = "unknown"
    score: float | None = None
    blame_node_id: int | None = None
    blame_path: list[int] = Field(default_factory=list)


class BizNodeOut(BaseModel):
    """节点出参：定义 + 现算状态"""
    id: int
    chain_id: int
    name: str
    node_type: str
    host_id: int | None = None
    host_name: str = ""
    template_ids: list[int] = Field(default_factory=list)
    checks: list[dict] = Field(default_factory=list)
    app_items: list[dict] = Field(default_factory=list)
    pos_x: float = 0.0
    pos_y: float = 0.0
    state: BizNodeStateOut = Field(default_factory=BizNodeStateOut)


class BizEdgeOut(BaseModel):
    """依赖边出参"""
    id: int
    chain_id: int
    source_id: int
    target_id: int
    strength: str
    item_links: list[dict] = Field(default_factory=list)
    source_side: str | None = None
    target_side: str | None = None
    style: dict | None = None


class BizChainOut(BaseModel):
    """链列表出参：定义 + 节点数 + 现算状态"""
    id: int
    name: str
    description: str = ""
    critical: bool = False
    sort_order: int = 0
    root_node_ids: list[int] = Field(default_factory=list)
    node_count: int = 0
    status: BizChainStatusOut = Field(default_factory=BizChainStatusOut)


class BizChainDetail(BizChainOut):
    """链详情出参：列表字段 + 节点/边全量"""
    nodes: list[BizNodeOut] = Field(default_factory=list)
    edges: list[BizEdgeOut] = Field(default_factory=list)
