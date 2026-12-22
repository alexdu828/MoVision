"""业务链 Schema"""

from datetime import datetime
from pydantic import BaseModel, Field, field_validator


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
    score_enabled: bool = True  # 是否参与服务分加权平均
    propagate_enabled: bool = True  # 是否参与依赖故障传播与链状态
    weight: float = Field(default=1.0, ge=0)  # 服务分加权平均权重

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
    style: dict | None = None  # {shape,color,rainbow,width,dash,source_endpoint,target_endpoint}；端点默认 hollow-circle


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
    score_enabled: bool = True
    propagate_enabled: bool = True
    weight: float = 1.0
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
    score_enabled: bool = True
    propagate_enabled: bool = True
    weight: float = 1.0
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
    status_error: str | None = None


class BizChainDetail(BizChainOut):
    """链详情出参：列表字段 + 节点/边/注释组件全量"""
    nodes: list[BizNodeOut] = Field(default_factory=list)
    edges: list[BizEdgeOut] = Field(default_factory=list)
    annotations: list[BizAnnotation] = Field(default_factory=list)
