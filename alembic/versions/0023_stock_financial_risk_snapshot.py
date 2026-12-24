# -*- coding: utf-8 -*-
"""A 股财务排雷风险快照表 stock_financial_risk_snapshot。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0023_stock_fin_risk_snapshot"
down_revision: str = "0022_wl_groups_seq"
branch_labels = None
depends_on = None


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return table_name in insp.get_table_names()


def upgrade() -> None:
    if not _table_exists("stock_financial_risk_snapshot"):
        op.create_table(
            "stock_financial_risk_snapshot",
            sa.Column("code", sa.Text(), nullable=False),
            sa.Column("report_date", sa.String(length=8), nullable=False),
            sa.Column("ann_date", sa.String(length=8), nullable=True),
            sa.Column("report_type", sa.String(length=16), nullable=True),
            sa.Column("ts_code", sa.String(length=16), nullable=True),
            sa.Column("source", sa.String(length=32), nullable=True),
            sa.Column("total_revenue", sa.Float(), nullable=True),
            sa.Column("revenue", sa.Float(), nullable=True),
            sa.Column("deducted_revenue", sa.Float(), nullable=True),
            sa.Column("total_profit", sa.Float(), nullable=True),
            sa.Column("net_profit", sa.Float(), nullable=True),
            sa.Column("deducted_net_profit", sa.Float(), nullable=True),
            sa.Column("total_assets", sa.Float(), nullable=True),
            sa.Column("total_liabilities", sa.Float(), nullable=True),
            sa.Column("net_assets", sa.Float(), nullable=True),
            sa.Column("debt_to_asset_ratio", sa.Float(), nullable=True),
            sa.Column("monetary_funds", sa.Float(), nullable=True),
            sa.Column("short_term_debt", sa.Float(), nullable=True),
            sa.Column("accounts_receivable", sa.Float(), nullable=True),
            sa.Column("inventory", sa.Float(), nullable=True),
            sa.Column("goodwill", sa.Float(), nullable=True),
            sa.Column("goodwill_to_net_assets_ratio", sa.Float(), nullable=True),
            sa.Column("operating_cash_flow", sa.Float(), nullable=True),
            sa.Column("pledge_ratio", sa.Float(), nullable=True),
            sa.Column("audit_opinion", sa.String(length=64), nullable=True),
            sa.Column("is_non_standard_audit", sa.Boolean(), nullable=True, server_default=sa.false()),
            sa.Column("update_time", sa.DateTime(), nullable=True),
            sa.PrimaryKeyConstraint("code", "report_date"),
        )
        op.create_index(
            "ix_stock_financial_risk_snapshot_code",
            "stock_financial_risk_snapshot",
            ["code"],
        )
        op.create_index(
            "ix_stock_financial_risk_snapshot_report_date",
            "stock_financial_risk_snapshot",
            ["report_date"],
        )


def downgrade() -> None:
    if _table_exists("stock_financial_risk_snapshot"):
        op.drop_index(
            "ix_stock_financial_risk_snapshot_report_date",
            table_name="stock_financial_risk_snapshot",
        )
        op.drop_index(
            "ix_stock_financial_risk_snapshot_code",
            table_name="stock_financial_risk_snapshot",
        )
        op.drop_table("stock_financial_risk_snapshot")
