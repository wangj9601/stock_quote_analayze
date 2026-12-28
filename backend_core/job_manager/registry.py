"""内置处理器目录：把 data_collectors/main.py 的独立定时任务统一登记。

callable_ref 形如 "module.path:function"，由 resolve_callable 懒加载。
env_cron_prefix 对应 .env 中 SCHED_<PREFIX>_{DOW,HOUR,MINUTE,DAY}。
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional

_MAIN = "backend_core.data_collectors.main"
_WD = "mon-fri"


@dataclass
class BuiltinHandler:
    key: str
    name: str
    category: str  # market|kline|strategy|news|maintain
    callable_ref: str
    default_cron: Optional[Dict[str, Any]] = None
    env_cron_prefix: Optional[str] = None  # 完整前缀，如 SCHED_AKSHARE_REALTIME
    interval_seconds: Optional[int] = None
    env_enable_flag: Optional[str] = None
    flag_default: bool = True  # env_enable_flag 缺省值
    requires_legacy: bool = True  # 受 ENABLE_LEGACY_COLLECTION_CRON 控制
    default_enabled: bool = True  # 资讯等原本未启用的任务置 False
    workflow_node_key: Optional[str] = None
    default_timeout_seconds: int = 3600
    param_schema: Dict[str, Any] = field(default_factory=lambda: {"type": "object", "properties": {}})
    default_params: Dict[str, Any] = field(default_factory=dict)
    description: str = ""


def _cron(dow: Optional[str], hour: Any, minute: Any, **extra: Any) -> Dict[str, Any]:
    d: Dict[str, Any] = {}
    if dow:
        d["day_of_week"] = dow
    d["hour"] = hour
    d["minute"] = minute
    d.update(extra)
    return d


def _h(key, name, category, ref, cron=None, prefix=None, **kw) -> BuiltinHandler:
    return BuiltinHandler(key=key, name=name, category=category, callable_ref=ref,
                          default_cron=cron, env_cron_prefix=prefix, **kw)


_GMS = "backend_core.strategies.gms.scheduled_precompute"
_HANDLERS = [
    # ── 行情/基础数据 ──
    _h("akshare_realtime", "A股实时行情(AkShare)", "market", f"{_MAIN}:collect_akshare_realtime",
       _cron(_WD, "15", 31), "SCHED_AKSHARE_REALTIME", workflow_node_key="cn_realtime"),
    _h("tushare_historical", "A股日K(Tushare)", "market", f"{_MAIN}:collect_tushare_historical",
       _cron(None, "16", 2), "SCHED_TUSHARE_HISTORICAL", workflow_node_key="cn_historical"),
    _h("akshare_index_realtime", "A股指数实时", "market", f"{_MAIN}:collect_akshare_index_realtime",
       _cron(_WD, "11,15", 59), "SCHED_AKSHARE_INDEX_REALTIME", workflow_node_key="cn_index_realtime"),
    _h("cn_index_historical", "A股指数历史归档", "market", f"{_MAIN}:collect_cn_index_historical",
       _cron(_WD, 15, 40), "SCHED_CN_INDEX_HISTORICAL", workflow_node_key="cn_index_historical"),
    _h("akshare_industry_board_realtime", "行业板块实时", "market",
       f"{_MAIN}:collect_akshare_industry_board_realtime",
       _cron(_WD, "11,16", 3), "SCHED_AKSHARE_INDUSTRY", workflow_node_key="cn_industry_board"),
    _h("cn_board_historical", "同花顺板块历史", "market", f"{_MAIN}:collect_cn_board_historical",
       _cron(_WD, 16, 10), "SCHED_CN_BOARD_HISTORICAL", workflow_node_key="cn_board_historical"),
    _h("akshare_industry_board_constituents", "行业板块成分股同步(月度)", "market",
       f"{_MAIN}:collect_akshare_industry_board_constituents",
       {"day": 1, "hour": "16", "minute": 30}, "SCHED_INDUSTRY_CONS",
       workflow_node_key="cn_industry_constituents"),
    _h("akshare_turnover_rate", "AKShare历史换手率", "market", f"{_MAIN}:collect_akshare_turnover_rate",
       _cron(_WD, "11", 13), "SCHED_AKSHARE_TURNOVER", env_enable_flag="SCHED_AKSHARE_TURNOVER_ENABLED",
       flag_default=False, requires_legacy=False, workflow_node_key="cn_turnover"),
    _h("stock_shares_update", "股本同步", "maintain", f"{_MAIN}:update_stock_shares",
       _cron("sat", "10", "0"), None, env_enable_flag="SCHED_STOCK_SHARES_ENABLED",
       workflow_node_key="stock_shares_update"),
    _h("hk_realtime", "港股实时行情", "market", f"{_MAIN}:collect_hk_realtime",
       _cron(_WD, "16", 39), "SCHED_HK_REALTIME", workflow_node_key="hk_realtime"),
    _h("hk_historical", "港股日K", "market", f"{_MAIN}:collect_hk_historical",
       _cron(_WD, 16, 55), "SCHED_HK_HISTORICAL", workflow_node_key="hk_historical"),
    _h("hk_index_realtime", "港股指数实时", "market", f"{_MAIN}:collect_hk_index_realtime",
       _cron(_WD, "12,16", 35), "SCHED_HK_INDEX_REALTIME", workflow_node_key="hk_index_realtime"),
    _h("hk_index_historical", "港股指数历史", "market", f"{_MAIN}:collect_hk_index_historical",
       _cron(_WD, 17, 18), "SCHED_HK_INDEX_HISTORICAL", workflow_node_key="hk_index_historical"),
    _h("etf_realtime", "ETF实时", "market", f"{_MAIN}:collect_etf_realtime",
       _cron(_WD, "15", 33), "SCHED_ETF_REALTIME", env_enable_flag="ENABLE_ETF", workflow_node_key="etf_realtime"),
    _h("etf_historical", "ETF历史", "market", f"{_MAIN}:collect_etf_historical",
       _cron(_WD, 16, 5), "SCHED_ETF_HISTORICAL", env_enable_flag="ENABLE_ETF", workflow_node_key="etf_historical"),
    # ── K线聚合 ──
    _h("generate_weekly", "A股周线生成", "kline", f"{_MAIN}:generate_weekly_data",
       _cron(_WD, 16, 25), "SCHED_WEEKLY", workflow_node_key="cn_weekly"),
    _h("generate_hk_weekly", "港股周线生成", "kline", f"{_MAIN}:generate_hk_weekly_data",
       _cron(_WD, 17, 1), "SCHED_HK_WEEKLY", workflow_node_key="hk_weekly"),
    _h("generate_monthly", "A股月线生成", "kline", f"{_MAIN}:generate_monthly_data",
       _cron(_WD, 16, 30), "SCHED_MONTHLY", workflow_node_key="cn_monthly"),
    _h("generate_hk_monthly", "港股月线生成", "kline", f"{_MAIN}:generate_hk_monthly_data",
       _cron(_WD, 17, 5), "SCHED_HK_MONTHLY", workflow_node_key="hk_monthly"),
    _h("generate_quarterly", "A股季线生成", "kline", f"{_MAIN}:generate_quarterly_data",
       _cron(_WD, 16, 35), "SCHED_QUARTERLY", env_enable_flag="ENABLE_QUARTERLY_COLLECTION",
       workflow_node_key="cn_quarterly"),
    _h("generate_hk_quarterly", "港股季线生成", "kline", f"{_MAIN}:generate_hk_quarterly_data",
       _cron(_WD, 17, 9), "SCHED_HK_QUARTERLY", env_enable_flag="ENABLE_QUARTERLY_COLLECTION",
       workflow_node_key="hk_quarterly"),
    _h("generate_semiannual", "A股半年线生成", "kline", f"{_MAIN}:generate_semiannual_data",
       _cron(_WD, 16, 42), "SCHED_SEMIANNUAL", env_enable_flag="ENABLE_SEMIANNUAL_COLLECTION",
       workflow_node_key="cn_semiannual"),
    _h("generate_hk_semiannual", "港股半年线生成", "kline", f"{_MAIN}:generate_hk_semiannual_data",
       _cron(_WD, 17, 13), "SCHED_HK_SEMIANNUAL", env_enable_flag="ENABLE_SEMIANNUAL_COLLECTION",
       workflow_node_key="hk_semiannual"),
    _h("generate_annual", "A股年线生成", "kline", f"{_MAIN}:generate_annual_data",
       _cron(_WD, 16, 47), "SCHED_ANNUAL", env_enable_flag="ENABLE_ANNUAL_COLLECTION",
       workflow_node_key="cn_annual"),
    _h("generate_hk_annual", "港股年线生成", "kline", f"{_MAIN}:generate_hk_annual_data",
       _cron(_WD, 17, 16), "SCHED_HK_ANNUAL", env_enable_flag="ENABLE_ANNUAL_COLLECTION",
       workflow_node_key="hk_annual"),
    # ── 策略预计算/观察 ──
    _h("triple_volume_observe_scan", "3倍量观察股扫描", "strategy", f"{_MAIN}:run_job_triple_volume_scan",
       _cron(_WD, 16, 25), "SCHED_TRIPLE_VOLUME_SCAN", env_enable_flag="TRIPLE_VOLUME_OBSERVE_ENABLED",
       flag_default=False, workflow_node_key="triple_volume_scan"),
    _h("triple_volume_observe_eval", "3倍量观察股复核", "strategy", f"{_MAIN}:run_job_triple_volume_eval",
       _cron(_WD, 16, 40), "SCHED_TRIPLE_VOLUME_EVAL", env_enable_flag="TRIPLE_VOLUME_OBSERVE_ENABLED",
       flag_default=False),
    _h("gms_signals_cn", "GMS信号预计算(A股)", "strategy", f"{_GMS}:scheduled_gms_signals_cn",
       _cron(_WD, 18, 20), "SCHED_GMS_SIGNALS_CN", env_enable_flag="ENABLE_GMS_PRECOMPUTE",
       workflow_node_key="gms_signals_cn"),
    _h("gms_signals_hk", "GMS信号预计算(港股)", "strategy", f"{_GMS}:scheduled_gms_signals_hk",
       _cron(_WD, 18, 50), "SCHED_GMS_SIGNALS_HK", env_enable_flag="ENABLE_GMS_PRECOMPUTE",
       workflow_node_key="gms_signals_hk"),
    _h("gms_signals_custom", "GMS信号预计算(自定义池)", "strategy", f"{_GMS}:scheduled_gms_signals_custom",
       _cron(_WD, 19, 10), "SCHED_GMS_SIGNALS_CUSTOM", env_enable_flag="ENABLE_GMS_PRECOMPUTE"),
    _h("gms_signals_watchlist", "GMS信号预计算(自关注并集)", "strategy", f"{_GMS}:scheduled_gms_signals_watchlist",
       _cron(_WD, 19, 25), "SCHED_GMS_SIGNALS_WATCHLIST", env_enable_flag="ENABLE_GMS_PRECOMPUTE"),
    _h("urt_signals_cn", "URT信号预计算(A股)", "strategy",
       "backend_core.strategies.urt.scheduled_precompute:scheduled_urt_signals_cn",
       _cron(_WD, 16, 45), "SCHED_URT_SIGNALS_CN", env_enable_flag="ENABLE_URT_PRECOMPUTE",
       workflow_node_key="urt_signals_cn"),
    _h("urt_signals_hk", "URT信号预计算(港股)", "strategy",
       "backend_core.strategies.urt.scheduled_precompute:scheduled_urt_signals_hk",
       _cron(_WD, 17, 20), "SCHED_URT_SIGNALS_HK", env_enable_flag="ENABLE_URT_PRECOMPUTE",
       workflow_node_key="urt_signals_hk"),
    _h("sbbr_signals_cn", "SBBR信号预计算", "strategy",
       "backend_core.strategies.sbbr.scheduled_precompute:scheduled_sbbr_signals_cn",
       _cron(_WD, 19, 30), "SCHED_SBBR_SIGNALS_CN", env_enable_flag="ENABLE_SBBR_PRECOMPUTE",
       workflow_node_key="sbbr_signals_cn"),
    _h("adj_factor_cn_daily", "A股复权因子日更", "strategy",
       "backend_core.strategies.rpe.adj_factor_gate:scheduled_adj_factor_cn_daily",
       _cron(_WD, 19, 10), "SCHED_ADJ_FACTOR_CN_DAILY", env_enable_flag="ENABLE_RPE_PRECOMPUTE",
       workflow_node_key="adj_factor_cn_daily"),
    _h("rpe_signals_cn", "RPE信号预计算", "strategy",
       "backend_core.strategies.rpe.scheduled_precompute:scheduled_rpe_signals_cn",
       _cron(_WD, 19, 40), "SCHED_RPE_SIGNALS_CN", env_enable_flag="ENABLE_RPE_PRECOMPUTE",
       workflow_node_key="rpe_signals_cn"),
    _h("csb_signals_cn", "CSB信号预计算", "strategy",
       "backend_core.strategies.csb.scheduled_precompute:scheduled_csb_signals_cn",
       _cron(_WD, 19, 50), "SCHED_CSB_SIGNALS_CN", env_enable_flag="ENABLE_CSB_PRECOMPUTE",
       workflow_node_key="csb_signals_cn"),
    _h("smc_strategy_signals_cn", "SMC策略信号预计算", "strategy",
       "backend_core.strategies.smc.scheduled_precompute:scheduled_smc_signals_cn",
       _cron(_WD, 19, 58), "SCHED_SMC_STRATEGY_SIGNALS_CN", env_enable_flag="ENABLE_SMC_STRATEGY_PRECOMPUTE",
       workflow_node_key="smc_strategy_signals_cn"),
    _h("smc_monthly_observe_cn", "SMC月线OB/FVG观察", "strategy",
       "backend_core.analysis.smc_events.monthly_zone_observer:scheduled_smc_monthly_zone_observe_cn",
       _cron(_WD, 20, 15), "SCHED_SMC_MONTHLY_OBSERVE", env_enable_flag="ENABLE_SMC_MONTHLY_OBSERVE",
       workflow_node_key="smc_monthly_zone_observe_cn"),
    _h("sepa_signals_cn", "SEPA信号预计算", "strategy",
       "backend_core.analysis.sepa.scheduled_precompute:scheduled_sepa_signals_cn",
       _cron(_WD, 20, 5), "SCHED_SEPA_SIGNALS_CN", env_enable_flag="ENABLE_SEPA_PRECOMPUTE",
       workflow_node_key="sepa_signals_cn"),
    # ── 资讯（原未在 core 默认启用，seed 为禁用）──
    _h("news_market_collect", "市场新闻采集", "news", f"{_MAIN}:collect_market_news",
       None, None, interval_seconds=1800, requires_legacy=False, default_enabled=False,
       workflow_node_key="market_news"),
    _h("news_hot_update", "热门资讯更新", "news", f"{_MAIN}:update_hot_news",
       None, None, interval_seconds=3600, requires_legacy=False, default_enabled=False),
    _h("news_cleanup", "旧新闻清理", "news", f"{_MAIN}:cleanup_old_news",
       {"hour": 2, "minute": 0}, None, requires_legacy=False, default_enabled=False),
]

BUILTIN_HANDLERS: Dict[str, BuiltinHandler] = {h.key: h for h in _HANDLERS}


def resolve_callable(key: str) -> Callable[..., Any]:
    """按处理器 key 懒加载其 callable。"""
    ref = BUILTIN_HANDLERS[key].callable_ref
    mod, _, attr = ref.partition(":")
    return getattr(importlib.import_module(mod), attr)
