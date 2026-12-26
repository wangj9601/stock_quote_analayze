"""固化行业/概念板块每日指标表结构与索引，移出在线查询路径 DDL。

Revision ID: 0025_board_daily_metrics
Revises: 0024_cn_board_evening_wf
Create Date: 2026-12-26 18:30:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0025_board_daily_metrics"
down_revision: Union[str, None] = "0024_cn_board_evening_wf"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = ("industry_board_daily_metrics", "concept_board_daily_metrics")


def upgrade() -> None:
    conn = op.get_bind()
    for table in _TABLES:
        conn.execute(
            sa.text(
                f"""
                CREATE TABLE IF NOT EXISTS {table} (
                    board_code VARCHAR(20) NOT NULL,
                    slope_asof_date DATE NOT NULL,
                    sector_slope DOUBLE PRECISION,
                    sector_slope_window INTEGER NOT NULL DEFAULT 60,
                    member_count_used INTEGER,
                    slope_source VARCHAR(32),
                    slope_r2 DOUBLE PRECISION,
                    slope_n INTEGER,
                    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (board_code, slope_asof_date, sector_slope_window)
                )
                """
            )
        )
        conn.execute(
            sa.text(
                f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS sector_slope_window INTEGER NOT NULL DEFAULT 60"
            )
        )
        for col, ddl in (
            ("slope_source", "VARCHAR(32)"),
            ("slope_r2", "DOUBLE PRECISION"),
            ("slope_n", "INTEGER"),
        ):
            conn.execute(
                sa.text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col} {ddl}")
            )
        conn.execute(
            sa.text(
                f"CREATE INDEX IF NOT EXISTS ix_{table}_asof ON {table} (slope_asof_date DESC)"
            )
        )
        conn.execute(
            sa.text(
                f"CREATE INDEX IF NOT EXISTS ix_{table}_window_asof ON {table} (sector_slope_window, slope_asof_date DESC)"
            )
        )


def downgrade() -> None:
    # 业务数据表，降级不删表与数据
    pass
