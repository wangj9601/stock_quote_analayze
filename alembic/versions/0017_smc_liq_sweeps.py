"""流动性扫单事件表 smc_liquidity_sweeps

Revision ID: 0017_smc_liq_sweeps
Revises: 0016_smc_events_monthly_nodes
Create Date: 2026-12-12

扫荡池按股票现算，不落库。本表只存当日发生的扫单，供管理端查询。
幂等：IF NOT EXISTS。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0017_smc_liq_sweeps"
down_revision: Union[str, None] = "0016_smc_events_monthly_nodes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS smc_liquidity_sweeps (
                id BIGSERIAL PRIMARY KEY,
                code VARCHAR(32) NOT NULL,
                name VARCHAR(200),
                market_type VARCHAR(10) NOT NULL DEFAULT 'CN',
                period VARCHAR(16) NOT NULL DEFAULT 'daily',
                trade_date DATE NOT NULL,
                direction VARCHAR(16) NOT NULL,
                direction_label VARCHAR(32),
                pool_side VARCHAR(16),
                pool_kind VARCHAR(24),
                pool_price DOUBLE PRECISION,
                pool_date DATE,
                wick DOUBLE PRECISION,
                close DOUBLE PRECISION,
                penetration_pct DOUBLE PRECISION,
                price_adjust VARCHAR(10) NOT NULL DEFAULT 'qfq',
                detail JSONB,
                created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
                CONSTRAINT uq_smc_liquidity_sweeps_key
                    UNIQUE (code, trade_date, market_type, period)
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS ix_smc_liq_sweeps_date
            ON smc_liquidity_sweeps (trade_date DESC, market_type, period)
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS ix_smc_liq_sweeps_side
            ON smc_liquidity_sweeps (trade_date DESC, pool_side, direction)
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP INDEX IF EXISTS ix_smc_liq_sweeps_side"))
    op.execute(sa.text("DROP INDEX IF EXISTS ix_smc_liq_sweeps_date"))
    op.execute(sa.text("DROP TABLE IF EXISTS smc_liquidity_sweeps"))
