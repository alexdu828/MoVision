"""巡检故障处置与 Zabbix 恢复历史

Revision ID: 0046
Revises: 0045

- patrol_fault_cases：巡检故障单（故障周期 + 处置记录），同 source_key 仅允许一个未结单
- patrol_fault_logs：故障单只追加时间线
- zabbix_recovery_events：Zabbix 已恢复事件只读镜像（支持超过 7 天历史查询）
- zabbix_sync_state：恢复历史同步游标与状态（单行 id=1）
"""
from alembic import op
import sqlalchemy as sa

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None

CASES = "patrol_fault_cases"
LOGS = "patrol_fault_logs"
RECOVERIES = "zabbix_recovery_events"
STATE = "zabbix_sync_state"


def upgrade() -> None:
    op.create_table(
        CASES,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("source_key", sa.String(400), nullable=False, comment="稳定身份键"),
        sa.Column("host_id", sa.Integer(), nullable=True),
        sa.Column("host_name", sa.String(200), nullable=False, server_default=""),
        sa.Column("check_name", sa.String(200), nullable=False, server_default=""),
        sa.Column("item_key", sa.String(512), nullable=False, server_default=""),
        sa.Column("instance", sa.String(200), nullable=False, server_default=""),
        sa.Column("title", sa.String(500), nullable=False, server_default=""),
        sa.Column("severity", sa.String(20), nullable=False, server_default="warning"),
        sa.Column("current_value", sa.String(200), nullable=False, server_default=""),
        sa.Column("first_seen_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("recovered_at", sa.DateTime(), nullable=True),
        sa.Column("closed_at", sa.DateTime(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("owner", sa.String(100), nullable=False, server_default=""),
        sa.Column("root_cause", sa.String(1000), nullable=False, server_default=""),
        sa.Column("action", sa.String(2000), nullable=False, server_default=""),
        sa.Column("verify_note", sa.String(1000), nullable=False, server_default=""),
        sa.Column("disposed_at", sa.DateTime(), nullable=True),
        sa.Column("close_reason", sa.String(30), nullable=False, server_default=""),
        sa.Column("prev_case_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()),
        schema="public",
        comment="巡检故障单（处置生命周期）",
    )
    op.create_index("ix_patrol_fault_cases_source_key", CASES, ["source_key"], schema="public")
    op.create_index("ix_patrol_fault_cases_status", CASES, ["status"], schema="public")
    op.create_index("ix_patrol_fault_cases_closed_at", CASES, ["closed_at"], schema="public")
    op.create_index(
        "ux_patrol_fault_cases_active_key", CASES, ["source_key"], unique=True,
        schema="public", postgresql_where=sa.text("closed_at IS NULL"),
    )

    op.create_table(
        LOGS,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey(f"public.{CASES}.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("actor", sa.String(100), nullable=False, server_default=""),
        sa.Column("kind", sa.String(30), nullable=False, server_default=""),
        sa.Column("detail", sa.Text(), nullable=False, server_default=""),
        schema="public",
        comment="巡检故障单处置时间线",
    )
    op.create_index("ix_patrol_fault_logs_case_id", LOGS, ["case_id"], schema="public")

    op.create_table(
        RECOVERIES,
        sa.Column("recovery_eventid", sa.String(40), primary_key=True),
        sa.Column("problem_eventid", sa.String(40), nullable=True),
        sa.Column("triggerid", sa.String(40), nullable=False, server_default=""),
        sa.Column("name", sa.String(500), nullable=False, server_default=""),
        sa.Column("severity", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("problem_clock", sa.BigInteger(), nullable=True),
        sa.Column("recovery_clock", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
        sa.Column("acknowledged", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("hosts", sa.JSON(), nullable=False, server_default=sa.text("'[]'::json")),
        sa.Column("host_group_ids", sa.JSON(), nullable=False, server_default=sa.text("'[]'::json")),
        sa.Column("synced_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        schema="public",
        comment="Zabbix 已恢复事件历史镜像",
    )
    op.create_index("ix_zabbix_recovery_events_recovery_clock", RECOVERIES, ["recovery_clock"], schema="public")
    op.create_index("ix_zabbix_recovery_events_triggerid", RECOVERIES, ["triggerid"], schema="public")

    op.create_table(
        STATE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("cursor_clock", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("backfill_done", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("status", sa.String(20), nullable=False, server_default="idle"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(), nullable=True),
        sa.Column("lease_until", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()),
        schema="public",
        comment="Zabbix 恢复历史同步状态",
    )


def downgrade() -> None:
    op.drop_table(STATE, schema="public")
    op.drop_index("ix_zabbix_recovery_events_triggerid", table_name=RECOVERIES, schema="public")
    op.drop_index("ix_zabbix_recovery_events_recovery_clock", table_name=RECOVERIES, schema="public")
    op.drop_table(RECOVERIES, schema="public")
    op.drop_index("ix_patrol_fault_logs_case_id", table_name=LOGS, schema="public")
    op.drop_table(LOGS, schema="public")
    op.drop_index("ux_patrol_fault_cases_active_key", table_name=CASES, schema="public")
    op.drop_index("ix_patrol_fault_cases_closed_at", table_name=CASES, schema="public")
    op.drop_index("ix_patrol_fault_cases_status", table_name=CASES, schema="public")
    op.drop_index("ix_patrol_fault_cases_source_key", table_name=CASES, schema="public")
    op.drop_table(CASES, schema="public")
