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


def downgrade():
    """删除巡检系统数据表"""
    op.drop_table("patrol_notify_channels", schema="public")
    op.drop_table("patrol_inspection_results", schema="public")
    op.drop_table("patrol_inspection_tasks", schema="public")
    op.drop_table("patrol_schedule_jobs", schema="public")
    op.drop_table("patrol_inspection_templates", schema="public")
