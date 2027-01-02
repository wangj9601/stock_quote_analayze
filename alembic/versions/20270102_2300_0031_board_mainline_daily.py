"""近期主线板块雷达日表与成分股变更历史表。

Revision ID: 0031_board_mainline_daily
Revises: 0030_batch3_pg_infra_tables
Create Date: 2027-01-02 23:00:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0031_board_mainline_daily"
down_revision: Union[str, None] = "0030_batch3_pg_infra_tables"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS board_mainline_daily (
                trade_date DATE NOT NULL,
                board_kind VARCHAR(16) NOT NULL,
                board_code_source VARCHAR(32) NOT NULL DEFAULT 'tonghuashun',
                board_code VARCHAR(32) NOT NULL,
                board_name VARCHAR(120) NOT NULL DEFAULT '',
                member_count INTEGER NOT NULL DEFAULT 0,
                tradable_count INTEGER NOT NULL DEFAULT 0,
                total_score DOUBLE PRECISION NOT NULL DEFAULT 0,
                rank INTEGER NOT NULL DEFAULT 0,
                top_days INTEGER NOT NULL DEFAULT 0,
                stage VARCHAR(24) NOT NULL DEFAULT 'NEUTRAL',
                prev_stage VARCHAR(24),
                stage_days INTEGER NOT NULL DEFAULT 1,
                entry_flag VARCHAR(32) NOT NULL DEFAULT 'NONE',
                crowd_pct_120 DOUBLE PRECISION,
                breadth_ma20_pct DOUBLE PRECISION,
                excess_breadth_pct DOUBLE PRECISION,
                zt_cnt_5d INTEGER NOT NULL DEFAULT 0,
                max_board_5d INTEGER NOT NULL DEFAULT 0,
                leader_code VARCHAR(20),
                leader_name VARCHAR(100),
                mid_army_code VARCHAR(20),
                mid_army_name VARCHAR(100),
                dim_scores_json JSONB,
                reason_json JSONB,
                degraded_json JSONB,
                model_version VARCHAR(32) NOT NULL DEFAULT 'v2.0',
                is_final BOOLEAN NOT NULL DEFAULT TRUE,
                updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (trade_date, board_kind, board_code_source, board_code)
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS ix_board_mainline_daily_date_kind_rank
            ON board_mainline_daily (trade_date DESC, board_kind, rank ASC)
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS ix_board_mainline_daily_board_date
            ON board_mainline_daily (board_kind, board_code, trade_date DESC)
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS board_constituent_history (
                id BIGSERIAL PRIMARY KEY,
                snapshot_date DATE NOT NULL,
                board_kind VARCHAR(16) NOT NULL,
                board_code VARCHAR(32) NOT NULL,
                stock_code VARCHAR(20) NOT NULL,
                change_type VARCHAR(16) NOT NULL,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS ix_board_constituent_history_lookup
            ON board_constituent_history (board_kind, board_code, snapshot_date DESC)
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS board_constituent_history"))
    op.execute(sa.text("DROP TABLE IF EXISTS board_mainline_daily"))
