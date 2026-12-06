"""结构资金清单表 stock_structure_idea

Revision ID: 0015_stock_structure_idea
Revises: 0014_smc_events_weekly_nodes
Create Date: 2026-12-06
"""

from typing import Sequence, Union

from alembic import op


revision: str = "0015_stock_structure_idea"
down_revision: Union[str, None] = "0014_smc_events_weekly_nodes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS stock_structure_idea (
            id SERIAL PRIMARY KEY,
            asof_date DATE NOT NULL,
            idea_key VARCHAR(32) NOT NULL,
            idea_name VARCHAR(32) NOT NULL,
            items_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            summary_json JSONB,
            generated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_stock_structure_idea_asof_key UNIQUE (asof_date, idea_key)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_stock_structure_idea_asof
        ON stock_structure_idea (asof_date DESC)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_stock_structure_idea_asof")
    op.execute("DROP TABLE IF EXISTS stock_structure_idea")
