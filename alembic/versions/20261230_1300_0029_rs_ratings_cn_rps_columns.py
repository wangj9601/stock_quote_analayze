"""Phase 1a：rs_ratings 表新增 A 股多周期 RPS、ΔRS 与技术位置字段。

Revision ID: 0029_rs_ratings_cn_rps_columns
Revises: 0028_earnings_forecast_table
Create Date: 2026-12-30 13:00:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0029_rs_ratings_cn_rps_columns"
down_revision: Union[str, None] = "0028_earnings_forecast_table"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_NEW_COLUMNS = (
    ("rps_20", "INTEGER"),
    ("rps_50", "INTEGER"),
    ("rps_120", "INTEGER"),
    ("rs_delta_5", "INTEGER"),
    ("rs_delta_10", "INTEGER"),
    ("rps20_delta_5", "INTEGER"),
    ("rps20_delta_10", "INTEGER"),
    ("avg_amount_20", "DOUBLE PRECISION"),
    ("bias_20", "DOUBLE PRECISION"),
    ("drawdown_250", "DOUBLE PRECISION"),
)


def upgrade() -> None:
    conn = op.get_bind()
    for col_name, col_type in _NEW_COLUMNS:
        conn.execute(
            sa.text(
                f"ALTER TABLE rs_ratings ADD COLUMN IF NOT EXISTS {col_name} {col_type}"
            )
        )


def downgrade() -> None:
    conn = op.get_bind()
    for col_name, _ in reversed(_NEW_COLUMNS):
        conn.execute(
            sa.text(f"ALTER TABLE rs_ratings DROP COLUMN IF EXISTS {col_name}")
        )
