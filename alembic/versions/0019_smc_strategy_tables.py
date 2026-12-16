# -*- coding: utf-8 -*-
"""SMC 独立策略（CSB 同级）核心表：参数版本、信号追踪、回测任务与逐笔交易明细。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0019_smc_strategy_tables"
down_revision = "0018_smc_liq_pool_snapshots"
branch_labels = None
depends_on = None


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return table_name in insp.get_table_names()


def upgrade() -> None:
    if not _table_exists("smc_strategy_configs"):
        op.create_table(
            "smc_strategy_configs",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("name", sa.String(length=100), nullable=False, unique=True),
            sa.Column("version_label", sa.String(length=64), nullable=True),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("config_params", sa.JSON(), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("precompute_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_by", sa.String(length=64), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_smc_strategy_configs_name", "smc_strategy_configs", ["name"], unique=True)
        op.create_index("ix_smc_strategy_configs_is_active", "smc_strategy_configs", ["is_active"])
        op.create_index("ix_smc_strategy_configs_is_default", "smc_strategy_configs", ["is_default"])
        op.create_index("ix_smc_strategy_configs_precompute_enabled", "smc_strategy_configs", ["precompute_enabled"])

    if not _table_exists("smc_signal_trace"):
        op.create_table(
            "smc_signal_trace",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("code", sa.String(length=20), nullable=False),
            sa.Column("name", sa.String(length=200), nullable=True),
            sa.Column("market_type", sa.String(length=16), nullable=False, server_default="CN"),
            sa.Column("trade_date", sa.Date(), nullable=False),
            sa.Column(
                "config_id",
                sa.Integer(),
                sa.ForeignKey("smc_strategy_configs.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("signal_type", sa.String(length=32), nullable=False),
            sa.Column("setup_ok", sa.Boolean(), nullable=True),
            sa.Column("entry_signal", sa.Boolean(), nullable=True),
            sa.Column("score", sa.Float(), nullable=True),
            sa.Column("close_price", sa.Float(), nullable=True),
            sa.Column("trade_grade", sa.String(length=8), nullable=True),
            sa.Column("sweep_resonance", sa.Boolean(), nullable=True),
            sa.Column("idm_detected", sa.Boolean(), nullable=True),
            sa.Column("retest_pattern", sa.String(length=32), nullable=True),
            sa.Column("zone_kind", sa.String(length=32), nullable=True),
            sa.Column("zone_low", sa.Float(), nullable=True),
            sa.Column("zone_high", sa.Float(), nullable=True),
            sa.Column("stop_loss", sa.Float(), nullable=True),
            sa.Column("tp1", sa.Float(), nullable=True),
            sa.Column("tp2", sa.Float(), nullable=True),
            sa.Column("rr_tp2", sa.Float(), nullable=True),
            sa.Column("risk_pct", sa.Float(), nullable=True),
            sa.Column("detail", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint(
                "code",
                "trade_date",
                "config_id",
                "signal_type",
                name="uq_smc_signal_trace_code_date_cfg_type",
            ),
        )
        op.create_index("ix_smc_signal_trace_code", "smc_signal_trace", ["code"])
        op.create_index("ix_smc_signal_trace_trade_date", "smc_signal_trace", ["trade_date"])
        op.create_index("ix_smc_signal_trace_config_id", "smc_signal_trace", ["config_id"])
        op.create_index("ix_smc_signal_trace_signal_type", "smc_signal_trace", ["signal_type"])
        op.create_index(
            "idx_smc_signal_trace_date_cfg_entry",
            "smc_signal_trace",
            ["trade_date", "config_id", "entry_signal"],
        )

    if not _table_exists("smc_backtest_tasks"):
        op.create_table(
            "smc_backtest_tasks",
            sa.Column("task_id", sa.String(length=64), primary_key=True),
            sa.Column("name", sa.String(length=500), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False),
            sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("message", sa.Text(), nullable=True),
            sa.Column("config", sa.JSON(), nullable=False),
            sa.Column("logs", sa.JSON(), nullable=True),
            sa.Column("summary", sa.JSON(), nullable=True),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("details_path", sa.String(length=512), nullable=True),
            sa.Column("details_csv_bytes", sa.LargeBinary(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("started_at", sa.DateTime(), nullable=True),
            sa.Column("completed_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_smc_backtest_tasks_status", "smc_backtest_tasks", ["status"])
        op.create_index("idx_smc_bt_status_created", "smc_backtest_tasks", ["status", "created_at"])

    if not _table_exists("smc_backtest_trades"):
        op.create_table(
            "smc_backtest_trades",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "task_id",
                sa.String(length=64),
                sa.ForeignKey("smc_backtest_tasks.task_id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("code", sa.String(length=20), nullable=False),
            sa.Column("name", sa.String(length=200), nullable=True),
            sa.Column("signal_date", sa.Date(), nullable=False),
            sa.Column("signal_type", sa.String(length=32), nullable=False),
            sa.Column("score", sa.Float(), nullable=True),
            sa.Column("trade_grade", sa.String(length=8), nullable=True),
            sa.Column("entry_date", sa.Date(), nullable=True),
            sa.Column("entry_price", sa.Float(), nullable=True),
            sa.Column("exit_date", sa.Date(), nullable=True),
            sa.Column("exit_price", sa.Float(), nullable=True),
            sa.Column("exit_reason", sa.String(length=32), nullable=True),
            sa.Column("return_pct", sa.Float(), nullable=True),
            sa.Column("max_up_pct", sa.Float(), nullable=True),
            sa.Column("max_drawdown_pct", sa.Float(), nullable=True),
            sa.Column("hold_days", sa.Integer(), nullable=True),
            sa.Column("is_win", sa.Boolean(), nullable=True),
            sa.Column("detail", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_smc_backtest_trades_task_id", "smc_backtest_trades", ["task_id"])
        op.create_index("ix_smc_backtest_trades_code", "smc_backtest_trades", ["code"])
        op.create_index("ix_smc_backtest_trades_signal_date", "smc_backtest_trades", ["signal_date"])


def downgrade() -> None:
    if _table_exists("smc_backtest_trades"):
        op.drop_table("smc_backtest_trades")
    if _table_exists("smc_backtest_tasks"):
        op.drop_table("smc_backtest_tasks")
    if _table_exists("smc_signal_trace"):
        op.drop_table("smc_signal_trace")
    if _table_exists("smc_strategy_configs"):
        op.drop_table("smc_strategy_configs")
