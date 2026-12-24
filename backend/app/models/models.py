"""巡检系统数据模型

所有表使用 patrol_ 前缀，部署在 Zabbix 的 PostgreSQL 数据库中，
与 Zabbix 自身数据完全隔离。
"""

from datetime import datetime

from sqlalchemy import (
    Column, Integer, String, Text, Float, Boolean, DateTime, Date,
    JSON, ForeignKey, Enum as SAEnum, UniqueConstraint, LargeBinary, Index,
    BigInteger, text,
)
from sqlalchemy.orm import relationship

from app.database import Base

import enum


# ─── 枚举 ───────────────────────────────────────────────

class CheckType(str, enum.Enum):
    """检查项类型"""
    CPU_USAGE = "cpu_usage"
    CPU_LOAD = "cpu_load"
    MEMORY_USAGE = "memory_usage"
    MEMORY_AVAILABLE = "memory_available"
    DISK_USAGE = "disk_usage"
    DISK_IO = "disk_io"
    NETWORK_IN = "network_in"
    NETWORK_OUT = "network_out"
    PORT_CHECK = "port_check"
    SERVICE_STATUS = "service_status"
    SSL_EXPIRY = "ssl_expiry"
    PING_LOSS = "ping_loss"
    PING_RESPONSE = "ping_response"
    SYSTEM_UPTIME = "system_uptime"
    LOG_ERROR_COUNT = "log_error_count"
    CUSTOM_ITEM = "custom_item"


class CheckOperator(str, enum.Enum):
    """阈值比较运算符"""
    GT = "gt"       # 大于
    LT = "lt"       # 小于
    GTE = "gte"     # 大于等于
    LTE = "lte"     # 小于等于
    EQ = "eq"       # 等于
    NEQ = "neq"     # 不等于


class Severity(str, enum.Enum):
    """检查结果严重级别"""
    HEALTHY = "healthy"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"
    UNKNOWN = "unknown"


class TaskStatus(str, enum.Enum):
    """任务执行状态"""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ScheduleType(str, enum.Enum):
    """调度类型"""
    CRON = "cron"
    INTERVAL = "interval"
    ONCE = "once"


# ─── 巡检模板 ───────────────────────────────────────────

class InspectionTemplate(Base):
    """巡检模板：定义检查范围和内容"""
    __tablename__ = "patrol_inspection_templates"
    __table_args__ = {"schema": "public", "comment": "巡检模板"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(200), nullable=False, comment="模板名称")
    business_group = Column(String(100), nullable=False, default="", server_default="", comment="业务组")
    description = Column(Text, default="", comment="模板描述")
    host_group_ids = Column(JSON, nullable=False, comment="目标主机组ID列表 [1,2,3]")
    host_group_names = Column(JSON, nullable=True, comment="主机组名称（缓存，便于展示）")
    host_ids = Column(JSON, nullable=True, comment="选中的具体主机ID列表，为空时检查主机组下全部主机")
    host_names = Column(JSON, nullable=True, comment="选中主机名缓存，便于展示")
    host_count = Column(Integer, default=0, comment="需巡检设备数量")
    checks = Column(JSON, nullable=False, comment="检查项配置列表")
    # checks 格式:
    # [{
    #   "type": "cpu_usage",
    #   "name": "CPU 使用率",
    #   "item_key": "system.cpu.util",
    #   "params": {},  # 可选参数（如磁盘检查的挂载点）
    #   "warning": {"operator": "gt", "value": 80},
    #   "error": {"operator": "gt", "value": 90},
    #   "enabled": True,
    #   "trend_analysis": False
    # }, ...]

    weight_config = Column(JSON, nullable=True, comment="评分权重配置")
    # weight_config 格式:
    # {
    #   "dimensions": {
    #     "availability": {"weight": 30, "label": "可用性"},
    #     "performance": {"weight": 20, "label": "性能"},
    #     "capacity": {"weight": 20, "label": "容量"},
    #     "hardware": {"weight": 20, "label": "硬件健康"},
    #     "alert": {"weight": 10, "label": "告警状态"}
    #   },
    #   "deductions": {"healthy": 0, "warning": 10, "error": 25, "critical": 50, "unknown": 5}
    # }

    enabled = Column(Boolean, default=True, comment="是否启用")
    created_by = Column(String(100), default="", comment="创建者")
    created_at = Column(DateTime, default=datetime.now, comment="创建时间")
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, comment="更新时间")


class ScheduleJob(Base):
    """定时任务调度配置"""
    __tablename__ = "patrol_schedule_jobs"
    __table_args__ = {"schema": "public", "comment": "定时任务调度"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(200), nullable=False, comment="任务名称")
    template_id = Column(Integer, ForeignKey("public.patrol_inspection_templates.id"), nullable=True, comment="关联模板ID（综合报告调度行该列为空）")
    kind = Column(String(30), nullable=False, default="inspection", server_default="inspection", comment="调度类型: inspection / digest_weekly / digest_monthly")
    # 汇总分析计划 v1.5.0：计划保存时自动维护的执行任务携带 plan_id；手工/存量任务为 NULL。
    # 注意：notify_*/report_* 列自 v1.5.0 计内已废弃（由迁移 0014 删除），新代码一律不得读写。
    plan_id = Column(Integer, ForeignKey("public.patrol_report_plans.id"), index=True, nullable=True, comment="所属汇总分析计划（NULL=手工/存量任务）")
    schedule_type = Column(SAEnum(ScheduleType, native_enum=False), default=ScheduleType.CRON, comment="调度类型")
    cron_expression = Column(String(100), default="0 8 * * *", comment="cron 表达式（默认每天早上8点）")
    interval_seconds = Column(Integer, default=3600, comment="间隔秒数（interval 类型时使用）")
    run_at = Column(DateTime, nullable=True, comment="单次执行时间（once 类型时使用）")
    enabled = Column(Boolean, default=True, comment="是否启用")
    retire_pending = Column(Boolean, nullable=False, default=False, server_default="false",
                             comment="旧执行任务：再运行一个周期后自动停用")
    last_run_at = Column(DateTime, nullable=True, comment="上次执行时间")
    next_run_at = Column(DateTime, nullable=True, comment="下次执行时间")
    created_at = Column(DateTime, default=datetime.now, comment="创建时间")
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, comment="更新时间")
    last_run_status = Column(String(20), nullable=True, default=None, comment="上次执行结果: success/failed")
    last_run_error = Column(Text, nullable=True, comment="上次执行错误信息")

    template = relationship("InspectionTemplate")


