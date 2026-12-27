"""A 股垃圾股排雷系统 v2：扩展财务风险快照字段与新增独立质押历史表。

Revision ID: 0027_trash_filter_v2_schema
Revises: 0026_analysis_cache_versions
Create Date: 2026-12-27 20:50:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0027_trash_filter_v2_schema"
down_revision: Union[str, None] = "0026_analysis_cache_versions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    # 1. 确保基础快照表存在并幂等补齐新增列
    conn.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS stock_financial_risk_snapshot (
                code VARCHAR(16) NOT NULL,
                report_date VARCHAR(8) NOT NULL,
                ann_date VARCHAR(8),
                report_type VARCHAR(16),
                ts_code VARCHAR(16),
                source VARCHAR(32),
                total_revenue DOUBLE PRECISION,
                revenue DOUBLE PRECISION,
                deducted_revenue DOUBLE PRECISION,
                operating_cost DOUBLE PRECISION,
                gross_margin_pct DOUBLE PRECISION,
                total_profit DOUBLE PRECISION,
                net_profit DOUBLE PRECISION,
                deducted_net_profit DOUBLE PRECISION,
                total_assets DOUBLE PRECISION,
                total_liabilities DOUBLE PRECISION,
                net_assets DOUBLE PRECISION,
                debt_to_asset_ratio DOUBLE PRECISION,
                monetary_funds DOUBLE PRECISION,
                short_term_debt DOUBLE PRECISION,
                accounts_receivable DOUBLE PRECISION,
                inventory DOUBLE PRECISION,
                goodwill DOUBLE PRECISION,
                goodwill_to_net_assets_ratio DOUBLE PRECISION,
                operating_cash_flow DOUBLE PRECISION,
                pledge_ratio DOUBLE PRECISION,
                audit_opinion TEXT,
                is_non_standard_audit BOOLEAN,
                update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (code, report_date)
            )
            """
        )
    )

    alter_stmts = [
        "ALTER TABLE stock_financial_risk_snapshot ADD COLUMN IF NOT EXISTS operating_cost DOUBLE PRECISION",
        "ALTER TABLE stock_financial_risk_snapshot ADD COLUMN IF NOT EXISTS gross_margin_pct DOUBLE PRECISION",
        "ALTER TABLE stock_financial_risk_snapshot ADD COLUMN IF NOT EXISTS non_current_liab_due_1y DOUBLE PRECISION",
        "ALTER TABLE stock_financial_risk_snapshot ADD COLUMN IF NOT EXISTS short_bond_payable DOUBLE PRECISION",
        "ALTER TABLE stock_financial_risk_snapshot ADD COLUMN IF NOT EXISTS long_term_debt DOUBLE PRECISION",
        "ALTER TABLE stock_financial_risk_snapshot ADD COLUMN IF NOT EXISTS interest_bearing_debt DOUBLE PRECISION",
        "ALTER TABLE stock_financial_risk_snapshot ADD COLUMN IF NOT EXISTS other_receivables DOUBLE PRECISION",
        "ALTER TABLE stock_financial_risk_snapshot ADD COLUMN IF NOT EXISTS other_receivables_source VARCHAR(24)",
        "ALTER TABLE stock_financial_risk_snapshot ADD COLUMN IF NOT EXISTS interest_income DOUBLE PRECISION",
        "ALTER TABLE stock_financial_risk_snapshot ADD COLUMN IF NOT EXISTS interest_expense DOUBLE PRECISION",
        "ALTER TABLE stock_financial_risk_snapshot ADD COLUMN IF NOT EXISTS internal_control_opinion VARCHAR(64)",
        "ALTER TABLE stock_financial_risk_snapshot ADD COLUMN IF NOT EXISTS is_non_standard_ic_audit BOOLEAN",
        "ALTER TABLE stock_financial_risk_snapshot ADD COLUMN IF NOT EXISTS audit_ann_date VARCHAR(8)",
        # 支持三态 NULL（未知） / FALSE（标准无保留） / TRUE（非标）
        "ALTER TABLE stock_financial_risk_snapshot ALTER COLUMN is_non_standard_audit DROP DEFAULT",
    ]
    for stmt in alter_stmts:
        conn.execute(sa.text(stmt))

    # 2. 新增独立质押历史表（中登口径：全公司质押股数占总股本比例）
    conn.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS stock_pledge_ratio_history (
                code VARCHAR(16) NOT NULL,
                trade_date VARCHAR(8) NOT NULL,
                pledge_ratio DOUBLE PRECISION,
                pledge_count INTEGER,
                pledge_shares DOUBLE PRECISION,
                update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (code, trade_date)
            )
            """
        )
    )
    conn.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS idx_pledge_code_date
                ON stock_pledge_ratio_history (code, trade_date DESC)
            """
        )
    )

    # 3. 为公告表补充复合索引（表存在时生效）
    conn.execute(
        sa.text(
            """
            DO $$
            BEGIN
                IF to_regclass('public.stock_notice_report') IS NOT NULL THEN
                    CREATE INDEX IF NOT EXISTS idx_notice_code_pubdate
                        ON stock_notice_report (code, publish_date DESC);
                END IF;
            END $$;
            """
        )
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(sa.text("DROP TABLE IF EXISTS stock_pledge_ratio_history"))
    for col in (
        "non_current_liab_due_1y",
        "short_bond_payable",
        "long_term_debt",
        "interest_bearing_debt",
        "other_receivables",
        "other_receivables_source",
        "interest_income",
        "interest_expense",
        "internal_control_opinion",
        "is_non_standard_ic_audit",
        "audit_ann_date",
    ):
        conn.execute(
            sa.text(f"ALTER TABLE stock_financial_risk_snapshot DROP COLUMN IF EXISTS {col}")
        )
