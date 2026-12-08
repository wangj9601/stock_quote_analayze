"""SMC 月线事件：挂载工作流节点 smc_events_monthly_cn / idx / board

Revision ID: 0016_smc_events_monthly_nodes
Revises: 0015_stock_structure_idea
Create Date: 2026-12-08

表结构沿用 smc_structure_events.period='monthly'，本 revision 仅幂等挂节点。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0016_smc_events_monthly_nodes"
down_revision: Union[str, None] = "0015_stock_structure_idea"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

WF_NAME = "A股收盘后标准流程"

NODES = (
    {
        "key": "smc_events_monthly_cn",
        "display": "SMC结构事件月算(A股)",
        "after": ("smc_events_weekly_cn_board", "smc_events_weekly_cn", "smc_events_cn_board", "cn_monthly"),
    },
    {
        "key": "smc_events_monthly_cn_idx",
        "display": "SMC结构事件月算(A股指数)",
        "after": ("smc_events_monthly_cn", "smc_events_weekly_cn_idx", "smc_events_cn_idx"),
    },
    {
        "key": "smc_events_monthly_cn_board",
        "display": "SMC结构事件月算(A股板块)",
        "after": ("smc_events_monthly_cn_idx", "smc_events_weekly_cn_board", "smc_events_monthly_cn"),
    },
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
    conn = op.get_bind()
    for node in NODES:
        _ensure_node(
            conn,
            node_key=node["key"],
            display_name=node["display"],
            after_candidates=node["after"],
        )


def downgrade() -> None:
    conn = op.get_bind()
    for node in NODES:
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
            {"nk": node["key"], "name": WF_NAME},
        )
