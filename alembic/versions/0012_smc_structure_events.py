"""SMC 结构事件日表 smc_structure_events + 收盘流程节点 smc_events_cn

Revision ID: 0012_smc_structure_events
Revises: 0011_gms_weekly
Create Date: 2026-11-29

业务规则与设计文档见 docs/features/SMC结构事件每日采集与查询_业务规则与设计.md
幂等：IF NOT EXISTS；工作流节点已存在则跳过。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0012_smc_structure_events"
down_revision: Union[str, None] = "0011_gms_weekly"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

WF_NAME = "A股收盘后标准流程"
NODE_KEY = "smc_events_cn"
DISPLAY_NAME = "SMC结构事件日算(A股)"
AFTER_CANDIDATES = ("cupb_signals_cn", "sepa_signals_cn", "cn_historical")


def _insert_workflow_node(conn) -> None:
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
        {"wid": wf_id, "nk": NODE_KEY},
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
            {"dn": DISPLAY_NAME, "wid": wf_id, "nk": NODE_KEY},
        )
        return

    target_order = None
    for after_key in AFTER_CANDIDATES:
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
            "nk": NODE_KEY,
            "dn": DISPLAY_NAME,
        },
    )


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS smc_structure_events (
                id BIGSERIAL PRIMARY KEY,
                code VARCHAR(20) NOT NULL,
                name VARCHAR(200),
                market_type VARCHAR(10) NOT NULL DEFAULT 'CN',
                period VARCHAR(16) NOT NULL DEFAULT 'daily',
                trade_date DATE NOT NULL,

                event_type VARCHAR(16) NOT NULL,
                direction VARCHAR(16) NOT NULL,
                event_key VARCHAR(40) NOT NULL,
                event_key_label VARCHAR(64),

                level DOUBLE PRECISION,
                level_date DATE,
                close DOUBLE PRECISION,
                excess_pct DOUBLE PRECISION,
                buffer_mult DOUBLE PRECISION,
                atr DOUBLE PRECISION,

                trend VARCHAR(24),
                trend_label VARCHAR(32),
                structure_bias VARCHAR(16),
                structure_bias_label VARCHAR(16),
                price_adjust VARCHAR(10) NOT NULL DEFAULT 'qfq',

                active_ob_count INTEGER NOT NULL DEFAULT 0,
                open_fvg_count INTEGER NOT NULL DEFAULT 0,
                nearest_ob_direction VARCHAR(16),
                nearest_ob_low DOUBLE PRECISION,
                nearest_ob_high DOUBLE PRECISION,
                nearest_fvg_direction VARCHAR(16),
                nearest_fvg_low DOUBLE PRECISION,
                nearest_fvg_high DOUBLE PRECISION,
                smc_summary TEXT,

                detail JSONB,

                created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),

                CONSTRAINT uq_smc_structure_events_key
                    UNIQUE (code, trade_date, market_type, period)
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS ix_smc_events_date_mkt_period
            ON smc_structure_events (trade_date DESC, market_type, period)
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS ix_smc_events_date_event_key
            ON smc_structure_events (trade_date DESC, event_key)
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS ix_smc_events_date_dir_type
            ON smc_structure_events (trade_date DESC, direction, event_type)
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE INDEX IF NOT EXISTS ix_smc_events_code_date
            ON smc_structure_events (code, trade_date DESC)
            """
        )
    )

    conn = op.get_bind()
    _insert_workflow_node(conn)


def downgrade() -> None:
    conn = op.get_bind()
    wf = conn.execute(
        sa.text("SELECT id FROM collection_workflows WHERE name = :name LIMIT 1"),
        {"name": WF_NAME},
    ).fetchone()
    if wf:
        conn.execute(
            sa.text(
                """
                DELETE FROM collection_workflow_nodes
                WHERE workflow_id = :wid AND node_key = :nk
                """
            ),
            {"wid": int(wf[0]), "nk": NODE_KEY},
        )
    op.execute(sa.text("DROP TABLE IF EXISTS smc_structure_events"))
