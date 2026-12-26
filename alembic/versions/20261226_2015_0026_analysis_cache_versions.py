"""新增跨进程分析缓存版本表 analysis_cache_versions。

Revision ID: 0026_analysis_cache_versions
Revises: 0025_board_daily_metrics
Create Date: 2026-12-26 20:15:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0026_analysis_cache_versions"
down_revision: Union[str, None] = "0025_board_daily_metrics"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS analysis_cache_versions (
                scope VARCHAR(64) PRIMARY KEY,
                version BIGINT NOT NULL DEFAULT 1,
                updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
            )
            """
        )
    )
    conn.execute(
        sa.text(
            """
            INSERT INTO analysis_cache_versions (scope, version, updated_at)
            VALUES ('global', 1, NOW())
            ON CONFLICT (scope) DO NOTHING
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS analysis_cache_versions"))
