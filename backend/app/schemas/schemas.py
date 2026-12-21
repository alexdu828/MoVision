"""Pydantic 请求/响应 Schema 定义"""

import math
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

THRESHOLD_OPERATORS = {"gt", "lt", "gte", "lte", "eq", "ne"}


class CheckItemSchema(BaseModel):
    """检查项配置"""
    type: str = Field(..., min_length=1, description="检查类型 e.g. cpu_usage")
    name: str = Field(..., min_length=1, max_length=200, description="检查项显示名称")
    item_key: str = Field(default="", description="Zabbix 监控项 key")
    unit: str = Field(default="", description="显示单位，留空则自动从 Zabbix 获取")
    params: dict = Field(default_factory=dict, description="额外参数")
    value_map: list[dict[str, str]] | None = Field(default=None, description="值映射，如 [{\"value\":\"0\",\"label\":\"离线\"},{\"value\":\"1\",\"label\":\"在线\"}]")
    warning: dict | None = Field(default=None, description="告警阈值配置")
    error: dict | None = Field(default=None, description="严重阈值配置")
    enabled: bool = True
    trend_analysis: bool = False
    matched_items: list[str] | None = Field(default=None, description="选中的匹配实例列表（instance 标签）；null=不筛选，[]=显式不选任何实例")

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("检查项显示名称不能为空")
        return v

    @field_validator("warning", "error")
    @classmethod
    def _check_threshold(cls, v):
        if v is None:
            return v
        if not isinstance(v, dict):
            raise ValueError("阈值配置必须为对象")
        op = v.get("operator", "gt")
        if op not in THRESHOLD_OPERATORS:
            raise ValueError(f"不支持的阈值运算符: {op}")
        val = v.get("value")
        if val is None:
            return v
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
            raise ValueError("阈值必须为有限数字")
        return v


class WeightConfig(BaseModel):
    """权重配置"""
    dimensions: dict = Field(
        default_factory=lambda: {
            "infra": {"weight": 40, "label": "基础设施"},
            "service": {"weight": 40, "label": "服务可用性"},
            "capacity": {"weight": 20, "label": "容量风险"},
        }
    )

    @model_validator(mode="after")
    def _check_dimensions(self):
        dims = self.dimensions
        if not isinstance(dims, dict) or set(dims) != {"infra", "service", "capacity"}:
            raise ValueError("评分维度必须包含 infra / service / capacity")
        total = 0.0
        for key, cfg in dims.items():
            if not isinstance(cfg, dict):
                raise ValueError(f"维度 {key} 配置必须为对象")
            weight = cfg.get("weight")
            if isinstance(weight, bool) or not isinstance(weight, (int, float)) or weight < 0 or not math.isfinite(weight):
                raise ValueError(f"维度 {key} 权重必须为非负数")
            total += weight
        if abs(total - 100) > 1e-6:
            raise ValueError("评分权重总和必须为 100")
        return self


class TemplateCreate(BaseModel):
    """创建巡检模板"""
    name: str = Field(..., min_length=1, max_length=200)
    business_group: str = Field(..., min_length=1, max_length=100)
    description: str = ""
    host_group_ids: list[int] = Field(..., min_length=1)
    host_ids: list[int] = Field(default_factory=list, description="选中的具体主机ID，为空时检查全部主机")
    checks: list[CheckItemSchema] = Field(..., min_length=1)
    weight_config: WeightConfig | None = None
    enabled: bool = True

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("模板名称不能为空")
        return v

    @field_validator("business_group")
    @classmethod
    def _strip_business_group(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("业务组不能为空")
        return v


class TemplateUpdate(BaseModel):
    """更新巡检模板（非空字段显式传 null 一律拒绝，避免写坏 NOT NULL 列）"""
    name: str | None = Field(default=None, min_length=1, max_length=200)
    business_group: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = None
    host_group_ids: list[int] | None = Field(default=None, min_length=1)
    host_ids: list[int] | None = None
    checks: list[CheckItemSchema] | None = Field(default=None, min_length=1)
    weight_config: WeightConfig | None = None
    enabled: bool | None = None

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v):
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("模板名称不能为空")
        return v

    @field_validator("business_group")
    @classmethod
    def _strip_business_group(cls, v):
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("业务组不能为空")
        return v

    @model_validator(mode="after")
    def _reject_explicit_null(self):
        for field in ("name", "business_group", "description", "host_group_ids", "checks", "enabled"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} 不能为 null")
        return self