# ─── 巡检执行记录 ───────────────────────────────────────

class InspectionTask(Base):
    """巡检执行任务记录"""
    __tablename__ = "patrol_inspection_tasks"
    __table_args__ = {"schema": "public", "comment": "巡检执行记录"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    # v1.9.1：template_id 可空 + ON DELETE SET NULL —— 删除模板保留全部历史任务
    # （历史展示依赖冗余的 template_name 快照，见迁移 0016）
    template_id = Column(
        Integer, ForeignKey("public.patrol_inspection_templates.id", ondelete="SET NULL"),
        nullable=True, comment="关联模板ID（模板删除后置 NULL，历史保留）",
    )
    template_name = Column(String(200), nullable=False, comment="模板名称（冗余，便于查询）")
    scope = Column(String(20), nullable=False, default="device", comment="巡检范围：device=设备模板 / business=业务链")
    chain_id = Column(Integer, ForeignKey("public.patrol_biz_chains.id", ondelete="SET NULL"),
                      nullable=True, comment="业务链ID（scope=business）")
    plan_id = Column(Integer, ForeignKey("public.patrol_report_plans.id", ondelete="SET NULL"),
                     index=True, nullable=True, comment="归属汇总分析计划（M10）")
    schedule_job_id = Column(Integer, ForeignKey("public.patrol_schedule_jobs.id"), nullable=True, comment="触发此任务的调度ID")
    status = Column(SAEnum(TaskStatus, native_enum=False), default=TaskStatus.PENDING, comment="执行状态")
    trigger_type = Column(String(20), default="manual", comment="触发方式: manual / scheduled")
    started_at = Column(DateTime, nullable=True, comment="开始时间")
    finished_at = Column(DateTime, nullable=True, comment="完成时间")
    duration_seconds = Column(Float, nullable=True, comment="执行耗时（秒）")
    error_message = Column(Text, nullable=True, comment="错误信息")

    # 汇总统计（巡检完成后更新）
    score_detail = Column(JSON, nullable=True, comment="五维评分明细、覆盖率、强制降级原因")
    total_hosts = Column(Integer, default=0, comment="本次巡检主机数")
    total_checks = Column(Integer, default=0, comment="本次检查总数")
    healthy_count = Column(Integer, default=0, comment="健康项数")
    warning_count = Column(Integer, default=0, comment="告警项数")
    error_count = Column(Integer, default=0, comment="错误项数")
    critical_count = Column(Integer, default=0, comment="严重项数")
    overall_score = Column(Float, nullable=True, comment="综合健康度评分(0-100)")
    ai_overview = Column(Text, nullable=True, comment="单次巡检 AI 概览（HTML片段；失败时静态汇总）")


    created_at = Column(DateTime, default=datetime.now, comment="创建时间")

    template = relationship("InspectionTemplate")
    schedule_job = relationship("ScheduleJob")
    results = relationship("InspectionResult", back_populates="task", cascade="all, delete-orphan")


class InspectionResult(Base):
    """单次巡检的单项检查结果"""
    __tablename__ = "patrol_inspection_results"
    __table_args__ = {"schema": "public", "comment": "巡检单项检查结果"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(Integer, ForeignKey("public.patrol_inspection_tasks.id"), nullable=False, comment="关联任务ID")
    node_id = Column(Integer, ForeignKey("public.patrol_biz_nodes.id", ondelete="SET NULL"),
                     nullable=True, comment="业务链节点ID（业务巡检结果归属）")
    host_id = Column(Integer, nullable=False, comment="Zabbix 主机ID")
    host_name = Column(String(200), nullable=False, comment="主机名称")
    host_ip = Column(String(50), default="", comment="主机IP")
    host_group_id = Column(Integer, nullable=True, comment="主机组ID")
    check_type = Column(String(50), nullable=False, comment="检查类型")
    check_name = Column(String(200), nullable=False, comment="检查项名称")
    item_key = Column(String(512), default="", comment="Zabbix 监控项 key")
    item_id = Column(Integer, nullable=True, comment="Zabbix 监控项ID")
    instance = Column(String(200), nullable=True, comment="实例标签（分区/设备/网卡）")

    # 采集值
    current_value = Column(String(200), default="", comment="当前值")
    raw_value = Column(Float, nullable=True, comment="数值（可用于计算）")
    unit = Column(String(50), default="", comment="单位")

    # 阈值判断
    severity = Column(SAEnum(Severity, native_enum=False), default=Severity.HEALTHY, comment="严重级别")
    warning_threshold = Column(String(100), default="", comment="告警阈值描述")
    error_threshold = Column(String(100), default="", comment="错误阈值描述")
    operator = Column(String(10), default="", comment="比较运算符")

    # 五维评分归属（评分完成后回填，支持追溯）
    dimension = Column(String(20), nullable=True, comment="评分维度: availability/performance/capacity/hardware/alert")
    deduction = Column(Float, nullable=True, comment="该结果扣分")

    # 趋势分析
    trend_value = Column(Float, nullable=True, comment="趋势值（基线对比）")
    trend_deviation = Column(Float, nullable=True, comment="偏离幅度（标准差倍数）")
    has_anomaly = Column(Boolean, default=False, comment="是否存在异常")
    anomaly_detail = Column(JSON, nullable=True, comment="异常详情")

    # 额外数据
    detail = Column(JSON, nullable=True, comment="扩展信息（如磁盘分区详情）")
    checked_at = Column(DateTime, default=datetime.now, comment="检查时间")

    task = relationship("InspectionTask", back_populates="results")


class TrendRisk(Base):
    """七类趋势风险结果（含预测来源/算法/回退原因等溯源信息）。"""
    __tablename__ = "patrol_trend_risks"
    __table_args__ = {"schema": "public", "comment": "趋势风险分析结果"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(Integer, ForeignKey("public.patrol_inspection_tasks.id", ondelete="SET NULL"),
                     nullable=True, comment="关联巡检任务ID")
    template_id = Column(Integer, nullable=True, comment="巡检模板ID")
    template_name = Column(String(200), default="", comment="巡检模板名称")
    host_id = Column(Integer, nullable=True, comment="Zabbix 主机ID")
    host_name = Column(String(200), default="", comment="主机名称")
    host_ip = Column(String(50), default="", comment="主机IP")
    check_type = Column(String(50), default="", comment="检查类型")
    check_name = Column(String(200), default="", comment="检查项名称")
    item_id = Column(Integer, nullable=True, comment="Zabbix 监控项ID")
    item_key = Column(String(512), default="", comment="Zabbix 监控项 key")
    instance = Column(String(200), nullable=True, comment="实例标签")
    trend_type = Column(String(50), default="", comment="七类趋势类型")
    trend_label = Column(String(100), default="", comment="趋势类型中文名")
    risk_level = Column(String(20), default="ok", comment="ok/notice/warning/critical")
    current_value = Column(Float, nullable=True, comment="当前值")
    threshold = Column(Float, nullable=True, comment="判定阈值")
    forecast_value = Column(Float, nullable=True, comment="预测值")
    timeleft_days = Column(Float, nullable=True, comment="预计耗尽/越限天数")
    source = Column(String(30), default="local", comment="zabbix_native/local")
    algorithm = Column(String(50), default="", comment="算法/原生函数")
    native_function = Column(String(50), nullable=True, comment="命中的 Zabbix 原生函数")
    fallback_reason = Column(Text, nullable=True, comment="回退原因")
    confidence = Column(Float, nullable=True, comment="置信度 0~1")
    backtest_mape = Column(Float, nullable=True, comment="回测 MAPE")
    data_points = Column(Integer, default=0, comment="参与分析数据点数")
    quality = Column(JSON, nullable=True, comment="数据质量（完整度/窗口）")
    details = Column(JSON, nullable=True, comment="扩展详情")
    detected_at = Column(DateTime, default=datetime.now, comment="检测时间")
    created_at = Column(DateTime, default=datetime.now, comment="创建时间")


# ─── 通知渠道 ───────────────────────────────────────────

class NotifyChannel(Base):
    """通知渠道配置"""
    __tablename__ = "patrol_notify_channels"
    __table_args__ = {"schema": "public", "comment": "通知渠道配置"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(200), nullable=False, comment="渠道名称")
    channel_type = Column(String(50), nullable=False, comment="类型: wechat / dingtalk / email")
    config = Column(JSON, nullable=False, comment="配置（webhook URL / SMTP 等）")
    enabled = Column(Boolean, default=True, comment="是否启用")
    created_at = Column(DateTime, default=datetime.now, comment="创建时间")


class SystemSetting(Base):
    """系统设置（键值对）"""
    __tablename__ = "patrol_settings"
    __table_args__ = {"schema": "public", "comment": "系统设置"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    key = Column(String(100), unique=True, nullable=False, comment="配置键")
    # 注意：value 必须支持长文本（如 Logo 的 base64 data URL 可达数百 KB），
    # 故使用 Text 而非 String(500)，否则上传 Logo 会触发
    # "value too long for type character varying(500)" 的 500 错误。
    value = Column(Text, default="", comment="配置值")
    description = Column(String(200), default="", comment="配置说明")
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class LoginLog(Base):
    """登录日志"""
    __tablename__ = "patrol_login_logs"
    __table_args__ = {"schema": "public", "comment": "登录日志"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(100), nullable=False, comment="登录用户")
    login_time = Column(DateTime, default=datetime.now, comment="登录时间")
    ip_address = Column(String(50), default="", comment="IP 地址")
    status = Column(String(20), default="success", comment="状态: success/failed")
    user_agent = Column(String(500), default="", comment="浏览器/客户端")
    fail_reason = Column(String(200), default="", comment="失败原因")


class PlanGroup(Base):
    """任务分组（v1.11.0）：纯组织概念，仅用于任务的归类展示。

    与执行/报告语义完全无关：组下任务数仅统计展示；组内有任务时删除被路由
    409 拒绝（前端按钮同步置灰）。任务删除/移出分组走 FK SET NULL，组不受影响。
    """
    __tablename__ = "patrol_plan_groups"
    __table_args__ = {"schema": "public", "comment": "任务分组（组织概念）"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False, unique=True, comment="分组名称（唯一）")
    description = Column(Text, default="", comment="分组描述")
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class ReportPlan(Base):
    """汇总分析计划（v1.5.0；v1.11.0 起 UI 措辞为「任务」）：面向汇报的实体。

    一个任务 = 一组巡检模板 + 多选汇总周期（每周期独立发送时刻/发送日）+ 收件人/渠道，
    可选归属一个任务分组（group_id，纯组织概念）；
    保存时自动为每个关联模板维护执行任务（ScheduleJob.plan_id 回填，按最高频
    已选周期编排），到点按周期轨汇总生成报告（DigestReport.plan_id=本任务），
    AI 整体分析仅发生在这顶层一次。设计见 docs/汇总分析计划改造方案.md。
    """
    __tablename__ = "patrol_report_plans"
    __table_args__ = {"schema": "public", "comment": "汇总分析计划"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(200), nullable=False, comment="计划名称")
    description = Column(Text, default="", comment="描述")
    template_ids = Column(JSON, nullable=False, default=list, comment="关联巡检模板ID列表（target_type=templates 时有效）")
    target_type = Column(String(20), nullable=False, default="templates", comment="巡检对象类型：templates=设备模板组 / chain=业务链")
    chain_id = Column(Integer, ForeignKey("public.patrol_biz_chains.id", ondelete="SET NULL"),
                      nullable=True, comment="业务链ID（target_type=chain 时有效）")
    group_id = Column(Integer, ForeignKey("public.patrol_plan_groups.id", ondelete="SET NULL"),
                      nullable=True, index=True, comment="所属任务分组ID（纯组织概念；NULL=未分组）")
    enabled = Column(Boolean, default=True, comment="是否启用")
    # v1.11.0 汇总周期多选：每选中的周期类型一条，各自独立发送时刻/发送日：
    # [{"type": "daily|weekly|monthly", "send_time": "HH:MM", "days": [...]}]
    # daily：days 恒空（每天）；weekly：days=0~6（0=周一）；monthly：days=1~28。
    # 各周期独立生成报告，判重仍按 UNIQUE(period_type, biz_date, plan_id)（每轨每天至多一份）；
    # 执行任务（ScheduleJob）按最高频已选周期编排（plan_service.effective_period）。
    periods = Column(JSON, nullable=False, default=list, comment="汇总周期多选 [{type,send_time,days}]")
    exec_lead_minutes = Column(Integer, default=60, comment="执行提前量（分钟）：自动排巡检 = 发送时刻 - N 分钟，多模板逐 +2min 错峰")
    notify_method = Column(String(60), default="", comment="通知渠道，逗号分隔 email/wechat/dingtalk")
    notify_target = Column(String(500), default="", comment="收件人（邮箱/群机器人目标）")
    wechat_webhook = Column(String(500), nullable=False, default="", server_default="",
                            comment="计划级企业微信 Webhook；空=回退全局配置")
    dingtalk_webhook = Column(String(500), nullable=False, default="", server_default="",
                              comment="计划级钉钉 Webhook；空=回退全局配置")
    attach_detail_excel = Column(Boolean, nullable=False, default=True, server_default="true",
                                 comment="日报邮件是否附带明细 Excel（周/月报不附带）")
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class DigestReport(Base):
    """报告实例（v1.9.0：全局综合报告仅周/月报 plan_id=0 / 计划报告 plan_id>0 × 日/周/月）。

    全局与计划报告均直接聚合 InspectionTask（v1.3.0 的子日报 child_ids 链路已废除；
    存量行的 child_ids（v1.9.0 前的每日全局日报）仅作历史钻取参考，新行恒为空）。
    """
    __tablename__ = "patrol_digest_reports"
    __table_args__ = (
        # v1.5.0 双轨：plan_id=0 为全局综合报告（管理层），>0 为计划报告（各团队）。
        # 用 0 哨兵而非 NULL：Postgres UNIQUE 不比较 NULL，NULL 会使判重失效。
        UniqueConstraint("period_type", "biz_date", "plan_id", name="uq_patrol_digest_reports_period_biz_plan"),
        {"schema": "public", "comment": "报告实例（全局/计划 × 日/周/月）"},
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    period_type = Column(String(20), index=True, comment="daily/weekly/monthly")
    plan_id = Column(Integer, nullable=False, default=0, server_default="0", index=True,
                     comment="0=全局综合报告；>0=patrol_report_plans.id 计划报告")
    plan_name = Column(String(200), nullable=True,
                       comment="生成时的计划名称快照（计划删除后仍可展示归属）")
    date_start = Column(DateTime, nullable=False, comment="统计起始")
    date_end = Column(DateTime, nullable=False, comment="统计截止")
    # 业务日期（判重唯一键，由流水线启动时确定，不随落库时刻漂移）：
    #   计划轨：一律 = 发送日（date_end.date()；v1.6.0 多发送日：同一周期内多个发送日各出一份累计报告）
    #   全局轨：weekly/monthly = 周期起始日（date_start.date()）；存量全局日报 = 触发日
    # 与 period_type、plan_id 组成 UNIQUE(period_type, biz_date, plan_id)，从库层面杜绝重复生成。
    biz_date = Column(Date, index=True, nullable=False, comment="业务日期（判重键）：计划轨=发送日；全局周/月=周期起始日")
    child_ids = Column(JSON, default=list, comment="v1.9.0 前周/月报纳入的每日全局日报ID（历史钻取）；新行恒为空")
    total_reports = Column(Integer, default=0, comment="汇总计数（语义随类型：计划报告=覆盖模板数；全局周/月报=有数据天数）")
    total_hosts = Column(Integer, default=0, comment="主机数（计划=覆盖模板主机合计；全局周/月报=单日峰值）")
    total_issues = Column(Integer, default=0, comment="问题总数（计划=覆盖模板问题合计；全局周/月报=周期内逐日累计）")
    overall_avg_score = Column(Float, nullable=True, comment="综合平均得分")
    trend_json = Column(JSON, default=list, comment="结构化快照（全局周/月报=逐日趋势序列；计划报告=模板行快照）")
    ai_overview = Column(Text, nullable=True, comment="报告层AI分析（HTML片段；计划报告/全局周月报）")
    report_html = Column(Text, nullable=True, comment="完整综合报告HTML（查看/导出/邮件正文）")
    status = Column(String(20), default="success",
                    comment="状态: success/send_failed（评审 M3：报告已生成但投递失败）")
    notify_snapshot = Column(JSON, default=list, comment="本次实际收件人快照")
    send_attempts = Column(JSON, default=list,
                           comment="投递尝试明细 [{attempt, at, sent, failed}]（含自动重试）")
    detail_task_id = Column(Integer, nullable=True,
                            comment="业务链计划报告对应的业务巡检任务ID（明细导出/附件复用）")
    # Phase 2：分类聚合数据（按 infra/service/capacity 维度，跨计划汇总）
    category_json = Column(JSON, nullable=True, comment="分类分析数据 {infra:{score,host_stats,...}, service:{...}, capacity:{...}}")
    report_json = Column(JSON, nullable=True, comment="周期/计划报告 JSON 导出快照（生成时固化）")
    created_at = Column(DateTime, default=datetime.now)


class InspectionSuggestion(Base):
    """巡检问题 AI 建议缓存"""
    __tablename__ = "patrol_inspection_suggestions"
    __table_args__ = {"schema": "public", "comment": "AI 建议缓存"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    result_id = Column(Integer, ForeignKey("public.patrol_inspection_results.id"), nullable=False, unique=True)
    suggestion = Column(Text, default="", comment="AI 生成的建议")
    detail_json = Column(JSON, nullable=True, comment="P2: AI 结构化建议 {summary,risk_level,key_findings,recommendations}")
    source = Column(String(20), default="ai", comment="ai / template")
    generated_at = Column(DateTime, default=datetime.now)


class PatrolUser(Base):
    """巡检系统本地账号（本地密码认证，不再依赖 Zabbix 登录）"""
    __tablename__ = "patrol_users"
    __table_args__ = {"schema": "public", "comment": "本地账号"}

    username = Column(String(100), primary_key=True, comment="本地登录名")
    password_hash = Column(String(255), nullable=False, default="scrypt$disabled",
                           comment="scrypt 密码哈希，占位串表示需管理员重置")
    password_version = Column(Integer, nullable=False, default=0,
                              comment="改密即踢：JWT 携带 pv，不一致则会话失效")
    must_change_password = Column(Boolean, nullable=False, default=False,
                                  comment="强制下次登录改密")
    is_active = Column(Boolean, nullable=False, default=True,
                       comment="禁用开关，False 则拒绝登录并使已登录会话失效")
    role = Column(String(20), default="viewer", comment="admin/operator/viewer")
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class AuditLog(Base):
    """敏感操作审计日志（用户管理 / 改密 / 角色变更等）"""
    __tablename__ = "patrol_audit_logs"
    __table_args__ = {"schema": "public", "comment": "审计日志"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    action = Column(String(50), nullable=False, comment="操作类型: user_create/user_delete/"
                    "role_change/password_reset/password_change/user_disable/user_enable")
    operator = Column(String(100), nullable=False, default="", comment="操作人")
    target = Column(String(100), default="", comment="目标用户")
    detail = Column(String(500), default="", comment="补充说明")
    created_at = Column(DateTime, default=datetime.now, comment="操作时间")


# ─── 业务链（业务视图 P1）─────────────────────────────────

class BizChain(Base):
    """业务链 = 业务服务的可自定义依赖图（节点 + 有向依赖边）。

    链是纯定义层，不影响模板与计划巡检；业务巡检按链编排检查并沿边传播状态。
    """
    __tablename__ = "patrol_biz_chains"
    __table_args__ = {"schema": "public", "comment": "业务链定义"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(200), nullable=False, comment="业务服务名（如 支付服务）")
    description = Column(String(500), default="", comment="业务描述")
    critical = Column(Boolean, default=False, comment="核心业务标记（报告红标/排序优先）")
    root_node_ids = Column(JSON, default=list, comment="根节点 id 列表（服务状态取根）")
    annotations = Column(JSON, default=list,
                         comment="画布注释/装饰组件列表（不参与依赖传播与巡检）")
    sort_order = Column(Integer, default=0, comment="展示顺序")
    version = Column(Integer, nullable=False, default=1, server_default="1",
                     comment="乐观锁版本（每次整体保存 +1）")
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class BizNode(Base):
    """业务链节点：单主机节点或主机群组节点。

    群组节点以 host_group_id 为巡检目标，host_id/host_name 仅作为配置基准主机快照；
    metrics 按 key_ 存储，triggers 存储 description + 关联 item key 的签名配置。
    """
    __tablename__ = "patrol_biz_nodes"
    __table_args__ = {"schema": "public", "comment": "业务链节点"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    chain_id = Column(Integer, ForeignKey("public.patrol_biz_chains.id", ondelete="CASCADE"),
                      nullable=False, comment="所属业务链")
    name = Column(String(200), nullable=False, comment="节点名")
    target_type = Column(String(20), nullable=False, default="host", server_default="host",
                         comment="目标类型：host 单主机 / host_group 主机群组")
    host_id = Column(Integer, nullable=True, comment="绑定 Zabbix 主机 ID（群组节点为配置基准主机）")
    host_name = Column(String(200), default="", comment="主机名快照（展示用）")
    host_group_id = Column(Integer, nullable=True, comment="目标主机群组 ID（群组节点）")
    host_group_name = Column(String(200), default="", comment="主机群组名快照")
    icon = Column(String(100), nullable=False, default="", server_default="",
                  comment="节点图标引用：preset:<key> / custom:<id> / 空")
    metrics = Column(JSON, default=list,
                     comment="节点监控项 [{itemid,key_,name,unit}]")
    triggers = Column(JSON, default=list,
                      comment="健康触发器 [{triggerid,description,priority,itemids,item_keys}]")
    pos_x = Column(Float, default=0, comment="画布坐标 X")
    pos_y = Column(Float, default=0, comment="画布坐标 Y")
    width = Column(Float, nullable=False, default=160, server_default="160", comment="节点宽度")
    height = Column(Float, nullable=False, default=64, server_default="64", comment="节点高度")
    style = Column(JSON, nullable=True,
                   comment="节点框样式 {fill, stroke}；空=默认")
    score_enabled = Column(Boolean, nullable=False, default=True, server_default="true",
                           comment="是否参与服务分加权平均；关闭后仍参与传播与链状态")
    propagate_enabled = Column(Boolean, nullable=False, default=True, server_default="true",
                               comment="是否参与依赖故障传播与链状态；关闭后仅展示自身状态")
    weight = Column(Float, nullable=False, default=1.0, server_default="1",
                    comment="节点评分权重（>=0；0 等同不参与评分）")


class BizIcon(Base):
    """业务画布全局共享自定义图标库。"""
    __tablename__ = "patrol_biz_icons"
    __table_args__ = {"schema": "public", "comment": "业务画布自定义图标"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False, default="", comment="图标名称")
    mime = Column(String(50), nullable=False, comment="图片 MIME")
    size = Column(Integer, nullable=False, default=0, comment="图片字节数")
    data = Column(LargeBinary, nullable=False, comment="图片二进制内容")
    created_by = Column(String(100), nullable=False, default="", comment="上传人")
    created_at = Column(DateTime, default=datetime.now, comment="上传时间")


class BizEdge(Base):
    """依赖边：source 依赖 target。强依赖故障必传播，弱依赖降级。

    item_links 非空时为监控项级关联：target 的指定项故障传导至 source 的指定项；
    空为节点级整体关联（粗粒度兜底）。
    """
    __tablename__ = "patrol_biz_edges"
    __table_args__ = {"schema": "public", "comment": "业务链依赖边"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    chain_id = Column(Integer, ForeignKey("public.patrol_biz_chains.id", ondelete="CASCADE"),
                      nullable=False, comment="所属业务链")
    source_id = Column(Integer, ForeignKey("public.patrol_biz_nodes.id", ondelete="CASCADE"),
                       nullable=False, comment="依赖方节点")
    target_id = Column(Integer, ForeignKey("public.patrol_biz_nodes.id", ondelete="CASCADE"),
                       nullable=False, comment="被依赖方节点")
    strength = Column(String(10), nullable=False, default="strong", comment="strong/weak")
    item_links = Column(JSON, default=list,
                        comment="监控项级关联 [{source_key,target_key}]；空=节点级整体关联")
    source_side = Column(String(10), nullable=True,
                         comment="源连接点边 top/right/bottom/left；空=前端按相对位置自动")
    target_side = Column(String(10), nullable=True,
                         comment="目标连接点边 top/right/bottom/left；空=前端按相对位置自动")
    style = Column(JSON, nullable=True,
                   comment="线条样式 {shape,color,rainbow,width,dash,source_endpoint,target_endpoint}；端点默认空心圆点")


class AICallLog(Base):
    """AI 调用审计与 Token 用量（P1：调用日志 + Token 用量 + 降级原因）。"""
    __tablename__ = "patrol_ai_call_logs"
    __table_args__ = {"schema": "public", "comment": "AI 调用日志（Token 用量/降级原因）"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    scene = Column(String(50), nullable=False, default="", comment="调用场景: digest/trend/overview/...")
    model = Column(String(120), nullable=False, default="", comment="模型名称")
    success = Column(Boolean, nullable=False, default=True, comment="是否成功")
    prompt_tokens = Column(Integer, nullable=False, default=0, comment="输入 Token")
    completion_tokens = Column(Integer, nullable=False, default=0, comment="输出 Token")
    total_tokens = Column(Integer, nullable=False, default=0, comment="总 Token")
    duration_ms = Column(Integer, nullable=False, default=0, comment="耗时毫秒")
    degrade_reason = Column(String(500), nullable=False, default="", comment="降级/失败原因")
    created_at = Column(DateTime, default=datetime.now, index=True, comment="调用时间")

class MCPCallLog(Base):
    """MCP 工具调用审计（P2：参数/结果脱敏后落库，可查询）。"""
    __tablename__ = "patrol_mcp_call_logs"
    __table_args__ = {"schema": "public", "comment": "MCP 工具调用审计日志"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    server = Column(String(100), nullable=False, default="", comment="MCP 服务标识")
    tool = Column(String(200), nullable=False, default="", comment="工具名")
    scene = Column(String(50), nullable=False, default="", comment="调用场景: followup/forecast/...")
    arguments = Column(JSON, nullable=True, comment="脱敏后的调用参数")
    success = Column(Boolean, nullable=False, default=True, comment="是否成功")
    error = Column(Text, nullable=True, comment="错误信息（已脱敏）")
    duration_ms = Column(Integer, nullable=False, default=0, comment="耗时毫秒")
    operator = Column(String(100), nullable=False, default="", comment="触发用户")
    created_at = Column(DateTime, default=datetime.now, index=True, comment="调用时间")


class AvailabilityProbe(Base):
    """可用率自监控探针记录（P2）。"""
    __tablename__ = "patrol_availability_probes"
    __table_args__ = {"schema": "public", "comment": "可用率自监控探针"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    target = Column(String(100), nullable=False, default="app", comment="探测目标: app/zabbix/...")
    success = Column(Boolean, nullable=False, default=True, comment="是否可用")
    latency_ms = Column(Integer, nullable=False, default=0, comment="探测耗时毫秒")
    detail = Column(Text, nullable=True, comment="探测说明/错误")
    created_at = Column(DateTime, default=datetime.now, index=True, comment="探测时间")


class MCPServer(Base):
    """MCP 服务配置（设置页维护，持久化后供追问链路动态注册工具客户端）。"""
    __tablename__ = "patrol_mcp_servers"
    __table_args__ = (
        UniqueConstraint("name", name="uq_patrol_mcp_servers_name"),
        {"schema": "public", "comment": "MCP 服务配置"},
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False, comment="服务标识（工具名前缀）")
    description = Column(String(500), nullable=False, default="", comment="说明")
    enabled = Column(Boolean, nullable=False, default=True, server_default="true", comment="是否启用")
    transport = Column(String(20), nullable=False, default="stdio", comment="stdio/http/sse")
    command = Column(String(1000), nullable=False, default="", comment="stdio 启动命令")
    args = Column(JSON, nullable=False, default=list, comment="stdio 启动参数")
    url = Column(String(2000), nullable=False, default="", comment="http/sse 服务地址")
    # headers/env 整体加密后落库（secret_box），避免鉴权信息明文存储
    headers_enc = Column(Text, nullable=False, default="", comment="加密 JSON：HTTP 请求头")
    env_enc = Column(Text, nullable=False, default="", comment="加密 JSON：stdio 环境变量")
    timeout = Column(Integer, nullable=False, default=30, server_default="30", comment="连接/调用超时（秒）")
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class CollectionCursor(Base):
    """采集游标：按模板记录最近一次成功采集的任务与时间。"""
    __tablename__ = "patrol_collection_cursors"
    __table_args__ = (
        UniqueConstraint("template_id", name="uq_patrol_collection_cursors_template"),
        {"schema": "public", "comment": "巡检采集游标"},
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    template_id = Column(Integer, ForeignKey("public.patrol_inspection_templates.id", ondelete="CASCADE"),
                         nullable=False, comment="模板 ID")
    last_task_id = Column(Integer, nullable=True, comment="最近一次成功任务 ID")
    last_collected_at = Column(DateTime, nullable=True, comment="最近一次成功采集时间")
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class CollectionRun(Base):
    """采集日志：每次增量/全量采集的执行记录。"""
    __tablename__ = "patrol_collection_runs"
    __table_args__ = {"schema": "public", "comment": "巡检采集运行日志"}

    id = Column(Integer, primary_key=True, autoincrement=True)
    trigger_type = Column(String(20), nullable=False, default="scheduled",
                          comment="触发方式: scheduled/manual")
    mode = Column(String(20), nullable=False, default="incremental",
                  comment="采集模式: incremental/full")
    template_ids = Column(JSON, nullable=True, comment="本次请求的模板 ID；空=全部启用模板")
    status = Column(String(20), nullable=False, default="running",
                    comment="running/success/failed")
    started_at = Column(DateTime, default=datetime.now, index=True)
    finished_at = Column(DateTime, nullable=True)
    collected_count = Column(Integer, nullable=False, default=0)
    skipped_count = Column(Integer, nullable=False, default=0)
    task_ids = Column(JSON, nullable=False, default=list)
    error = Column(Text, nullable=True)

class AIArtifact(Base):
    """AI 生成文件 Artifact 元数据（阶段三/四：文档与结构化表格）。"""
    __tablename__ = "patrol_ai_artifacts"
    __table_args__ = (
        Index("ix_patrol_ai_artifacts_owner_created", "owner", "created_at"),
        Index("ix_patrol_ai_artifacts_analysis", "analysis_id"),
        {"schema": "public", "comment": "AI 生成文件元数据（受控存储目录）"},
    )

    id = Column(String(40), primary_key=True, comment="Artifact 唯一 ID")
    owner = Column(String(100), nullable=False, default="", index=True, comment="所属用户")
    analysis_id = Column(String(64), nullable=False, default="", comment="所属分析 ID")
    conversation_id = Column(String(64), nullable=False, default="", comment="所属追问会话 ID")
    kind = Column(String(30), nullable=False, default="document", comment="document/spreadsheet/presentation")
    format = Column(String(20), nullable=False, comment="md/html/pdf/docx/xlsx")
    title = Column(String(200), nullable=False, default="", comment="文档标题")
    filename = Column(String(200), nullable=False, comment="展示/下载文件名")
    mime = Column(String(100), nullable=False, comment="MIME 类型")
    size_bytes = Column(Integer, nullable=False, default=0, comment="文件字节数")
    status = Column(String(20), nullable=False, default="ready", comment="ready/expired/failed")
    storage_path = Column(String(500), nullable=False, comment="受控存储根目录下的相对路径")
    preview_json = Column(JSON, nullable=False, default=dict, comment="安全预览内容 {body_html} 或 {sheets}")
    warnings_json = Column(JSON, nullable=False, default=list, comment="生成警告列表")
    created_at = Column(DateTime, default=datetime.now, index=True, comment="创建时间")
    expires_at = Column(DateTime, nullable=True, index=True, comment="过期时间")


class PatrolFaultCase(Base):
    """巡检故障单：单个巡检检查项的故障周期与处置记录。"""
    __tablename__ = "patrol_fault_cases"
    __table_args__ = (
        Index("ix_patrol_fault_cases_source_key", "source_key"),
        Index("ix_patrol_fault_cases_status", "status"),
        Index("ix_patrol_fault_cases_closed_at", "closed_at"),
        Index("ux_patrol_fault_cases_active_key", "source_key", unique=True,
              postgresql_where=text("closed_at IS NULL"),
              sqlite_where=text("closed_at IS NULL")),
        {"schema": "public", "comment": "巡检故障单（处置生命周期）"},
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    source_key = Column(String(400), nullable=False, comment="稳定身份键 host_id:item_key:instance")
    host_id = Column(Integer, nullable=True, comment="Zabbix 主机ID")
    host_name = Column(String(200), nullable=False, default="", comment="主机名称")
    check_name = Column(String(200), nullable=False, default="", comment="检查项名称")
    item_key = Column(String(512), nullable=False, default="", comment="监控项 key")
    instance = Column(String(200), nullable=False, default="", comment="实例标签")
    title = Column(String(500), nullable=False, default="", comment="问题描述快照")
    severity = Column(String(20), nullable=False, default="warning", comment="severity: warning/error/critical")
    current_value = Column(String(200), nullable=False, default="", comment="最近异常值")
    first_seen_at = Column(DateTime, nullable=False, default=datetime.now, comment="首次异常时间")
    last_seen_at = Column(DateTime, nullable=False, default=datetime.now, comment="最近异常时间")
    recovered_at = Column(DateTime, nullable=True, comment="恢复健康时间")
    closed_at = Column(DateTime, nullable=True, comment="结单时间；NULL=活跃")
    status = Column(String(20), nullable=False, default="pending",
                    comment="pending/disposing/pending_recovery/handled/recovered_unhandled/dismissed")
    owner = Column(String(100), nullable=False, default="", comment="处置人")
    root_cause = Column(String(1000), nullable=False, default="", comment="根因")
    action = Column(String(2000), nullable=False, default="", comment="处置措施")
    verify_note = Column(String(1000), nullable=False, default="", comment="验证说明")
    disposed_at = Column(DateTime, nullable=True, comment="登记处置时间")
    close_reason = Column(String(30), nullable=False, default="", comment="auto_handled/manual/dismissed")
    prev_case_id = Column(Integer, nullable=True, comment="上一故障周期ID（复发关联）")
    created_at = Column(DateTime, default=datetime.now, comment="创建时间")
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, comment="更新时间")


class PatrolFaultLog(Base):
    """巡检故障单处置时间线（只追加）。"""
    __tablename__ = "patrol_fault_logs"
    __table_args__ = (
        Index("ix_patrol_fault_logs_case_id", "case_id"),
        {"schema": "public", "comment": "巡检故障单处置时间线"},
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    case_id = Column(Integer, ForeignKey("public.patrol_fault_cases.id", ondelete="CASCADE"),
                     nullable=False, comment="故障单ID")
    at = Column(DateTime, nullable=False, default=datetime.now, comment="发生时间")
    actor = Column(String(100), nullable=False, default="", comment="操作人")
    kind = Column(String(30), nullable=False, default="", comment="created/disposed/updated/recovered/closed/dismissed/reopened")
    detail = Column(Text, nullable=False, default="", comment="详情")


class ZabbixRecoveryEvent(Base):
    """Zabbix 已恢复事件本地只读镜像（用于超过 7 天的历史查询）。"""
    __tablename__ = "zabbix_recovery_events"
    __table_args__ = (
        Index("ix_zabbix_recovery_events_recovery_clock", "recovery_clock"),
        Index("ix_zabbix_recovery_events_triggerid", "triggerid"),
        {"schema": "public", "comment": "Zabbix 已恢复事件历史镜像"},
    )

    recovery_eventid = Column(String(40), primary_key=True, comment="恢复事件ID")
    problem_eventid = Column(String(40), nullable=True, comment="对应问题事件ID")
    triggerid = Column(String(40), nullable=False, default="", comment="触发器ID")
    name = Column(String(500), nullable=False, default="", comment="问题名称快照")
    severity = Column(Integer, nullable=False, default=0, comment="Zabbix 严重度 0-5")
    problem_clock = Column(BigInteger, nullable=True, comment="问题发生时间（Unix秒）")
    recovery_clock = Column(BigInteger, nullable=False, default=0, comment="恢复时间（Unix秒）")
    duration_seconds = Column(Integer, nullable=True, comment="持续秒数；未知为空")
    acknowledged = Column(Boolean, nullable=False, default=False, comment="问题是否已确认")
    hosts = Column(JSON, nullable=False, default=list, comment="影响主机快照")
    host_group_ids = Column(JSON, nullable=False, default=list, comment="主机组ID快照")
    synced_at = Column(DateTime, nullable=False, default=datetime.now, comment="同步时间")


class ZabbixSyncState(Base):
    """Zabbix 恢复历史同步状态（单行 id=1）。"""
    __tablename__ = "zabbix_sync_state"
    __table_args__ = (
        {"schema": "public", "comment": "Zabbix 恢复历史同步状态"},
    )

    id = Column(Integer, primary_key=True, comment="固定为1")
    cursor_clock = Column(BigInteger, nullable=False, default=0, comment="下次增量起点（Unix秒）")
    backfill_done = Column(Boolean, nullable=False, default=False, comment="首次回溯是否完成")
    status = Column(String(20), nullable=False, default="idle", comment="idle/syncing/error")
    last_error = Column(Text, nullable=True, comment="最近错误")
    last_synced_at = Column(DateTime, nullable=True, comment="最后成功同步时间")
    lease_until = Column(DateTime, nullable=True, comment="同步租约到期时间")
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, comment="更新时间")
