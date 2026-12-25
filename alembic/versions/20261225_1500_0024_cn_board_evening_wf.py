"""预置「同花顺板块历史晚间补拉」采集流程（工作日 20:30）

Revision ID: 0024_cn_board_evening_wf
Revises: 0023_stock_fin_risk_snapshot
Create Date: 2026-12-25 15:00:00

幂等创建定时采集流程「同花顺板块历史晚间补拉」（mon-fri 20:30，skip_on_holiday=CN），
挂载任务节点 cn_board_historical，用于补拉盘后同花顺日K延迟更新或触发限流而缺失的行业/概念板块数据。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0024_cn_board_evening_wf"
down_revision: Union[str, None] = "0023_stock_fin_risk_snapshot"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

WF_NAME = "同花顺板块历史晚间补拉"
WF_DESC = (
    "工作日 20:30 补拉当日缺失的同花顺行业/概念板块历史日K"
    "（自动跳过已完整入库板块），解决盘后日K延迟更新或限流导致的滞后"
)
NODE_KEY = "cn_board_historical"
NODE_DISPLAY = "同花顺板块历史归档"


def upgrade() -> None:
    conn = op.get_bind()
    has_wf_table = conn.execute(
        sa.text("SELECT to_regclass('public.collection_workflows')")
    ).scalar()
    if not has_wf_table:
        return

    row = conn.execute(
        sa.text("SELECT id FROM collection_workflows WHERE name = :name LIMIT 1"),
        {"name": WF_NAME},
    ).fetchone()
    if row:
        wf_id = int(row[0])
        conn.execute(
            sa.text(
                """
                UPDATE collection_workflows
                SET description = :desc,
                    enabled = TRUE,
                    trigger_type = 'cron',
                    cron_dow = 'mon-fri',
                    cron_hour = '20',
                    cron_minute = 30,
                    skip_on_holiday = 'CN',
                    updated_at = NOW()
                WHERE id = :wid
                """
            ),
            {"desc": WF_DESC, "wid": wf_id},
        )
    else:
        wf_id = int(
            conn.execute(
                sa.text(
                    """
                    INSERT INTO collection_workflows (
                        name, description, enabled, trigger_type,
                        cron_dow, cron_hour, cron_minute, skip_on_holiday,
                        created_at, updated_at
                    ) VALUES (
                        :name, :desc, TRUE, 'cron',
                        'mon-fri', '20', 30, 'CN',
                        NOW(), NOW()
                    )
                    RETURNING id
                    """
                ),
                {"name": WF_NAME, "desc": WF_DESC},
            ).scalar()
        )

    exists_node = conn.execute(
        sa.text(
            """
            SELECT id FROM collection_workflow_nodes
            WHERE workflow_id = :wid AND node_key = :nk
            LIMIT 1
            """
        ),
        {"wid": wf_id, "nk": NODE_KEY},
    ).fetchone()
    if not exists_node:
        conn.execute(
            sa.text(
                """
                INSERT INTO collection_workflow_nodes (
                    workflow_id, order_index, node_key, display_name,
                    params, on_failure, retry_count, wait_seconds, enabled
                ) VALUES (
                    :wid, 1, :nk, :dn,
                    '{}'::jsonb, 'continue', 1, 0, TRUE
                )
                """
            ),
            {"wid": wf_id, "nk": NODE_KEY, "dn": NODE_DISPLAY},
        )


def downgrade() -> None:
    conn = op.get_bind()
    has_wf_table = conn.execute(
        sa.text("SELECT to_regclass('public.collection_workflows')")
    ).scalar()
    if not has_wf_table:
        return
    conn.execute(
        sa.text("DELETE FROM collection_workflows WHERE name = :name"),
        {"name": WF_NAME},
    )