class TemplateOut(BaseModel):
    """巡检模板输出"""
    id: int
    name: str
    business_group: str = ""
    description: str
    host_group_ids: list[int]
    host_group_names: list[str] | None = None
    host_ids: list[int] | None = None
    host_names: list[str] | None = None
    host_count: int = 0
    schedule_names: list[str] = Field(default_factory=list)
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
    template_id: int | None = None
    kind: str = "inspection"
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


class PeriodConfig(BaseModel):
    """单个汇总周期配置（v1.11.0 多选）：每个选中周期独立发送时刻/发送日。

    字段级校验保持宽容（ReportPlanOut 继承使用，须能序列化历史/孤儿行）；
    「weekly/monthly 至少 1 个发送日」「按类型限定 days 范围」等强约束仅在
    入参侧 check_periods_strict（Create 校验器与 Update 路由共用）执行。
    """
    type: str = Field(..., description="周期类型：daily/weekly/monthly")
    send_time: str = "18:30"
    days: list[int] = Field(default_factory=list,
                            description="发送日：weekly=0~6（0=周一）、monthly=1~28；daily 恒空")

    @field_validator("type")
    @classmethod
    def _check_type(cls, v: str) -> str:
        if v not in VALID_PLAN_PERIODS:
            raise ValueError(f"周期类型必须为 {'/'.join(VALID_PLAN_PERIODS)}")
        return v

    @field_validator("send_time")
    @classmethod
    def _check_send_time(cls, v: str) -> str:
        import re
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v or ""):
            raise ValueError("周期发送时刻格式应为 HH:MM")
        return v

    @field_validator("days", mode="before")
    @classmethod
    def _check_days(cls, v):
        """兼容标量入参（旧 day_of_week/day_of_month 习惯），去重排序；范围校验交给 strict。"""
        if v is None or v == "":
            return []
        items = v if isinstance(v, (list, tuple)) else [v]
        try:
            return sorted({int(x) for x in items})
        except (TypeError, ValueError):
            raise ValueError("周期发送日取值非法（应为整数或整数列表）")


def check_periods_strict(periods: list[PeriodConfig]) -> None:
    """周期多选入参强校验（ReportPlanCreate 校验器与 Update 路由共用）。

    至少 1 个周期、类型不重复；weekly 发送日 0~6 非空、monthly 1~28 非空。
    校验失败抛 ValueError（Create 走 422；Update 路由转 400）。
    """
    if not periods:
        raise ValueError("至少选择 1 个汇总周期")
    seen: set = set()
    for p in periods:
        if p.type in seen:
            raise ValueError(f"周期类型重复: {p.type}")
        seen.add(p.type)
        if p.type == "weekly":
            if not p.days:
                raise ValueError("每周周期需至少选择 1 个发送日（0=周一…6=周日）")
            if any(d < 0 or d > 6 for d in p.days):
                raise ValueError("每周发送日需在 0~6 内（0=周一…6=周日）")
        if p.type == "monthly":
            if not p.days:
                raise ValueError("每月周期需至少选择 1 个发送日（1~28）")
            if any(d < 1 or d > 28 for d in p.days):
                raise ValueError("每月发送日需在 1~28 内")


