"""watchlist_groups_id_seq

Revision ID: 0022_wl_groups_seq
Revises: 0021_rpe_bk1705_src
Create Date: 2026-12-23 10:56:51.555908

本地/历史库里 watchlist_groups.id 可能是无默认值的 bigint 主键，
SQLAlchemy 插入时不写 id，会触发 NOT NULL。本 revision 幂等补序列。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0022_wl_groups_seq"
down_revision: Union[str, None] = "0021_rpe_bk1705_src"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            DO $$
            DECLARE
                seq_name text;
                max_id bigint;
            BEGIN
                IF to_regclass('public.watchlist_groups') IS NULL THEN
                    RETURN;
                END IF;
                seq_name := pg_get_serial_sequence('public.watchlist_groups', 'id');
                IF seq_name IS NULL THEN
                    CREATE SEQUENCE IF NOT EXISTS watchlist_groups_id_seq;
                    SELECT COALESCE(MAX(id), 0) INTO max_id FROM watchlist_groups;
                    IF max_id < 1 THEN
                        PERFORM setval('watchlist_groups_id_seq', 1, false);
                    ELSE
                        PERFORM setval('watchlist_groups_id_seq', max_id, true);
                    END IF;
                    ALTER TABLE watchlist_groups
                        ALTER COLUMN id SET DEFAULT nextval('watchlist_groups_id_seq');
                    ALTER SEQUENCE watchlist_groups_id_seq OWNED BY watchlist_groups.id;
                END IF;
            END $$;
            """
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            DO $$
            DECLARE
                seq_name text;
            BEGIN
                IF to_regclass('public.watchlist_groups') IS NULL THEN
                    RETURN;
                END IF;
                seq_name := pg_get_serial_sequence('public.watchlist_groups', 'id');
                IF seq_name = 'public.watchlist_groups_id_seq' THEN
                    ALTER TABLE watchlist_groups ALTER COLUMN id DROP DEFAULT;
                    DROP SEQUENCE IF EXISTS watchlist_groups_id_seq;
                END IF;
            END $$;
            """
        )
    )
