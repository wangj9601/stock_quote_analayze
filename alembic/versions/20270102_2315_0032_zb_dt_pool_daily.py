"""炸板池与跌停池日频情绪表（阶段 4-P0）。

Revision ID: 0032_zb_dt_pool_daily
Revises: 0031_board_mainline_daily
Create Date: 2027-01-02 23:15:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0032_zb_dt_pool_daily"
down_revision: Union[str, None] = "0031_board_mainline_daily"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS stock_zb_dt_pool_daily (
                trade_date DATE NOT NULL,
                pool_type VARCHAR(8) NOT NULL,
                code VARCHAR(20) NOT NULL,
                name VARCHAR(100) NOT NULL DEFAULT '',
                industry VARCHAR(100) NOT NULL DEFAULT '',
                close_price DOUBLE PRECISION,
                pct_chg DOUBLE PRECISION,
                amount DOUBLE PRECISION,
                zha_count INTEGER NOT NULL DEFAULT 0,
                limit_days INTEGER NOT NULL DEFAULT 0,
                seal_amount DOUBLE PRECISION,
                collected_source VARCHAR(32) NOT NULL DEFAULT 'em',
                updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (trade_date, pool_type, code)
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS ix_stock_zb_dt_pool_date_type
            ON stock_zb_dt_pool_daily (trade_date DESC, pool_type)
            """
        )
    )
    # 采集状态审计表：明确区分“当日确实 0 跌停”与“接口采集失败”
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS stock_zb_dt_pool_runs (
                trade_date DATE NOT NULL,
                pool_type VARCHAR(8) NOT NULL,
                status VARCHAR(16) NOT NULL,
                row_count INTEGER NOT NULL DEFAULT 0,
                message TEXT,
                updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (trade_date, pool_type)
            )
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS stock_zb_dt_pool_runs"))
    op.execute(sa.text("DROP TABLE IF EXISTS stock_zb_dt_pool_daily"))
