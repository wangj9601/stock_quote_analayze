"""采集流程节点注册表。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from backend_core.data_collectors.workflow.adapters import (
    exec_cn_annual,
    exec_cn_historical,
    exec_cn_index_realtime,
    exec_cn_index_historical,
    exec_cn_industry_board,
    exec_cn_board_historical,
    exec_cn_industry_constituents,
    exec_cn_monthly,
    exec_cn_quarterly,
    exec_cn_realtime,
    exec_cn_semiannual,
    exec_cn_turnover,
    exec_cn_weekly,
    exec_etf_historical,
    exec_etf_realtime,
    exec_gms_cn,
    exec_gms_hk,
    exec_gms_signals_weekly_cn,
    exec_weekly_mf_cn,
    exec_hk_annual,
    exec_hk_historical,
    exec_hk_index_historical,
    exec_hk_index_realtime,
    exec_hk_monthly,
    exec_hk_quarterly,
    exec_hk_realtime,
    exec_hk_semiannual,
    exec_hk_weekly,
    exec_market_news,
    exec_adj_factor_cn_daily,
    exec_rpe_cn,
    exec_csb_cn,
    exec_csb_backtest_cn,
    exec_smc_strategy_cn,
    exec_cupb_cn,
    exec_sepa_cn,
    exec_smc_events_cn,
    exec_smc_events_cn_board,
    exec_smc_events_cn_idx,
    exec_smc_events_weekly_cn,
    exec_smc_events_weekly_cn_board,
    exec_smc_events_weekly_cn_idx,
    exec_smc_events_monthly_cn,
    exec_smc_events_monthly_cn_board,
    exec_smc_events_monthly_cn_idx,
    exec_smc_liquidity_pools_cn,
    exec_smc_monthly_zone_observe_cn,
    exec_fina_indicator_cn,
    exec_index_daily_cn,
    exec_rs_rating_cn,
    exec_rs_rating_hk,
    exec_ths_fund_flow_daily,
    exec_em_stock_fund_flow_daily,
    exec_tushare_moneyflow_daily,
    exec_tushare_margin_daily,
    exec_board_fund_flow_daily,
    exec_board_observe_candidates_daily,
    exec_board_gates_daily,
    exec_zt_pool_em_daily,
    exec_review_events_external,
    exec_market_daily_review,
    exec_hk_fund_flow_daily,
    exec_hk_watchlist_fund_flow_westock,
    exec_macd_cn,
    exec_macd_hk,
    exec_sbbr_cn,
    exec_stock_shares,
    exec_triple_volume_scan,
    exec_urt_cn,
    exec_urt_hk,
    exec_watchlist_history,
    exec_stock_recommend_brief,
    exec_stock_recommend_brief_late,
    exec_cn_auction_final,
)
from backend_core.data_collectors.workflow.adapters.api_nodes import (
    exec_cn_historical_akshare,
    exec_cn_realtime_api,
    exec_noop_indicators,
)
from backend_core.data_collectors.workflow.context import NodeResult, WorkflowContext

Executor = Callable[[WorkflowContext], NodeResult]


@dataclass
class CollectionNodeDef:
    key: str
    name: str
    category: str  # cn / hk / etf / agg / strategy / news / api / maintain
    executor: Executor
    param_schema: Dict[str, Any] = field(default_factory=dict)
    supports_scheduled: bool = True
    default_params: Dict[str, Any] = field(default_factory=dict)
    description: str = ""


_EMPTY_SCHEMA: Dict[str, Any] = {"type": "object", "properties": {}}

_DATE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "start_date": {"type": "string", "title": "开始日期", "format": "date"},
        "end_date": {"type": "string", "title": "结束日期", "format": "date"},
        "stock_codes": {
            "type": "string",
            "title": "股票代码（可选，每行或逗号分隔）",
        },
        "force_update": {"type": "boolean", "title": "强制更新", "default": False},
        "full_collection_mode": {"type": "boolean", "title": "全量模式", "default": False},
        "indicators": {
            "type": "array",
            "title": "技术指标",
            "items": {"type": "string", "enum": ["MA", "MACD", "KDJ", "RSI", "BOLL", "MAVOL"]},
        },
    },
}

_TRADE_DATE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "trade_date": {
            "type": "string",
            "title": "交易日(可选)",
            "format": "date",
            "description": "默认执行当日；补采历史日时指定；休市补采须指定",
        }
    },
}

_GMS_WEEKLY_SIGNAL_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "force": {
            "type": "boolean",
            "title": "强制计算周信号",
            "default": False,
            "description": (
                "勾选后：1) 绕过流程级「休市跳过」以便周末/假日可跑；"
                "2) 确保 default_weekly 可用并忽略环境白名单滤空，强制跑周线预计算"
            ),
        },
        "as_of": {
            "type": "string",
            "title": "基准日(可选)",
            "format": "date",
            "description": "留空=最近交易日；服务端再对齐已收盘周周五标签",
        },
        "trade_date": {
            "type": "string",
            "title": "交易日(可选，同基准日)",
            "format": "date",
        },
    },
}


_SMC_EVENTS_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "trade_date": {
            "type": "string",
            "title": "交易日(可选)",
            "format": "date",
            "description": "指定单日重跑；留空默认取 historical_quotes 最新交易日；显式指定时自动绕过休市跳过",
        },
        "start_date": {
            "type": "string",
            "title": "开始日期(区间重跑可选)",
            "format": "date",
            "description": "与结束日期配合做内存切片批量补算",
        },
        "end_date": {
            "type": "string",
            "title": "结束日期(区间重跑可选)",
            "format": "date",
            "description": "留空时与开始日期相同",
        },
        "force": {
            "type": "boolean",
            "title": "强制执行（绕过休市跳过）",
            "default": False,
        },
    },
}


_CSB_SIGNAL_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "trade_date": {
            "type": "string",
            "title": "交易日(可选)",
            "format": "date",
            "description": "指定单日重算；留空则按日终取最新交易日；显式指定时自动绕过休市跳过",
        },
        "start_date": {
            "type": "string",
            "title": "开始日期(区间可选)",
            "format": "date",
            "description": "与结束日期配合按交易日循环补算（含买入+观察双写）",
        },
        "end_date": {
            "type": "string",
            "title": "结束日期(区间可选)",
            "format": "date",
            "description": "留空时与开始日期相同",
        },
        "purge_first": {
            "type": "boolean",
            "title": "先清区间旧 trace",
            "default": True,
            "description": "区间补算前删除该版本在区间内的旧信号，避免残留脏数据",
        },
        "force": {
            "type": "boolean",
            "title": "强制执行（绕过休市跳过）",
            "default": False,
        },
    },
}


_CSB_BACKTEST_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "period_mode": {
            "type": "string",
            "title": "回测周期模式",
            "enum": ["year", "range"],
            "default": "year",
            "description": "year=按年回测（填 year 或 recent_years）；range=按时间段回测（填 start_date/end_date）",
        },
        "year": {
            "type": "integer",
            "title": "自然年(按年可选)",
            "description": "例如 2025 表示回测 2025-01-01 ~ 2025-12-31；留空则按 recent_years 或 start_date/end_date",
        },
        "recent_years": {
            "type": "integer",
            "title": "近N年(可选)",
            "default": 1,
            "minimum": 1,
            "maximum": 10,
            "description": "未指定 start_date 与 year 时，默认回测近 1 年",
        },
        "start_date": {
            "type": "string",
            "title": "开始日期(时间段可选)",
            "format": "date",
            "description": "按时间段回测起始日（YYYY-MM-DD）",
        },
        "end_date": {
            "type": "string",
            "title": "结束日期(时间段可选)",
            "format": "date",
            "description": "按时间段回测结束日（留空默认截至今日）",
        },
        "exit_mode": {
            "type": "string",
            "title": "出场模式",
            "enum": ["structure_exit", "hit_rate", "risk_exit"],
            "default": "structure_exit",
        },
        "preset_id": {
            "type": "string",
            "title": "回测预设ID(可选)",
            "description": "可选：structure_v7 / optimized_probe / breakout_lps_only 等",
        },
        "min_score": {
            "type": "number",
            "title": "最低分门槛(可选)",
            "description": "留空使用默认版本或预设门槛",
        },
        "horizon_days": {
            "type": "integer",
            "title": "基础观察日数(可选)",
            "default": 10,
        },
        "use_trace": {
            "type": "boolean",
            "title": "优先读预计算缓存",
            "default": True,
        },
        "task_name": {
            "type": "string",
            "title": "报告名称(可选)",
            "description": "留空自动命名为 CSB工作流回测_<周期>",
        },
    },
}


def _n(
    key: str,
    name: str,
    category: str,
    executor: Executor,
    *,
    supports_scheduled: bool = True,
    param_schema: Optional[Dict[str, Any]] = None,
    default_params: Optional[Dict[str, Any]] = None,
    description: str = "",
) -> CollectionNodeDef:
    return CollectionNodeDef(
        key=key,
        name=name,
        category=category,
        executor=executor,
        param_schema=param_schema or _EMPTY_SCHEMA,
        supports_scheduled=supports_scheduled,
        default_params=default_params or {},
        description=description,
    )


NODE_DEFS: List[CollectionNodeDef] = [
    # A股
    _n("cn_realtime", "A股实时行情", "cn", exec_cn_realtime, description="AkShare A股实时"),
    _n(
        "cn_auction_final",
        "A股集合竞价终态",
        "cn",
        exec_cn_auction_final,
        param_schema=_TRADE_DATE_SCHEMA,
        description=(
            "Fuyao 集合竞价 final 快照 + 短线风向标 → stock_auction_daily / "
            "stock_auction_benchmark；建议交易日 09:26 定时跑一次"
        ),
    ),
    _n("cn_historical", "A股日K（实时表/Tushare）", "cn", exec_cn_historical),
    _n(
        "macd_cn",
        "A股MACD日算",
        "cn",
        exec_macd_cn,
        param_schema={
            "type": "object",
            "properties": {
                "trade_date": {
                    "type": "string",
                    "title": "交易日(可选)",
                    "format": "date",
                    "description": "默认取 historical_quotes 最新交易日",
                }
            },
        },
        description="A股日K采集后独立计算当日 MACD → macd_indicators",
    ),
    _n("cn_index_realtime", "A股指数实时", "cn", exec_cn_index_realtime),
    _n("cn_index_historical", "A股指数历史归档", "cn", exec_cn_index_historical),
    _n("cn_industry_board", "行业板块实时", "cn", exec_cn_industry_board),
    _n(
        "cn_board_historical",
        "同花顺板块历史归档",
        "cn",
        exec_cn_board_historical,
        description="拉取同花顺行业/概念板块历史日K（自动跳过当日已完整入库板块，适用于收盘归档与20:30晚间补拉）",
    ),
    _n("cn_industry_constituents", "行业板块成分股", "maintain", exec_cn_industry_constituents),
    _n("cn_turnover", "历史换手率", "cn", exec_cn_turnover),
    # 港股
    _n("hk_realtime", "港股实时行情", "hk", exec_hk_realtime),
    _n("hk_historical", "港股日K", "hk", exec_hk_historical),
    _n(
        "macd_hk",
        "港股MACD日算",
        "hk",
        exec_macd_hk,
        param_schema={
            "type": "object",
            "properties": {
                "trade_date": {
                    "type": "string",
                    "title": "交易日(可选)",
                    "format": "date",
                    "description": "默认取 historical_quotes_hk 最新交易日",
                }
            },
        },
        description="港股日K采集后独立计算当日 MACD → macd_indicators",
    ),
    _n("hk_index_realtime", "港股指数实时", "hk", exec_hk_index_realtime),
    _n("hk_index_historical", "港股指数历史归档", "hk", exec_hk_index_historical),
    # ETF
    _n("etf_realtime", "ETF实时", "etf", exec_etf_realtime),
    _n("etf_historical", "ETF历史", "etf", exec_etf_historical),
    # 聚合
    _n("cn_weekly", "A股周K生成", "agg", exec_cn_weekly),
    _n(
        "weekly_mf_cn",
        "A股周频MF",
        "agg",
        exec_weekly_mf_cn,
        description="依赖 cn_weekly；按已收盘周写入 mean_frequency_resonance_indicators_weekly",
    ),
    _n("cn_monthly", "A股月K生成", "agg", exec_cn_monthly),
    _n("cn_quarterly", "A股季K生成", "agg", exec_cn_quarterly),
    _n("cn_semiannual", "A股半年K生成", "agg", exec_cn_semiannual),
    _n("cn_annual", "A股年K生成", "agg", exec_cn_annual),
    _n("hk_weekly", "港股周K生成", "agg", exec_hk_weekly),
    _n("hk_monthly", "港股月K生成", "agg", exec_hk_monthly),
    _n("hk_quarterly", "港股季K生成", "agg", exec_hk_quarterly),
    _n("hk_semiannual", "港股半年K生成", "agg", exec_hk_semiannual),
    _n("hk_annual", "港股年K生成", "agg", exec_hk_annual),
    # 策略
    _n("gms_signals_cn", "GMS信号预计算(A股)", "strategy", exec_gms_cn),
    _n("gms_signals_hk", "GMS信号预计算(港股)", "strategy", exec_gms_hk),
    _n(
        "gms_signals_weekly_cn",
        "GMS周线信号预计算(A股)",
        "strategy",
        exec_gms_signals_weekly_cn,
        param_schema=_GMS_WEEKLY_SIGNAL_SCHEMA,
        description="依赖 weekly_mf_cn；写入 gms_signal_trace_weekly（仅已收盘周）；可勾选强制计算",
    ),
    _n("urt_signals_cn", "URT信号预计算(A股)", "strategy", exec_urt_cn),
    _n("urt_signals_hk", "URT信号预计算(港股)", "strategy", exec_urt_hk),
    _n("sbbr_signals_cn", "SBBR信号预计算(A股)", "strategy", exec_sbbr_cn),
    _n(
        "adj_factor_cn_daily",
        "A股复权因子日更",
        "collect",
        exec_adj_factor_cn_daily,
        description="增量补齐 stock_adj_factor；作为 rpe_signals_cn（qfq 配置）的前置门禁",
    ),
    _n(
        "rpe_signals_cn",
        "RPE信号预计算(A股)",
        "strategy",
        exec_rpe_cn,
        description="按配置 scan.board_kind 逐板比价，写入 rpe_signal_trace；qfq 配置须先完成 adj_factor_cn_daily",
    ),
    _n(
        "csb_signals_cn",
        "CSB信号预计算(A股)",
        "strategy",
        exec_csb_cn,
        param_schema=_CSB_SIGNAL_SCHEMA,
        default_params={"purge_first": True, "force": False},
        description=(
            "全市场 CSB 买入层+观察层双写；支持单日 trade_date 或 start_date/end_date 区间补算；"
            "填日期时自动绕过休市跳过"
        ),
    ),
    _n(
        "smc_strategy_signals_cn",
        "SMC策略信号预计算(A股)",
        "strategy",
        exec_smc_strategy_cn,
        param_schema=_CSB_SIGNAL_SCHEMA,
        default_params={"purge_first": True, "force": False},
        description=(
            "全市场 SMC 独立策略买入层(RETEST_CONFIRM/IDM_REVERSAL/BOS_PULLBACK)+观察层(SETUP)双写"
            " smc_signal_trace；支持单日 trade_date 或 start_date/end_date 区间补算；填日期时自动绕过休市跳过"
        ),
    ),
    _n(
        "csb_backtest_cn",
        "CSB策略回测(A股)",
        "strategy",
        exec_csb_backtest_cn,
        param_schema=_CSB_BACKTEST_SCHEMA,
        default_params={
            "period_mode": "year",
            "recent_years": 1,
            "exit_mode": "structure_exit",
            "use_trace": True,
        },
        description=(
            "按时间段（start_date/end_date）或按年（year/recent_years）执行 CSB 策略回测，"
            "生成含总结、季月稳定性与优化建议的报告并入库，可在管理端「CSB 管理 → 报告与分析」查询"
        ),
    ),
    _n(
        "sepa_signals_cn",
        "SEPA买点信号预计算(A股)",
        "strategy",
        exec_sepa_cn,
        param_schema=_TRADE_DATE_SCHEMA,
        description=(
            "全市场流动性池扫描趋势模板 + VCP 买点，写入 sepa_signal_trace；"
            "依赖日K与两融日明细。未指定 trade_date 时用库内最新行情日"
        ),
    ),
    _n(
        "cupb_signals_cn",
        "CUPB杯底信号预计算(A股)",
        "strategy",
        exec_cupb_cn,
        description=(
            "全市场 A 股杯底形态扫描（forming+confirmed），写入 cupb_signal_trace；"
            "仅 CN、不复权、默认配置；开关 ENABLE_CUPB_PRECOMPUTE"
        ),
    ),
    _n(
        "smc_events_cn",
        "SMC结构事件日算(A股)",
        "strategy",
        exec_smc_events_cn,
        param_schema=_SMC_EVENTS_SCHEMA,
        description=(
            "全市场 A 股日线 SMC 结构事件（CHOCH/BOS/结构位移未确认）+ 触发股 OB/FVG 摘要入库"
            " smc_structure_events；同一次扫描把当日扫单写入 smc_liquidity_sweeps；"
            "本地只读复权因子算前复权；支持指定单日或区间重跑"
        ),
    ),
    _n(
        "smc_events_cn_idx",
        "SMC结构事件日算(A股指数)",
        "strategy",
        exec_smc_events_cn_idx,
        param_schema=_SMC_EVENTS_SCHEMA,
        description=(
            "index_historical_quotes 全量宽基指数日线 SMC 事件写入 smc_structure_events"
            "（market_type=CN_IDX，code=ts_code，不复权）；建议挂在指数日 K 之后"
        ),
    ),
    _n(
        "smc_events_cn_board",
        "SMC结构事件日算(A股板块)",
        "strategy",
        exec_smc_events_cn_board,
        param_schema=_SMC_EVENTS_SCHEMA,
        description=(
            "行业+概念板块日线 SMC 事件写入 smc_structure_events"
            "（CN_IND/CN_CON，code=board_code，不复权）；建议挂在板块日 K 之后"
        ),
    ),
    _n(
        "smc_events_weekly_cn",
        "SMC结构事件周算(A股)",
        "strategy",
        exec_smc_events_weekly_cn,
        param_schema=_SMC_EVENTS_SCHEMA,
        description=(
            "全市场 A 股已收盘周 SMC 结构事件（周五标签）写入 smc_structure_events"
            " period=weekly；日线聚周后与分析页周线现算同口径；支持指定周/区间重跑"
        ),
    ),
    _n(
        "smc_events_weekly_cn_idx",
        "SMC结构事件周算(A股指数)",
        "strategy",
        exec_smc_events_weekly_cn_idx,
        param_schema=_SMC_EVENTS_SCHEMA,
        description=(
            "宽基指数已收盘周 SMC 事件写入 smc_structure_events"
            "（market_type=CN_IDX，period=weekly，不复权）"
        ),
    ),
    _n(
        "smc_events_weekly_cn_board",
        "SMC结构事件周算(A股板块)",
        "strategy",
        exec_smc_events_weekly_cn_board,
        param_schema=_SMC_EVENTS_SCHEMA,
        description=(
            "行业+概念板块已收盘周 SMC 事件写入 smc_structure_events"
            "（CN_IND/CN_CON，period=weekly，不复权）"
        ),
    ),
    _n(
        "smc_events_monthly_cn",
        "SMC结构事件月算(A股)",
        "strategy",
        exec_smc_events_monthly_cn,
        param_schema=_SMC_EVENTS_SCHEMA,
        description=(
            "全市场 A 股已收盘月 SMC 结构事件（月末交易日标签）写入 smc_structure_events"
            " period=monthly；日线聚月后检测；支持指定月末/区间重跑"
        ),
    ),
    _n(
        "smc_events_monthly_cn_idx",
        "SMC结构事件月算(A股指数)",
        "strategy",
        exec_smc_events_monthly_cn_idx,
        param_schema=_SMC_EVENTS_SCHEMA,
        description=(
            "宽基指数已收盘月 SMC 事件写入 smc_structure_events"
            "（market_type=CN_IDX，period=monthly，不复权）"
        ),
    ),
    _n(
        "smc_events_monthly_cn_board",
        "SMC结构事件月算(A股板块)",
        "strategy",
        exec_smc_events_monthly_cn_board,
        param_schema=_SMC_EVENTS_SCHEMA,
        description=(
            "行业+概念板块已收盘月 SMC 事件写入 smc_structure_events"
            "（CN_IND/CN_CON，period=monthly，不复权）"
        ),
    ),
    _n(
        "smc_liquidity_pools_cn",
        "SMC扫荡池日快照(A股)",
        "strategy",
        exec_smc_liquidity_pools_cn,
        param_schema=_SMC_EVENTS_SCHEMA,
        description=(
            "全市场 A 股日线扫荡池 Point-in-Time 快照写入 smc_liquidity_pool_snapshots"
            "（含 pools + answers）；一期仅 CN/daily；建议挂在 smc_events_cn 之后"
        ),
    ),
    _n(
        "smc_monthly_zone_observe_cn",
        "SMC月线OB/FVG观察(A股)",
        "strategy",
        exec_smc_monthly_zone_observe_cn,
        param_schema={
            "trade_date": {"type": "string", "label": "基准交易日", "placeholder": "YYYY-MM-DD（留空取最新）"},
            "max_near_pct": {"type": "number", "label": "入库接近上限(%)", "default": 15.0},
            "force": {"type": "boolean", "label": "忽略休市强制执行", "default": False},
        },
        description=(
            "全 A 股扫描股价接近或进入已收盘月线看涨 OB/FVG 价区的股票，"
            "写入 smc_monthly_zone_observations；建议挂在 A 股日 K 与 SMC 月线事件之后"
        ),
    ),
    _n(
        "stock_recommend_brief",
        "个股推荐简报(日/周/月)",
        "strategy",
        exec_stock_recommend_brief,
        description="策略预计算之后：Daily Brief；周/月在日历触发日生成",
    ),
    _n(
        "stock_recommend_brief_late",
        "个股推荐简报尾盘确认",
        "strategy",
        exec_stock_recommend_brief_late,
        description="建议 14:40 左右：late_run 过滤长上影/假突破后刷新当日日报",
    ),
    _n("rs_rating_cn", "A股相对强度RS预计算", "strategy", exec_rs_rating_cn),
    _n("rs_rating_hk", "港股相对强度RS预计算", "strategy", exec_rs_rating_hk),
    _n(
        "ths_fund_flow_daily",
        "同花顺资金流入流出日采",
        "cn",
        exec_ths_fund_flow_daily,
        param_schema=_TRADE_DATE_SCHEMA,
        description="同花顺即时资金流 → stock_fund_flow_daily；免费页空表时改用新浪流入/流出/净额（可指定交易日）",
    ),
    _n(
        "em_stock_fund_flow_daily",
        "东财个股分档资金流日采（兜底）",
        "cn",
        exec_em_stock_fund_flow_daily,
        param_schema=_TRADE_DATE_SCHEMA,
        description=(
            "stock_individual_fund_flow → stock_fund_flow_em_daily（主力/四档；"
            "活跃池增量兜底/历史；可指定交易日；EM_FUND_FLOW_* 环境变量限速）"
        ),
    ),
    _n(
        "tushare_moneyflow_daily",
        "Tushare个股资金流向日采（主源）",
        "cn",
        exec_tushare_moneyflow_daily,
        param_schema=_TRADE_DATE_SCHEMA,
        description=(
            "日终主力主源：pro.moneyflow(trade_date) 全市场单日写入 stock_fund_flow_em_daily；"
            "特大+大单≈主力；金额万元→元；同日覆盖东财；需 TUSHARE_TOKEN（约 2000 积分）"
        ),
    ),
    _n(
        "tushare_margin_daily",
        "两融个股日明细（Tushare主源）",
        "cn",
        exec_tushare_margin_daily,
        param_schema=_TRADE_DATE_SCHEMA,
        description=(
            "pro.margin_detail → stock_margin_daily；失败/稀疏时 AkShare 沪深明细补洞；"
            "未指定 trade_date 时默认上一交易日（两融 T+1 披露）；"
            "周一额外补采上周五（深市滞后）；需 TUSHARE_TOKEN（约 2000 积分）；旁证非实锤"
        ),
    ),
    _n(
        "zt_pool_em_daily",
        "东财涨停股池历史",
        "cn",
        exec_zt_pool_em_daily,
        param_schema=_TRADE_DATE_SCHEMA,
        description="stock_zt_pool_em → stock_zt_pool_daily（可指定交易日；失败可跳过，复盘回退代理）",
    ),
    _n(
        "market_daily_review",
        "每日复盘指标",
        "strategy",
        exec_market_daily_review,
        param_schema=_TRADE_DATE_SCHEMA,
        description="计算 Vol/CB/H/Lo/Hi/Sp/硬门槛/主线并写 market_daily_review（可指定交易日；建议在涨停池之后）",
    ),
    _n(
        "review_events_external",
        "复盘事件日历与外部变量",
        "cn",
        exec_review_events_external,
        param_schema={
            "type": "object",
            "properties": {
                "trade_date": {"type": "string", "title": "交易日", "description": "YYYY-MM-DD，留空默认今日"},
                "include_futures": {"type": "boolean", "title": "含全球期货", "default": False, "description": "开启后采集 A50/黄金/原油/铜等（约 1-2 分钟）"},
            },
        },
        description="AkShare 限售解禁（未来30天）、新股 IPO 日历、外汇现货及可选全球期货快照",
    ),
    _n(
        "board_fund_flow_daily",
        "板块资金流向历史",
        "cn",
        exec_board_fund_flow_daily,
        param_schema=_TRADE_DATE_SCHEMA,
        description="同花顺行业/概念资金流 → board_fund_flow_daily（可指定交易日；需在个股资金流之后）",
    ),
    _n(
        "board_observe_candidates_daily",
        "行业观察池自动候选",
        "strategy",
        exec_board_observe_candidates_daily,
        param_schema=_TRADE_DATE_SCHEMA,
        description=(
            "全行业计分 → suggest_in/out 候选日表（不改正式 trade_observe_flag；"
            "建议在资金流/板RS 之后、board_gates_daily 之前）"
        ),
    ),
    _n(
        "board_gates_daily",
        "板块入场闸门日批",
        "strategy",
        exec_board_gates_daily,
        param_schema=_TRADE_DATE_SCHEMA,
        description=(
            "短线/中长线三态闸门 + v2 资金阶段/板RS/估值 → board_gate_daily"
            "（建议在 board_fund_flow_daily 与 market_daily_review 之后）"
        ),
    ),
    _n(
        "hk_fund_flow_daily",
        "港股资金流向文件日采",
        "hk",
        exec_hk_fund_flow_daily,
        param_schema={
            "type": "object",
            "properties": {
                "trade_date": {
                    "type": "string",
                    "title": "交易日(可选)",
                    "format": "date",
                    "description": "指定读取 hk_fund_flow_YYYYMMDD 文件；默认执行当日；休市补采须指定",
                }
            },
        },
        description="hk_fund_flow_YYYYMMDD → stock_fund_flow_daily_hk（可指定交易日）",
    ),
    _n(
        "hk_watchlist_fund_flow_westock",
        "自选股港股资金流补充(westock)",
        "hk",
        exec_hk_watchlist_fund_flow_westock,
        param_schema={
            "type": "object",
            "properties": {
                "trade_date": {
                    "type": "string",
                    "title": "交易日(可选)",
                    "format": "date",
                    "description": "默认最新交易日；休市补采可指定",
                },
                "limit": {
                    "type": "integer",
                    "title": "最大补充只数(可选)",
                    "default": 50,
                    "description": "不超过 WESTOCK_MAX_CALLS_PER_RUN 熔断上限",
                },
            },
        },
        description="仅补充自选股中的港股资金流到 stock_fund_flow_daily_hk（不覆盖 file 源）",
    ),
    _n("triple_volume_scan", "3倍量爆量扫描", "strategy", exec_triple_volume_scan),
    _n(
        "fina_indicator_cn",
        "A股财务指标采集",
        "cn",
        exec_fina_indicator_cn,
        description="Tushare/AkShare fina → stock_fina_indicator（CAN SLIM C/A，可回退）",
    ),
    _n(
        "index_daily_cn",
        "A股指数日线采集",
        "cn",
        exec_index_daily_cn,
        description="AkShare/Tushare → index_historical_quotes（CAN SLIM M，默认优先 AkShare）",
    ),
    # 维护/新闻
    _n("stock_shares_update", "股本同步", "maintain", exec_stock_shares),
    _n("market_news", "市场新闻采集", "news", exec_market_news),
    _n("watchlist_history", "自选股历史采集", "cn", exec_watchlist_history),
    # API 型（偏手动）
    _n(
        "cn_historical_akshare",
        "A股历史(AkShare按需)",
        "api",
        exec_cn_historical_akshare,
        supports_scheduled=False,
        param_schema=_DATE_SCHEMA,
        description="带日期/股票参数的管理端历史采集",
    ),
    _n(
        "cn_realtime_api",
        "A股实时(按需节点)",
        "api",
        exec_cn_realtime_api,
        supports_scheduled=True,
    ),
    _n(
        "cn_indicators",
        "技术指标占位",
        "api",
        exec_noop_indicators,
        supports_scheduled=False,
        param_schema={
            "type": "object",
            "properties": {
                "indicators": {
                    "type": "array",
                    "title": "技术指标",
                    "items": {
                        "type": "string",
                        "enum": ["MA", "MACD", "KDJ", "RSI", "BOLL", "MAVOL"],
                    },
                }
            },
        },
    ),
]

_BY_KEY: Dict[str, CollectionNodeDef] = {n.key: n for n in NODE_DEFS}


def get_node(key: str) -> Optional[CollectionNodeDef]:
    return _BY_KEY.get(key)


def list_node_defs() -> List[CollectionNodeDef]:
    return list(NODE_DEFS)


def list_nodes_meta() -> List[Dict[str, Any]]:
    """供前端节点库展示（不含 executor）。"""
    return [
        {
            "key": n.key,
            "name": n.name,
            "category": n.category,
            "param_schema": n.param_schema,
            "supports_scheduled": n.supports_scheduled,
            "default_params": n.default_params,
            "description": n.description,
        }
        for n in NODE_DEFS
    ]
