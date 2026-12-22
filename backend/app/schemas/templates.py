"""主机与巡检模板 Schema"""

import math
from datetime import datetime
from pydantic import BaseModel, Field, field_validator, model_validator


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


SCORE_DIMENSIONS = {"availability", "performance", "capacity", "hardware", "alert"}
DEDUCTION_KEYS = {"healthy", "warning", "error", "critical", "unknown"}


class WeightConfig(BaseModel):
    """五维权重与扣分规则配置"""
    dimensions: dict = Field(
        default_factory=lambda: {
            "availability": {"weight": 30, "label": "可用性"},
            "performance": {"weight": 20, "label": "性能"},
            "capacity": {"weight": 20, "label": "容量"},
            "hardware": {"weight": 20, "label": "硬件健康"},
            "alert": {"weight": 10, "label": "告警状态"},
        }
    )
    deductions: dict = Field(
        default_factory=lambda: {
            "healthy": 0, "warning": 10, "error": 25, "critical": 50, "unknown": 5,
        }
    )

    @model_validator(mode="after")
    def _check_dimensions(self):
        dims = self.dimensions
        if not isinstance(dims, dict) or set(dims) != SCORE_DIMENSIONS:
            raise ValueError("评分维度必须包含 availability / performance / capacity / hardware / alert")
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
        for key, val in (self.deductions or {}).items():
            if key not in DEDUCTION_KEYS:
                raise ValueError(f"未知扣分级别: {key}")
            if isinstance(val, bool) or not isinstance(val, (int, float)) or val < 0 or not math.isfinite(val):
                raise ValueError(f"{key} 扣分必须为非负数")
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
