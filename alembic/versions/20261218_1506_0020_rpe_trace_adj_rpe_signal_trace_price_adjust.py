"""rpe_signal_trace_price_adjust

Revision ID: 0020_rpe_trace_adj
Revises: 0019_smc_strategy_tables
Create Date: 2026-12-18 15:06:17.199005

对应可选补齐脚本：migrations/add_rpe_tables.py（新建库带 price_adjust 列）。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0020_rpe_trace_adj"
down_revision: Union[str, None] = "0019_smc_strategy_tables"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            ALTER TABLE rpe_signal_trace
            ADD COLUMN IF NOT EXISTS price_adjust VARCHAR(8) NOT NULL DEFAULT 'none'
            """
        )
    )
    op.execute(
        sa.text(
            """
            UPDATE rpe_signal_trace
            SET price_adjust = COALESCE(NULLIF(detail->>'price_adjust', ''), 'none')
            WHERE price_adjust IS NULL OR price_adjust = ''
            """
        )
    )
    # 冻结旧 default 口径，避免日后骨架变更被深合并静默升级
    op.execute(
        sa.text(
            """
            UPDATE rpe_strategy_configs
            SET config_params = jsonb_set(
                    jsonb_set(
                        jsonb_set(
                            COALESCE(config_params::jsonb, '{}'::jsonb),
                            '{price_adjust}',
                            '"none"'::jsonb,
                            true
                        ),
                        '{benchmark_mode}',
                        '"vwap_legacy"'::jsonb,
                        true
                    ),
                    '{scan}',
                    COALESCE(config_params::jsonb->'scan', '{}'::jsonb)
                        || '{"board_kind":"concept"}'::jsonb,
                    true
                ),
                updated_at = NOW()
            WHERE is_default IS TRUE
            """
        )
    )

    bind = op.get_bind()
    exists = bind.execute(
        sa.text("SELECT 1 FROM rpe_strategy_configs WHERE name = 'rpe_v2' LIMIT 1")
    ).fetchone()
    if not exists:
        from backend_core.strategies.rpe.config import get_optimized_rpe_config
        import json

        params = json.dumps(get_optimized_rpe_config(), ensure_ascii=False)
        bind.execute(
            sa.text(
                """
                INSERT INTO rpe_strategy_configs
                    (name, description, config_params, is_active, is_default,
                     precompute_enabled, created_at, updated_at)
                VALUES
                    ('rpe_v2',
                     'RPE 优化配置（qfq / 指数基准 / 质量过滤）；不自动切为系统默认',
                     CAST(:params AS jsonb),
                     TRUE, FALSE, FALSE, NOW(), NOW())
                """
            ),
            {"params": params},
        )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM rpe_strategy_configs WHERE name = 'rpe_v2' AND is_default IS FALSE"))
    op.execute(sa.text("ALTER TABLE rpe_signal_trace DROP COLUMN IF EXISTS price_adjust"))
