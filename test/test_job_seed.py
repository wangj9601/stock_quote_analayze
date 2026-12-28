"""内置处理器目录与 seed 测试。"""

from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend_core.job_manager.registry import BUILTIN_HANDLERS
from backend_core.job_manager.seed import seed_builtin_jobs, seed_daemon_and_notify_jobs
from backend_core.models.scheduled_job import ScheduledJob, create_tables

REQUIRED_KEYS = {
    "akshare_realtime", "tushare_historical", "akshare_index_realtime", "cn_index_historical",
    "akshare_industry_board_realtime", "cn_board_historical", "akshare_industry_board_constituents",
    "akshare_turnover_rate", "stock_shares_update", "hk_realtime", "hk_historical",
    "generate_weekly", "generate_hk_weekly", "generate_monthly", "generate_hk_monthly",
    "generate_quarterly", "generate_hk_quarterly", "generate_semiannual", "generate_hk_semiannual",
    "generate_annual", "generate_hk_annual", "hk_index_realtime", "hk_index_historical",
    "etf_realtime", "etf_historical", "triple_volume_observe_scan", "triple_volume_observe_eval",
    "gms_signals_cn", "gms_signals_hk", "gms_signals_custom", "gms_signals_watchlist",
    "urt_signals_cn", "urt_signals_hk", "sbbr_signals_cn", "adj_factor_cn_daily", "rpe_signals_cn",
    "csb_signals_cn", "smc_strategy_signals_cn", "smc_monthly_observe_cn", "sepa_signals_cn",
    "news_market_collect", "news_hot_update", "news_cleanup",
}


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    create_tables(engine)
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


def test_registry_covers_main_jobs():
    assert REQUIRED_KEYS <= set(BUILTIN_HANDLERS)


def test_registry_callable_refs_exist():
    """静态校验 module:attr 指向的函数真实存在（不导入重依赖模块）。"""
    root = Path(__file__).resolve().parents[1]
    for key, h in BUILTIN_HANDLERS.items():
        mod, _, attr = h.callable_ref.partition(":")
        spec = importlib.util.find_spec(mod)
        assert spec is not None and spec.origin, f"{key}: 模块 {mod} 不存在"
        tree = ast.parse(Path(spec.origin).read_text(encoding="utf-8"))
        names = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        assert attr in names, f"{key}: {mod} 中无函数 {attr}"


def test_registry_workflow_node_keys_valid():
    from backend_core.data_collectors.workflow.node_registry import NODE_DEFS

    valid = {n.key for n in NODE_DEFS}
    for key, h in BUILTIN_HANDLERS.items():
        if h.workflow_node_key:
            assert h.workflow_node_key in valid, f"{key}: 未知流程节点 {h.workflow_node_key}"


def test_seed_idempotent_and_no_overwrite(db):
    n = seed_builtin_jobs(db, {})
    assert n == len(BUILTIN_HANDLERS)
    job = db.query(ScheduledJob).filter_by(job_key="akshare_realtime").one()
    job.cron_expr = {"day_of_week": "mon", "hour": "9", "minute": 0}
    db.commit()
    assert seed_builtin_jobs(db, {}) == 0
    db.refresh(job)
    assert job.cron_expr["hour"] == "9"


def test_seed_respects_env(db):
    env = {"ENABLE_LEGACY_COLLECTION_CRON": "false", "SCHED_AKSHARE_REALTIME_HOUR": "14"}
    seed_builtin_jobs(db, env)
    job = db.query(ScheduledJob).filter_by(job_key="akshare_realtime").one()
    assert job.enabled is False
    assert str(job.cron_expr["hour"]) == "14"
    assert job.is_builtin is True and job.owner_node == "core-scheduler"
    assert job.trigger_type == "cron"
    # 默认关闭项
    assert db.query(ScheduledJob).filter_by(job_key="akshare_turnover_rate").one().enabled is False
    assert db.query(ScheduledJob).filter_by(job_key="news_market_collect").one().enabled is False


def test_seed_individual_flags(db):
    seed_builtin_jobs(db, {"ENABLE_QUARTERLY_COLLECTION": "false", "ENABLE_ETF": "0"})
    assert db.query(ScheduledJob).filter_by(job_key="generate_quarterly").one().enabled is False
    assert db.query(ScheduledJob).filter_by(job_key="etf_realtime").one().enabled is False
    assert db.query(ScheduledJob).filter_by(job_key="generate_weekly").one().enabled is True


def test_seed_default_enabled_and_cron(db):
    seed_builtin_jobs(db, {})
    j = db.query(ScheduledJob).filter_by(job_key="gms_signals_cn").one()
    assert j.enabled is True
    assert j.cron_expr == {"day_of_week": "mon-fri", "hour": 18, "minute": 20}
    news = db.query(ScheduledJob).filter_by(job_key="news_hot_update").one()
    assert news.trigger_type == "interval" and news.interval_seconds == 3600


def test_seed_stock_shares_modes(db):
    seed_builtin_jobs(db, {"SCHED_STOCK_SHARES_MODE": "monthly", "SCHED_STOCK_SHARES_DAY": "5"})
    j = db.query(ScheduledJob).filter_by(job_key="stock_shares_update").one()
    assert j.cron_expr["day"] == 5 and "day_of_week" not in j.cron_expr


def test_daemon_jobs_seeded(db):
    assert seed_daemon_and_notify_jobs(db) >= 3
    assert seed_daemon_and_notify_jobs(db) == 0
    for k in ("system_monitor", "pvfrs_monitor"):
        j = db.query(ScheduledJob).filter_by(job_key=k).one()
        assert j.job_mode == "daemon" and j.owner_node == "api-daemon" and j.handler_type == "readonly"
    p = db.query(ScheduledJob).filter_by(job_key="push_config_refresh").one()
    assert p.job_mode == "external_sync" and p.owner_node == "notify-scheduler"
