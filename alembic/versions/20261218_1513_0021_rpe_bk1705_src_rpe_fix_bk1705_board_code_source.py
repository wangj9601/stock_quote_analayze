"""rpe_fix_bk1705_board_code_source

Revision ID: 0021_rpe_bk1705_src
Revises: 0020_rpe_trace_adj
Create Date: 2026-12-18 15:13:00.489767

对应可选补齐脚本：migrations/fix_industry_board_bk1705_source.py
军工装备 BK1705 为东财风格编码，误标 tonghuashun；与 881166 成分完全重合。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0021_rpe_bk1705_src"
down_revision: Union[str, None] = "0020_rpe_trace_adj"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE industry_board_basic_info
            SET board_code_source = 'eastmoney'
            WHERE board_code = 'BK1705'
              AND COALESCE(NULLIF(TRIM(board_code_source), ''), 'eastmoney') = 'tonghuashun'
            """
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE industry_board_basic_info
            SET board_code_source = 'tonghuashun'
            WHERE board_code = 'BK1705'
              AND COALESCE(NULLIF(TRIM(board_code_source), ''), 'eastmoney') = 'eastmoney'
            """
        )
    )
