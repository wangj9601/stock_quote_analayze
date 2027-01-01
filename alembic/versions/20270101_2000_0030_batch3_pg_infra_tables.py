"""Batch 3：PostgreSQL 原生跨 Worker JWT 吊销表与轻量异步任务队列底座表。

Revision ID: 0030_batch3_pg_infra_tables
Revises: 0029_rs_ratings_cn_rps_columns
Create Date: 2027-01-01 20:00:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0030_batch3_pg_infra_tables"
down_revision: Union[str, None] = "0029_rs_ratings_cn_rps_columns"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS auth_revoked_tokens (
                jti VARCHAR(128) PRIMARY KEY,
                revoked_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                expires_at TIMESTAMP NOT NULL
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS idx_auth_revoked_tokens_expires_at
                ON auth_revoked_tokens (expires_at)
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS async_task_queue (
                task_id VARCHAR(64) PRIMARY KEY,
                task_type VARCHAR(64) NOT NULL,
                status VARCHAR(24) NOT NULL DEFAULT 'queued',
                payload_json TEXT,
                result_json TEXT,
                error_message TEXT,
                progress INTEGER NOT NULL DEFAULT 0,
                progress_message VARCHAR(255),
                created_by VARCHAR(64),
                worker_id VARCHAR(64),
                priority INTEGER NOT NULL DEFAULT 100,
                max_retries INTEGER NOT NULL DEFAULT 0,
                retry_count INTEGER NOT NULL DEFAULT 0,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                started_at TIMESTAMP,
                finished_at TIMESTAMP,
                updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS idx_async_task_queue_status_prio
                ON async_task_queue (status, priority, created_at)
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS idx_async_task_queue_type_status
                ON async_task_queue (task_type, status)
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS async_task_queue"))
    op.execute(sa.text("DROP TABLE IF EXISTS auth_revoked_tokens"))
