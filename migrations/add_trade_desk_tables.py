# -*- coding: utf-8 -*-
"""可选补齐：交易决策台表。对应 Alembic revision 780aab16e65e。

优先使用: python scripts/db_migrate.py upgrade --yes
"""

from __future__ import annotations

from sqlalchemy import text

REVISION_ID = "780aab16e65e"


def upgrade(conn) -> None:
    conn.execute(
        text(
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
    conn.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS trade_desk_settings (
                user_id INTEGER PRIMARY KEY REFERENCES users(id),
                settings_json JSONB NOT NULL DEFAULT '{}'::jsonb,
                updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
            )
            """
        )
    )
    conn.execute(
        text(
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
    conn.execute(
        text(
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
    conn.execute(
        text(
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


if __name__ == "__main__":
    from backend_core.database.db import SessionLocal

    db = SessionLocal()
    try:
        upgrade(db.connection())
        db.commit()
        print(f"OK trade_desk tables (alembic {REVISION_ID})")
    finally:
        db.close()
