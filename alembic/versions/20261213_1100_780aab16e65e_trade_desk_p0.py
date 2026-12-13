"""trade_desk_p0: 交易决策台账本/清单/审计表

Revision ID: 780aab16e65e
Revises: 0017_smc_liq_sweeps
Create Date: 2026-12-13 11:00:35.664665
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "780aab16e65e"
down_revision: Union[str, None] = "0017_smc_liq_sweeps"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS trade_desk_cash (
                user_id INTEGER PRIMARY KEY REFERENCES users(id),
                cash_amount DOUBLE PRECISION NOT NULL DEFAULT 0,
                notes TEXT,
                updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS trade_desk_settings (
                user_id INTEGER PRIMARY KEY REFERENCES users(id),
                settings_json JSONB NOT NULL DEFAULT '{}'::jsonb,
                updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS trade_desk_checklist (
                id SERIAL PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id),
                trade_date DATE NOT NULL,
                status VARCHAR(20) NOT NULL DEFAULT 'draft',
                summary_json JSONB,
                created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
                CONSTRAINT uq_trade_desk_checklist_user_date UNIQUE (user_id, trade_date)
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS ix_trade_desk_checklist_user_date
            ON trade_desk_checklist (user_id, trade_date DESC)
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS trade_desk_checklist_item (
                id SERIAL PRIMARY KEY,
                checklist_id INTEGER NOT NULL REFERENCES trade_desk_checklist(id) ON DELETE CASCADE,
                market VARCHAR(10) NOT NULL DEFAULT 'CN',
                code VARCHAR(20) NOT NULL,
                name VARCHAR(200),
                side VARCHAR(16) NOT NULL DEFAULT 'long',
                item_kind VARCHAR(32) NOT NULL DEFAULT 'candidate',
                sources_json JSONB,
                trade_grade VARCHAR(8),
                event_key VARCHAR(64),
                zone_label VARCHAR(64),
                zone_low DOUBLE PRECISION,
                zone_high DOUBLE PRECISION,
                trade_hint TEXT,
                industry_name VARCHAR(200),
                suggested_lots INTEGER,
                status VARCHAR(20) NOT NULL DEFAULT 'candidate',
                precheck_json JSONB,
                hard_rules_json JSONB,
                hold_template_json JSONB,
                fill_json JSONB,
                confirm_note TEXT,
                confirmed_at TIMESTAMP WITHOUT TIME ZONE,
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS ix_trade_desk_item_checklist
            ON trade_desk_checklist_item (checklist_id, status)
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS ix_trade_desk_item_code
            ON trade_desk_checklist_item (checklist_id, code)
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS trade_desk_audit_log (
                id SERIAL PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id),
                action VARCHAR(64) NOT NULL,
                entity_type VARCHAR(32) NOT NULL,
                entity_id INTEGER,
                trade_date DATE,
                detail_json JSONB,
                created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS ix_trade_desk_audit_user_time
            ON trade_desk_audit_log (user_id, created_at DESC)
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS trade_desk_audit_log"))
    op.execute(sa.text("DROP TABLE IF EXISTS trade_desk_checklist_item"))
    op.execute(sa.text("DROP TABLE IF EXISTS trade_desk_checklist"))
    op.execute(sa.text("DROP TABLE IF EXISTS trade_desk_settings"))
    op.execute(sa.text("DROP TABLE IF EXISTS trade_desk_cash"))
