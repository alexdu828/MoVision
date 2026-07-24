"""P2: InspectionSuggestion 新增 detail_json 列（AI 结构化建议）。

可空新增列，零停机，无数据回填。
"""

revision = "0005"
down_revision = "0004"

from alembic import op
import sqlalchemy as sa


def upgrade():
    op.add_column(
        "patrol_inspection_suggestions",
        sa.Column("detail_json", sa.JSON(), nullable=True),
        schema="public",
    )


def downgrade():
    op.drop_column(
        "patrol_inspection_suggestions",
        "detail_json",
        schema="public",
    )
