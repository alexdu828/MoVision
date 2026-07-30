"""多实例扇出：巡检结果表增加 instance 列。

记录检查项命中的实例标签（磁盘分区 / 磁盘设备 / 网卡名，如 /u02、C:\\、sda 读、eth0），
用于按实例筛选、分组与历史趋势精确关联。可空，存量数据不受影响。
"""

revision = "0008"
down_revision = "0007"

from alembic import op
import sqlalchemy as sa


def upgrade():
    op.add_column(
        "patrol_inspection_results",
        sa.Column("instance", sa.String(200), nullable=True, comment="实例标签（分区/设备/网卡）"),
        schema="public",
    )


def downgrade():
    op.drop_column("patrol_inspection_results", "instance", schema="public")
