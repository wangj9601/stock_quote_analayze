"""Phase 3：新增 A 股业绩预告历史表 stock_earnings_forecast（保留公告日与修正记录）。

Revision ID: 0028_earnings_forecast_table
Revises: 0027_trash_filter_v2_schema
Create Date: 2026-12-27 21:10:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0028_earnings_forecast_table"
down_revision: Union[str, None] = "0027_trash_filter_v2_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS stock_earnings_forecast (
                code VARCHAR(16) NOT NULL,
                report_date VARCHAR(8) NOT NULL,
                ann_date VARCHAR(8) NOT NULL,
                forecast_type VARCHAR(32) NOT NULL DEFAULT '',
                predict_indicator VARCHAR(64) NOT NULL DEFAULT '',
                change_pct_min DOUBLE PRECISION,
                change_pct_max DOUBLE PRECISION,
                predict_amount_min DOUBLE PRECISION,
                predict_amount_max DOUBLE PRECISION,
                summary TEXT,
                update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (code, report_date, ann_date, forecast_type, predict_indicator)
            )
            """
        )
    )
    conn.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS idx_forecast_code_ann
                ON stock_earnings_forecast (code, ann_date DESC, report_date DESC)
            """
        )
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(sa.text("DROP TABLE IF EXISTS stock_earnings_forecast"))