class ReportPlanBase(BaseModel):
    """任务基础字段模型：模板组 + 多选汇总周期 + 任务分组 + 通知配置。"""
    name: str = Field(..., min_length=1, max_length=200)
    description: str = ""
    template_ids: list[int] = Field(default_factory=list, description="关联模板ID（target_type=templates 时至少 1 个）")
    target_type: str = Field(default="templates", pattern="^(templates|chain)$", description="巡检对象：templates=设备模板组 / chain=业务链")
    chain_id: int | None = Field(default=None, gt=0, description="业务链ID（target_type=chain 时必填）")
    group_id: int | None = Field(default=None, gt=0, description="所属任务分组ID（NULL=未分组；纯组织概念）")
    periods: list[PeriodConfig] = Field(default_factory=list,
                                        description="汇总周期（多选）：daily/weekly/monthly 各自独立发送时刻与发送日")
    exec_lead_minutes: int = Field(60, ge=5, le=720)
    notify_method: str = ""
    notify_target: str = Field("", max_length=500)   # 对齐列 String(500)，超长 422 而非 DataError 500
    attach_detail_excel: bool = Field(True, description="日报邮件是否附带明细 Excel（周/月报不附带）")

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
    """创建任务入参：在基础字段之上补充 enabled（默认启用）与巡检对象/汇总周期跨字段约束。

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

    @model_validator(mode="after")
    def _check_periods(self):
        # v1.11.0 周期多选强约束（至少 1 个、类型去重、weekly/monthly 发送日）仅入参校验
        check_periods_strict(self.periods)
        return self


class ReportPlanUpdate(BaseModel):
    """部分字段更新；periods 传入即整体替换（不合并）；template_ids 变更时后端同步重排执行任务。"""
    name: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = None
    template_ids: list[int] | None = None
    target_type: str | None = Field(default=None, pattern="^(templates|chain)$")
    chain_id: int | None = Field(default=None, gt=0)
    group_id: int | None = Field(default=None, gt=0)   # 传入即替换（显式 null = 移出分组）
    periods: list[PeriodConfig] | None = None          # 传入即整体替换；强校验在路由层转 400
    exec_lead_minutes: int | None = Field(None, ge=5, le=720)
    notify_method: str | None = None
    notify_target: str | None = Field(None, max_length=500)
    attach_detail_excel: bool | None = None
    enabled: bool | None = None

    # 与 Create 同口径校验；None（未传）直接放行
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
    group_name: str | None = None  # 所属任务分组名（路由层附带；未分组/组已不存在=None）

    model_config = {"from_attributes": True}


# ─── 任务分组（v1.11.0：纯组织概念，与执行/报告无关）──────────

class PlanGroupCreate(BaseModel):
    """创建分组入参"""
    name: str = Field(..., min_length=1, max_length=100)
    description: str = Field("", max_length=500)


class PlanGroupUpdate(BaseModel):
    """部分字段更新分组"""
    name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = Field(None, max_length=500)


class PlanGroupOut(BaseModel):
    """分组出参：task_count = 组下任务数（路由层统计；>0 时删除被 409 拒绝）"""
    id: int
    name: str
    description: str = ""
    task_count: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None


# ─── 业务链（业务视图 P1）─────────────────────────────────

class BizChainCreate(BaseModel):
    """创建业务链（空图；节点/边经整体保存写入）"""
    name: str = Field(..., min_length=1, max_length=200)
    description: str = Field(default="", max_length=500)
    critical: bool = False
    sort_order: int = 0

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("业务链名称不能为空")
        return v


class BizNodeIn(BaseModel):
    """整体保存的节点入参：id 缺省/负数 = 新建（负数为前端临时 id，后端映射真实 id）"""
    id: int | None = None
    name: str = Field(..., min_length=1, max_length=200)
    target_type: str = Field(default="host", pattern="^(host|host_group)$")
    host_id: int | None = None
    host_name: str = ""
    host_group_id: int | None = None
    host_group_name: str = Field(default="", max_length=200)
    icon: str = Field(default="", max_length=100)
    metrics: list[dict] = Field(default_factory=list)  # [{itemid,key_,name,unit}]
    triggers: list[dict] = Field(default_factory=list)  # [{triggerid,description,priority,itemids,item_keys}]
    pos_x: float = 0.0
    pos_y: float = 0.0
    width: float = Field(default=160, ge=80, le=600)
    height: float = Field(default=64, ge=48, le=320)
    style: dict | None = None  # 节点框样式 {fill, stroke}；空=默认

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("节点名称不能为空")
        return v


class BizAnnotation(BaseModel):
    """画布注释/装饰组件：仅展示，不参与依赖传播、链状态、巡检或报告计算。"""
    id: int | None = None
    type: str = Field(default="note", pattern="^(note|frame|text|divider)$")
    x: float = 0.0
    y: float = 0.0
    width: float = Field(default=240, ge=20, le=1200)
    height: float = Field(default=120, ge=12, le=800)
    title: str = Field(default="", max_length=100)
    text: str = Field(default="", max_length=2000)
    color: str = Field(default="blue", pattern="^(blue|amber|green|gray|red|purple)$")
    font_size: int = Field(default=14, ge=10, le=32)
    align: str = Field(default="left", pattern="^(left|center|right)$")


class BizEdgeIn(BaseModel):
    """整体保存的边入参：source 依赖 target；source/target 可为同批负数临时 id"""
    id: int | None = None
    source_id: int
    target_id: int
    strength: str = Field(default="strong", pattern="^(strong|weak)$")
    item_links: list[dict] = Field(default_factory=list)  # [{source_key,target_key}]；空=节点级关联
    source_side: str | None = Field(default=None, pattern="^(top|right|bottom|left)$")  # 连接点边；空=自动
    target_side: str | None = Field(default=None, pattern="^(top|right|bottom|left)$")
    style: dict | None = None  # 线条样式 {shape,color,rainbow,width,dash}；空=默认


class BizChainSave(BaseModel):
    """整体保存：未提供的链级字段保留；nodes/edges 全量 diff（未出现的旧节点/边删除）"""
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    critical: bool | None = None
    sort_order: int | None = None
    root_node_ids: list[int] | None = None
    annotations: list[BizAnnotation] | None = None
    nodes: list[BizNodeIn] = Field(default_factory=list)
    edges: list[BizEdgeIn] = Field(default_factory=list)
    version: int | None = Field(default=None, ge=1, description="客户端加载时的乐观锁版本；不一致返回 409")

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not v:
            raise ValueError("业务链名称不能为空")
        return v


class BizNodeStateOut(BaseModel):
    """节点现算状态（传播引擎输出）"""
    base: str = "unknown"
    final: str = "unknown"
    blame_path: list[int] = Field(default_factory=list)
    score: float | None = None
    group_host_count: int | None = None
    group_abnormal_hosts: list[str] = Field(default_factory=list)
    group_unknown_hosts: list[str] = Field(default_factory=list)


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
    target_type: str = "host"
    host_id: int | None = None
    host_name: str = ""
    host_group_id: int | None = None
    host_group_name: str = ""
    icon: str = ""
    metrics: list[dict] = Field(default_factory=list)
    triggers: list[dict] = Field(default_factory=list)
    pos_x: float = 0.0
    pos_y: float = 0.0
    width: float = 160
    height: float = 64
    style: dict | None = None
    state: BizNodeStateOut = Field(default_factory=BizNodeStateOut)


class BizIconOut(BaseModel):
    """业务画布自定义图标元数据（不含二进制）"""
    id: int
    name: str = ""
    mime: str
    size: int = 0
    created_by: str = ""
    created_at: datetime | None = None
    url: str = ""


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
    version: int = 1
    status: BizChainStatusOut = Field(default_factory=BizChainStatusOut)
    blame_node_name: str = ""


class BizChainDetail(BizChainOut):
    """链详情出参：列表字段 + 节点/边/注释组件全量"""
    nodes: list[BizNodeOut] = Field(default_factory=list)
    edges: list[BizEdgeOut] = Field(default_factory=list)
    annotations: list[BizAnnotation] = Field(default_factory=list)

# ─── MCP 服务配置 ─────────────────────────────────────────

class MCPServerIn(BaseModel):
    """新增/更新 MCP 服务入参。headers/env 中敏感值可传 ****** 保留原值。"""
    name: str = Field(..., min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)
    enabled: bool = True
    transport: str = Field(default="stdio", pattern="^(stdio|http|sse)$")
    command: str = Field(default="", max_length=1000)
    args: list[str] = Field(default_factory=list)
    url: str = Field(default="", max_length=2000)
    headers: dict[str, str] = Field(default_factory=dict)
    env: dict[str, str] = Field(default_factory=dict)
    timeout: int = Field(default=30, ge=1, le=300)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("服务标识不能为空")
        import re
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}", v):
            raise ValueError("服务标识仅支持字母、数字、下划线和连字符，且以字母或数字开头")
        return v

    @field_validator("command", "url", "description")
    @classmethod
    def _strip_text(cls, v: str) -> str:
        return (v or "").strip()

    @field_validator("args")
    @classmethod
    def _validate_args(cls, v: list[str]) -> list[str]:
        return [str(x) for x in (v or [])]

    @field_validator("headers", "env")
    @classmethod
    def _validate_maps(cls, v: dict[str, str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for key, val in (v or {}).items():
            k = str(key).strip()
            if not k:
                raise ValueError("键名不能为空")
            if len(k) > 200 or len(str(val)) > 8000:
                raise ValueError("键值长度超限")
            out[k] = str(val)
        return out

    @model_validator(mode="after")
    def _validate_transport(self):
        if self.transport == "stdio":
            if not self.command:
                raise ValueError("stdio 模式必须填写启动命令")
        else:
            from urllib.parse import urlparse
            parsed = urlparse(self.url)
            if not self.url or parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise ValueError("HTTP/SSE 模式必须填写合法的 http(s) 服务地址")
        return self


class MCPServerTestIn(MCPServerIn):
    """测试连接入参：携带已保存服务 id 时用库中真实密钥补齐掩码字段。"""
    id: int | None = None
