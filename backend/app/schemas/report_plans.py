"""汇总分析计划与任务分组 Schema"""

from datetime import datetime
from pydantic import BaseModel, Field, field_validator, model_validator


VALID_PLAN_PERIODS = ("daily", "weekly", "monthly")
VALID_NOTIFY_METHODS = {"email", "wechat", "dingtalk", ""}


class PeriodConfig(BaseModel):
    """单个汇总周期配置（v1.11.0 多选）：每个选中周期独立发送时刻/发送日。

    字段级校验保持宽容（ReportPlanOut 继承使用，须能序列化历史/孤儿行）；
    「weekly/monthly 至少 1 个发送日」「按类型限定 days 范围」等强约束仅在
    入参侧 check_periods_strict（Create 校验器与 Update 路由共用）执行。
    """
    type: str = Field(..., description="周期类型：daily/weekly/monthly")
    send_time: str = "08:00"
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
    target_type: str = Field(default="templates", pattern="^(templates|chain|all)$", description="巡检对象：templates=设备模板组 / chain=业务链 / all=全部启用模板")
    chain_id: int | None = Field(default=None, gt=0, description="业务链ID（target_type=chain 时必填）")
    group_id: int | None = Field(default=None, gt=0, description="所属任务分组ID（NULL=未分组；纯组织概念）")
    periods: list[PeriodConfig] = Field(default_factory=list,
                                        description="汇总周期（多选）：daily/weekly/monthly 各自独立发送时刻与发送日")
    exec_lead_minutes: int = Field(60, ge=5, le=720)
    notify_method: str = ""
    notify_target: str = Field("", max_length=500)   # 对齐列 String(500)，超长 422 而非 DataError 500
    wechat_webhook: str = Field("", max_length=500, description="计划级企业微信 Webhook；空=全局配置")
    dingtalk_webhook: str = Field("", max_length=500, description="计划级钉钉 Webhook；空=全局配置")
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
        elif self.target_type == "templates" and not self.template_ids:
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
    target_type: str | None = Field(default=None, pattern="^(templates|chain|all)$")
    chain_id: int | None = Field(default=None, gt=0)
    group_id: int | None = Field(default=None, gt=0)   # 传入即替换（显式 null = 移出分组）
    periods: list[PeriodConfig] | None = None          # 传入即整体替换；强校验在路由层转 400
    exec_lead_minutes: int | None = Field(None, ge=5, le=720)
    notify_method: str | None = None
    notify_target: str | None = Field(None, max_length=500)
    wechat_webhook: str | None = Field(None, max_length=500)
    dingtalk_webhook: str | None = Field(None, max_length=500)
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
