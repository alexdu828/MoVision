"""Alembic 迁移脚本模板"""
revision = "0001"
down_revision = None


from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


def upgrade():
    """创建巡检系统数据表（public schema）"""
    
    # 巡检模板
    op.create_table(
        "patrol_inspection_templates",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(200), nullable=False, comment="模板名称"),
        sa.Column("description", sa.Text(), server_default="", comment="模板描述"),
        sa.Column("host_group_ids", postgresql.JSON(), nullable=False, comment="目标主机组ID列表"),
        sa.Column("host_group_names", postgresql.JSON(), nullable=True, comment="主机组名称缓存"),
        sa.Column("host_ids", postgresql.JSON(), nullable=True, comment="选中的具体主机ID列表，为空时检查主机组下全部主机"),
        sa.Column("host_names", postgresql.JSON(), nullable=True, comment="选中主机名缓存，便于展示"),
        sa.Column("host_count", sa.Integer(), server_default="0", comment="需巡检设备数量"),
        sa.Column("checks", postgresql.JSON(), nullable=False, comment="检查项配置列表"),
        sa.Column("weight_config", postgresql.JSON(), nullable=True, comment="评分权重配置"),
        sa.Column("enabled", sa.Boolean(), server_default="true", comment="是否启用"),
        sa.Column("created_by", sa.String(100), server_default="", comment="创建者"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), comment="创建时间"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), comment="更新时间"),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
        comment="巡检模板",
    )

    # 定时任务调度
    op.create_table(
        "patrol_schedule_jobs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(200), nullable=False, comment="任务名称"),
        sa.Column("template_id", sa.Integer(), nullable=False, comment="关联模板ID"),
        sa.Column("schedule_type", sa.String(20), server_default="cron", comment="调度类型"),
        sa.Column("cron_expression", sa.String(100), server_default="0 8 * * *", comment="cron表达式"),
        sa.Column("interval_seconds", sa.Integer(), server_default="3600", comment="间隔秒数"),
        sa.Column("enabled", sa.Boolean(), server_default="true", comment="是否启用"),
        sa.Column("last_run_at", sa.DateTime(), nullable=True, comment="上次执行时间"),
        sa.Column("next_run_at", sa.DateTime(), nullable=True, comment="下次执行时间"),
        # 以下字段由 0001 一并创建（与 model 对齐；notify_method 由 0004 加宽到 60）
        sa.Column("notify_method", sa.String(20), server_default="", comment="通知方式: 逗号分隔多渠道 email/wechat/dingtalk"),
        sa.Column("notify_target", sa.String(500), server_default="", comment="通知目标: 邮箱地址或用户ID"),
        sa.Column("report_period", sa.String(20), server_default="daily", comment="生成周期性报告: daily/weekly/monthly"),
        sa.Column("report_day_of_week", sa.Integer(), server_default="0", comment="周报：周一0~周日6"),
        sa.Column("report_day_of_month", sa.Integer(), server_default="1", comment="月报：1~28号"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), comment="创建时间"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), comment="更新时间"),
        sa.ForeignKeyConstraint(["template_id"], ["public.patrol_inspection_templates.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
        comment="定时任务调度",
    )

    # 巡检任务记录
    op.create_table(
        "patrol_inspection_tasks",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("template_id", sa.Integer(), nullable=False, comment="关联模板ID"),
        sa.Column("template_name", sa.String(200), nullable=False, comment="模板名称"),
        sa.Column("schedule_job_id", sa.Integer(), nullable=True, comment="触发此任务的调度ID"),
        sa.Column("status", sa.String(20), server_default="pending", comment="执行状态"),
        sa.Column("trigger_type", sa.String(20), server_default="manual", comment="触发方式"),
        sa.Column("started_at", sa.DateTime(), nullable=True, comment="开始时间"),
        sa.Column("finished_at", sa.DateTime(), nullable=True, comment="完成时间"),
        sa.Column("duration_seconds", sa.Float(), nullable=True, comment="执行耗时"),
        sa.Column("error_message", sa.Text(), nullable=True, comment="错误信息"),
        sa.Column("total_hosts", sa.Integer(), server_default="0", comment="巡检主机数"),
        sa.Column("total_checks", sa.Integer(), server_default="0", comment="检查总数"),
        sa.Column("healthy_count", sa.Integer(), server_default="0", comment="健康项数"),
        sa.Column("warning_count", sa.Integer(), server_default="0", comment="告警项数"),
        sa.Column("error_count", sa.Integer(), server_default="0", comment="错误项数"),
        sa.Column("critical_count", sa.Integer(), server_default="0", comment="严重项数"),
        sa.Column("overall_score", sa.Float(), nullable=True, comment="综合评分"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), comment="创建时间"),
        sa.ForeignKeyConstraint(["template_id"], ["public.patrol_inspection_templates.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["schedule_job_id"], ["public.patrol_schedule_jobs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
        comment="巡检执行记录",
    )

    # 巡检单项结果
    op.create_table(
        "patrol_inspection_results",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False, comment="关联任务ID"),
        sa.Column("host_id", sa.Integer(), nullable=False, comment="主机ID"),
        sa.Column("host_name", sa.String(200), nullable=False, comment="主机名称"),
        sa.Column("host_ip", sa.String(50), server_default="", comment="主机IP"),
        sa.Column("host_group_id", sa.Integer(), nullable=True, comment="主机组ID"),
        sa.Column("check_type", sa.String(50), nullable=False, comment="检查类型"),
        sa.Column("check_name", sa.String(200), nullable=False, comment="检查项名称"),
        sa.Column("item_key", sa.String(512), server_default="", comment="监控项key"),
        sa.Column("item_id", sa.Integer(), nullable=True, comment="监控项ID"),
        sa.Column("current_value", sa.String(200), server_default="", comment="当前值"),
        sa.Column("raw_value", sa.Float(), nullable=True, comment="数值"),
        sa.Column("unit", sa.String(50), server_default="", comment="单位"),
        sa.Column("severity", sa.String(20), server_default="healthy", comment="严重级别"),
        sa.Column("warning_threshold", sa.String(100), server_default="", comment="告警阈值"),
        sa.Column("error_threshold", sa.String(100), server_default="", comment="错误阈值"),
        sa.Column("operator", sa.String(10), server_default="", comment="比较运算符"),
        sa.Column("trend_value", sa.Float(), nullable=True, comment="趋势值"),
        sa.Column("trend_deviation", sa.Float(), nullable=True, comment="偏离幅度"),
        sa.Column("has_anomaly", sa.Boolean(), server_default="false", comment="是否异常"),
        sa.Column("anomaly_detail", postgresql.JSON(), nullable=True, comment="异常详情"),
        sa.Column("detail", postgresql.JSON(), nullable=True, comment="扩展信息"),
        sa.Column("checked_at", sa.DateTime(), server_default=sa.func.now(), comment="检查时间"),
        sa.ForeignKeyConstraint(["task_id"], ["public.patrol_inspection_tasks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
        comment="巡检单项检查结果",
    )

    # 索引
    op.create_index("ix_patrol_results_task_id", "patrol_inspection_results", ["task_id"], schema="public")
    op.create_index("ix_patrol_results_host_id", "patrol_inspection_results", ["host_id"], schema="public")
    op.create_index("ix_patrol_results_severity", "patrol_inspection_results", ["severity"], schema="public")
    op.create_index("ix_patrol_tasks_template_id", "patrol_inspection_tasks", ["template_id"], schema="public")
    op.create_index("ix_patrol_tasks_status", "patrol_inspection_tasks", ["status"], schema="public")

    # 通知渠道
    op.create_table(
        "patrol_notify_channels",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(200), nullable=False, comment="渠道名称"),
        sa.Column("channel_type", sa.String(50), nullable=False, comment="类型"),
        sa.Column("config", postgresql.JSON(), nullable=False, comment="配置"),
        sa.Column("enabled", sa.Boolean(), server_default="true", comment="是否启用"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), comment="创建时间"),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
        comment="通知渠道配置",
    )

    # 系统设置
    op.create_table(
        "patrol_settings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("key", sa.String(100), nullable=False, comment="配置键"),
        sa.Column("value", sa.String(500), server_default="", comment="配置值"),
        sa.Column("description", sa.String(200), server_default="", comment="配置说明"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), comment="更新时间"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key"),
        schema="public",
        comment="系统设置",
    )

    # 登录日志
    op.create_table(
        "patrol_login_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("username", sa.String(100), nullable=False, comment="登录用户"),
        sa.Column("login_time", sa.DateTime(), server_default=sa.func.now(), comment="登录时间"),
        sa.Column("ip_address", sa.String(50), server_default="", comment="IP 地址"),
        sa.Column("status", sa.String(20), server_default="success", comment="状态: success/failed"),
        sa.Column("user_agent", sa.String(500), server_default="", comment="浏览器/客户端"),
        sa.Column("fail_reason", sa.String(200), server_default="", comment="失败原因"),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
        comment="登录日志",
    )

    # 周期性报告配置
    op.create_table(
        "patrol_periodic_reports",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(200), nullable=False, comment="报告名称"),
        sa.Column("period", sa.String(20), server_default="daily", comment="daily/weekly/monthly"),
        sa.Column("plan_ids", postgresql.JSON(), nullable=False, comment="关联巡检计划ID列表"),
        sa.Column("cron_expression", sa.String(100), server_default="0 8 * * *", comment="生成时间Cron"),
        sa.Column("compare_enabled", sa.Boolean(), server_default="true", comment="启用环比对比"),
        # notify_method 由 0001 创建(String 20)，0004 加宽到 60
        sa.Column("notify_method", sa.String(20), server_default="", comment="通知方式: 逗号分隔多渠道 email/wechat/dingtalk"),
        sa.Column("notify_target", sa.String(500), server_default="", comment="通知目标"),
        sa.Column("enabled", sa.Boolean(), server_default="true", comment="是否启用"),
        sa.Column("last_run_at", sa.DateTime(), nullable=True, comment="上次生成时间"),
        sa.Column("next_run_at", sa.DateTime(), nullable=True, comment="下次生成时间"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), comment="创建时间"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), comment="更新时间"),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
        comment="周期性报告配置",
    )

    # 周期性报告实例
    op.create_table(
        "patrol_periodic_report_tasks",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("config_id", sa.Integer(), nullable=True, comment="关联报告配置ID"),
        sa.Column("period_type", sa.String(20), server_default="daily", comment="daily/weekly/monthly"),
        sa.Column("date_start", sa.DateTime(), nullable=False, comment="统计起始"),
        sa.Column("date_end", sa.DateTime(), nullable=False, comment="统计截止"),
        sa.Column("avg_score", sa.Float(), nullable=True, comment="平均评分"),
        sa.Column("total_tasks", sa.Integer(), server_default="0", comment="巡检次数"),
        sa.Column("total_hosts", sa.Integer(), server_default="0", comment="去重主机数"),
        sa.Column("total_issues", sa.Integer(), server_default="0", comment="累计问题"),
        sa.Column("recovered_count", sa.Integer(), server_default="0", comment="已恢复数"),
        sa.Column("prev_avg_score", sa.Float(), nullable=True, comment="上周期均分"),
        sa.Column("score_delta", sa.Float(), nullable=True, comment="评分变化"),
        sa.Column("summary_json", postgresql.JSON(), nullable=True, comment="聚合数据快照"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), comment="创建时间"),
        sa.ForeignKeyConstraint(["config_id"], ["public.patrol_periodic_reports.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
        comment="周期性报告实例",
    )

    # 巡检问题 AI 建议缓存（detail_json 由 0005 添加）
    op.create_table(
        "patrol_inspection_suggestions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("result_id", sa.Integer(), nullable=False, comment="关联结果ID"),
        sa.Column("suggestion", sa.Text(), server_default="", comment="AI 生成的建议"),
        sa.Column("source", sa.String(20), server_default="ai", comment="ai / template"),
        sa.Column("generated_at", sa.DateTime(), server_default=sa.func.now(), comment="生成时间"),
        sa.ForeignKeyConstraint(["result_id"], ["public.patrol_inspection_results.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("result_id"),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
        comment="AI 建议缓存",
    )


def downgrade():
    """删除巡检系统数据表"""
    op.drop_table("patrol_inspection_suggestions", schema="public")
    op.drop_table("patrol_periodic_report_tasks", schema="public")
    op.drop_table("patrol_periodic_reports", schema="public")
    op.drop_table("patrol_login_logs", schema="public")
    op.drop_table("patrol_settings", schema="public")
    op.drop_table("patrol_notify_channels", schema="public")
    op.drop_table("patrol_inspection_results", schema="public")
    op.drop_table("patrol_inspection_tasks", schema="public")
    op.drop_table("patrol_schedule_jobs", schema="public")
    op.drop_table("patrol_inspection_templates", schema="public")
