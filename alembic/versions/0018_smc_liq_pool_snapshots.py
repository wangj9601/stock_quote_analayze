"""SMC 扫荡池日快照表 + 挂标准流程节点 smc_liquidity_pools_cn

Revision ID: 0018_smc_liq_pool_snapshots
Revises: 780aab16e65e
Create Date: 2026-12-14

一期：A 股个股日线 PIT 快照（含 pools + answers JSONB）。
幂等：IF NOT EXISTS；节点插入幂等。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0018_smc_liq_pool_snapshots"
down_revision: Union[str, None] = "780aab16e65e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

WF_NAME = "A股收盘后标准流程"
NODE_KEY = "smc_liquidity_pools_cn"
NODE_DISPLAY = "SMC扫荡池日快照(A股)"
AFTER_CANDIDATES = (
    "smc_events_cn",
    "smc_events_cn_board",
    "cn_historical",
)


def _ensure_node(conn, *, node_key: str, display_name: str, after_candidates: Sequence[str]) -> None:
    wf = conn.execute(
        sa.text("SELECT id FROM collection_workflows WHERE name = :name LIMIT 1"),
        {"name": WF_NAME},
    ).fetchone()
    if not wf:
        return
    wf_id = int(wf[0])
    exists = conn.execute(
        sa.text(
            """
            SELECT id FROM collection_workflow_nodes
            WHERE workflow_id = :wid AND node_key = :nk
            LIMIT 1
            """
        ),
        {"wid": wf_id, "nk": node_key},
    ).fetchone()
    if exists:
        conn.execute(
            sa.text(
                """
                UPDATE collection_workflow_nodes
                SET display_name = :dn
                WHERE workflow_id = :wid AND node_key = :nk
                  AND (display_name IS DISTINCT FROM :dn)
                """
            ),
            {"dn": display_name, "wid": wf_id, "nk": node_key},
        )
        return

    target_order = None
    for after_key in after_candidates:
        after = conn.execute(
            sa.text(
                """
                SELECT order_index FROM collection_workflow_nodes
                WHERE workflow_id = :wid AND node_key = :nk
                LIMIT 1
                """
            ),
            {"wid": wf_id, "nk": after_key},
        ).fetchone()
        if after is not None:
            target_order = int(after[0]) + 1
            break

    if target_order is None:
        mx = conn.execute(
            sa.text(
                """
                SELECT COALESCE(MAX(order_index), -1)
                FROM collection_workflow_nodes
                WHERE workflow_id = :wid
                """
            ),
            {"wid": wf_id},
        ).scalar()
        target_order = int(mx) + 1

    conn.execute(
        sa.text(
            """
            UPDATE collection_workflow_nodes
            SET order_index = order_index + 1000
            WHERE workflow_id = :wid AND order_index >= :ord
            """
        ),
        {"wid": wf_id, "ord": target_order},
    )
    conn.execute(
        sa.text(
            """
            UPDATE collection_workflow_nodes
            SET order_index = order_index - 999
            WHERE workflow_id = :wid AND order_index >= :ord_hi
            """
        ),
        {"wid": wf_id, "ord_hi": target_order + 1000},
    )
    conn.execute(
        sa.text(
            """
            INSERT INTO collection_workflow_nodes (
                workflow_id, order_index, node_key, display_name,
                params, on_failure, retry_count, wait_seconds, enabled
            ) VALUES (
                :wid, :ord, :nk, :dn,
                '{}'::jsonb, 'continue', 0, 0, TRUE
            )
            """
        ),
        {
            "wid": wf_id,
            "ord": target_order,
            "nk": node_key,
            "dn": display_name,
        },
    )


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS smc_liquidity_pool_snapshots (
                id BIGSERIAL PRIMARY KEY,
                code VARCHAR(32) NOT NULL,
                name VARCHAR(200),
                market_type VARCHAR(10) NOT NULL DEFAULT 'CN',
                period VARCHAR(16) NOT NULL DEFAULT 'daily',
                trade_date DATE NOT NULL,
                price_adjust VARCHAR(10) NOT NULL DEFAULT 'qfq',
                last_close DOUBLE PRECISION,
                open_count INTEGER NOT NULL DEFAULT 0,
                swept_count INTEGER NOT NULL DEFAULT 0,
                broken_count INTEGER NOT NULL DEFAULT 0,
                pools JSONB NOT NULL DEFAULT '[]'::jsonb,
                answers JSONB NOT NULL DEFAULT '{}'::jsonb,
                created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
                CONSTRAINT uq_smc_liq_pool_snapshots_key
                    UNIQUE (code, trade_date, market_type, period)
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS ix_smc_liq_pool_snap_date
            ON smc_liquidity_pool_snapshots (trade_date DESC, market_type, period)
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS ix_smc_liq_pool_snap_code
            ON smc_liquidity_pool_snapshots (code, trade_date DESC)
            """
        )
    )

    conn = op.get_bind()
    _ensure_node(
        conn,
        node_key=NODE_KEY,
        display_name=NODE_DISPLAY,
        after_candidates=AFTER_CANDIDATES,
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            """
            DELETE FROM collection_workflow_nodes
            WHERE node_key = :nk
              AND workflow_id IN (
                SELECT id FROM collection_workflows WHERE name = :name
              )
            """
        ),
        {"nk": NODE_KEY, "name": WF_NAME},
    )
    op.execute(sa.text("DROP INDEX IF EXISTS ix_smc_liq_pool_snap_code"))
    op.execute(sa.text("DROP INDEX IF EXISTS ix_smc_liq_pool_snap_date"))
    op.execute(sa.text("DROP TABLE IF EXISTS smc_liquidity_pool_snapshots"))
