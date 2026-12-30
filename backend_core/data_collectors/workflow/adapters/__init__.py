"""节点执行适配：直接调用采集器，避免 import main.py 触发调度注册。"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any, Callable, Dict, Optional

from backend_core.config.config import DATA_COLLECTORS
from backend_core.data_collectors.workflow.context import NodeResult, WorkflowContext
from backend_core.data_collectors.workflow.session_guard import (
    cn_session_closed_today,
    hk_session_closed_today,
)

logger = logging.getLogger(__name__)


def _env_bool(k: str, default: bool = True) -> bool:
    v = (os.getenv(k) or "").strip().lower()
    if not v:
        return default
    return v in ("1", "true", "yes", "y", "on")


def _env_int(k: str, default: int) -> int:
    try:
        return int(os.getenv(k, str(default)))
    except ValueError:
        return default


def _wrap_cn(fn: Callable[[], Any], name: str) -> Callable[[WorkflowContext], NodeResult]:
    def _exec(ctx: WorkflowContext) -> NodeResult:
        if cn_session_closed_today():
            return NodeResult.skip(f"A股休市，跳过{name}")
        try:
            out = fn()
            return NodeResult.ok(f"{name}完成", data={"result": _safe(out)})
        except Exception as e:
            logger.exception("%s 异常", name)
            return NodeResult.fail(str(e), message=f"{name}失败")

    return _exec


def _wrap_hk(fn: Callable[[], Any], name: str) -> Callable[[WorkflowContext], NodeResult]:
    def _exec(ctx: WorkflowContext) -> NodeResult:
        if hk_session_closed_today():
            return NodeResult.skip(f"港股休市，跳过{name}")
        try:
            out = fn()
            return NodeResult.ok(f"{name}完成", data={"result": _safe(out)})
        except Exception as e:
            logger.exception("%s 异常", name)
            return NodeResult.fail(str(e), message=f"{name}失败")

    return _exec


def _wrap_plain(fn: Callable[[], Any], name: str) -> Callable[[WorkflowContext], NodeResult]:
    def _exec(ctx: WorkflowContext) -> NodeResult:
        try:
            out = fn()
            return NodeResult.ok(f"{name}完成", data={"result": _safe(out)})
        except Exception as e:
            logger.exception("%s 异常", name)
            return NodeResult.fail(str(e), message=f"{name}失败")

    return _exec


def _signal_result_data(out: Any, decision: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "result": _safe(out),
        "signal_count": decision["signal_count"],
        "signal_written": decision["written"],
        "signal_hits": decision["hits"],
        "signal_note": decision["note"],
    }


def _wrap_signal(fn: Callable[[], Any], name: str) -> Callable[[WorkflowContext], NodeResult]:
    """策略预计算节点：日志带上生成条数，失败时节点标红。"""

    def _exec(ctx: WorkflowContext) -> NodeResult:
        from backend_core.data_collectors.workflow.signal_count import classify_signal_payload

        try:
            out = fn()
            decision = classify_signal_payload(name, out)
            data = _signal_result_data(out, decision)
            if decision["skipped"]:
                return NodeResult.skip(decision["message"], data=data)
            if decision["failed"]:
                return NodeResult.fail(
                    decision["error"] or f"{name}失败",
                    message=decision["message"],
                    data=data,
                )
            return NodeResult.ok(decision["message"], data=data)
        except Exception as e:
            logger.exception("%s 异常", name)
            return NodeResult.fail(str(e), message=f"{name}失败")

    return _exec


def _safe(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, dict):
        return {str(k): _safe(val) for k, val in v.items()}
    if hasattr(v, "__len__") and not isinstance(v, (str, bytes)):
        try:
            return {"len": len(v)}
        except Exception:
            return str(v)
    return str(v)


# ---- 具体采集实现 ----

def _cn_realtime() -> Any:
    from backend_core.data_collectors.akshare.realtime import AkshareRealtimeQuoteCollector

    return AkshareRealtimeQuoteCollector(DATA_COLLECTORS.get("akshare", {})).collect_quotes()


def _cn_historical() -> Any:
    from backend_core.data_collectors.tushare.historical import HistoricalQuoteCollector

    today_str = datetime.now().strftime("%Y%m%d")
    collector = HistoricalQuoteCollector(DATA_COLLECTORS.get("tushare", {}))
    if collector.collect_historical_quotes_from_realtime(today_str):
        return {"source": "realtime", "date": today_str}
    collector.collect_historical_quotes(today_str)
    return {"source": "tushare", "date": today_str}


def _cn_index_realtime() -> Any:
    from backend_core.data_collectors.akshare.realtime_index_spot_ak import RealtimeIndexSpotAkCollector

    df = RealtimeIndexSpotAkCollector().collect_quotes()
    return {"rows": 0 if df is None else len(df)}


def _cn_index_historical() -> Any:
    from backend_core.data_collectors.akshare.cn_index_historical_collector import (
        CNIndexHistoricalCollector,
    )

    return CNIndexHistoricalCollector().collect_daily_to_historical()


def _cn_board_historical() -> Any:
    from backend_core.data_collectors.akshare.board_daily_archive import (
        run_board_daily_archive,
    )

    result = run_board_daily_archive()
    if isinstance(result, dict) and not result.get("success"):
        ths = result.get("ths") or {}
        details = ths.get("details") or []
        if details and ths.get("boards_ok", 0) == 0:
            fb = result.get("realtime_fallback") or {}
            if fb.get("success", 0) == 0:
                raise RuntimeError("同花顺板块历史归档失败")
    return result


def _cn_industry_board() -> Any:
    from backend_core.data_collectors.akshare.realtime_stock_industry_board_ak import (
        RealtimeStockIndustryBoardCollector,
    )

    RealtimeStockIndustryBoardCollector().run()
    return True


def _cn_industry_constituents() -> Any:
    from backend_core.data_collectors.akshare.industry_board_constituents_ak import (
        IndustryBoardConstituentsCollector,
    )

    IndustryBoardConstituentsCollector().run()
    return True


def _cn_turnover() -> Any:
    if not _env_bool("SCHED_AKSHARE_TURNOVER_ENABLED", False):
        return {"skipped": True, "reason": "SCHED_AKSHARE_TURNOVER_ENABLED=false"}
    from backend_core.data_collectors.akshare.historical_turnover_rate import (
        HistoricalTurnoverRateCollector,
    )

    days = _env_int("COLLECTOR_TURNOVER_RATE_DAYS", 30)
    ok = HistoricalTurnoverRateCollector(DATA_COLLECTORS.get("akshare", {})).collect_missing_turnover_rate(
        days
    )
    return {"success": ok, "days": days}


def _stock_shares() -> Any:
    from backend_core.data_collectors.akshare.stock_shares_collector import (
        StockSharesCollector,
        resolve_shares_source,
    )
    import os

    mode = (os.getenv("STOCK_SHARES_MODE") or "incremental").strip().lower()
    if mode not in ("incremental", "full"):
        mode = "incremental"
    source = resolve_shares_source()
    return StockSharesCollector(DATA_COLLECTORS.get("akshare", {})).run(
        mode=mode, source=source
    )


def _hk_realtime() -> Any:
    from backend_core.data_collectors.akshare.hk_realtime import HKRealtimeQuoteCollector

    return HKRealtimeQuoteCollector(DATA_COLLECTORS.get("akshare", {})).collect_quotes()


def _hk_historical() -> Any:
    from backend_core.data_collectors.akshare.hk_historical import HKHistoricalQuoteCollector

    today = datetime.now().strftime("%Y%m%d")
    ok = HKHistoricalQuoteCollector(DATA_COLLECTORS.get("akshare", {})).collect_historical_quotes(today)
    return {"success": ok, "date": today}


def _hk_index_realtime() -> Any:
    from backend_core.data_collectors.akshare.hk_index_realtime import HKIndexRealtimeCollector

    result = HKIndexRealtimeCollector().collect_realtime_quotes()
    return {"rows": 0 if not result else len(result)}


def _hk_index_historical() -> Any:
    from backend_core.data_collectors.akshare.hk_index_historical_collector import (
        HKIndexHistoricalCollector,
    )

    return HKIndexHistoricalCollector().collect_daily_to_historical()


def _is_period_end(market: str, period: str) -> bool:
    from datetime import date as date_cls

    from backend_api.database import SessionLocal
    from backend_api.utils.trading_calendar_utils import is_market_session_closed
    from backend_core.data_collectors.akshare.period_agg import is_last_session_day_of_period

    day = date_cls.today()
    session = SessionLocal()
    try:

        def _closed(x):
            try:
                return is_market_session_closed(session, market, x)
            except Exception:
                return False

        return is_last_session_day_of_period(day, period, is_session_closed=_closed)
    except Exception as e:
        logger.warning("%s 周期末日判定异常 period=%s: %s", market, period, e)
        return False
    finally:
        session.close()


def _etf_realtime() -> Any:
    """
    ETF 实时：拉取行情后写入 fund_realtime_quote（逻辑对齐 main.collect_etf_realtime）。
    """
    import akshare as ak
    import pandas as pd
    from sqlalchemy import text

    from backend_core.data_collectors.akshare.etf_collector import ETFCollector

    if not _env_bool("ENABLE_ETF", True):
        return {"skipped": True, "reason": "ENABLE_ETF=false"}

    df = None
    source = "em"
    for src, fetcher in (
        ("em", lambda: ak.fund_etf_spot_em()),
        ("sina", lambda: ak.fund_etf_category_sina(symbol="ETF基金")),
        ("ths", lambda: ak.fund_etf_spot_ths()),
    ):
        try:
            df = fetcher()
            source = src
            if df is not None and not getattr(df, "empty", True):
                break
        except Exception as e:
            logger.warning("ETF 实时源 %s 失败: %s", src, e)
            df = None

    if df is None or getattr(df, "empty", True):
        return {"success": False, "message": "无 ETF 实时数据"}

    collector = ETFCollector()
    session = collector.session
    now = datetime.now()
    trade_date = now.strftime("%Y-%m-%d")
    count = 0
    for _, row in df.iterrows():
        if source == "ths":
            code = str(row.get("基金代码", "") or "")
            name = str(row.get("基金名称", "") or "")
            current_price = row.get("当前-单位净值") or row.get("最新-单位净值")
            change_percent = row.get("增长率")
            pre_close = row.get("前一日-单位净值")
            volume = amount = high = low = open_price = turnover_rate = total_mv = circulating_mv = None
        else:
            code = str(row.get("代码", "") or "")
            name = str(row.get("名称", "") or "")
            current_price = row.get("最新价")
            change_percent = row.get("涨跌幅")
            volume = row.get("成交量")
            amount = row.get("成交额")
            high = row.get("最高")
            low = row.get("最低")
            open_price = row.get("今开")
            pre_close = row.get("昨收")
            turnover_rate = row.get("换手率") if source == "em" else None
            total_mv = row.get("总市值") if source == "em" else None
            circulating_mv = row.get("流通市值") if source == "em" else None

        if not code:
            continue
        if code.startswith("sh") or code.startswith("sz"):
            code = code[2:]

        def _f(v):
            try:
                return float(v) if v is not None and pd.notna(v) else None
            except Exception:
                return None

        session.execute(
            text(
                """
                INSERT INTO fund_basic_info (code, name, fund_type, collect_enabled, created_at, updated_at)
                VALUES (:code, :name, 'ETF', TRUE, :now, :now)
                ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name, updated_at = EXCLUDED.updated_at
                """
            ),
            {"code": code, "name": name, "now": now},
        )
        session.execute(
            text(
                """
                INSERT INTO fund_realtime_quote (
                    code, trade_date, name, current_price, change_percent, volume, amount,
                    high, low, open, pre_close, turnover_rate, total_market_value,
                    circulating_market_value, update_time
                ) VALUES (
                    :code, :trade_date, :name, :current_price, :change_percent, :volume, :amount,
                    :high, :low, :open, :pre_close, :turnover_rate, :total_market_value,
                    :circulating_market_value, :update_time
                )
                ON CONFLICT (code, trade_date) DO UPDATE SET
                    name = EXCLUDED.name,
                    current_price = EXCLUDED.current_price,
                    change_percent = EXCLUDED.change_percent,
                    volume = EXCLUDED.volume,
                    amount = EXCLUDED.amount,
                    high = EXCLUDED.high,
                    low = EXCLUDED.low,
                    open = EXCLUDED.open,
                    pre_close = EXCLUDED.pre_close,
                    turnover_rate = EXCLUDED.turnover_rate,
                    total_market_value = EXCLUDED.total_market_value,
                    circulating_market_value = EXCLUDED.circulating_market_value,
                    update_time = EXCLUDED.update_time
                """
            ),
            {
                "code": code,
                "trade_date": trade_date,
                "name": name,
                "current_price": _f(current_price),
                "change_percent": _f(change_percent),
                "volume": _f(volume),
                "amount": _f(amount),
                "high": _f(high),
                "low": _f(low),
                "open": _f(open_price),
                "pre_close": _f(pre_close),
                "turnover_rate": _f(turnover_rate),
                "total_market_value": _f(total_mv),
                "circulating_market_value": _f(circulating_mv),
                "update_time": now,
            },
        )
        count += 1
    session.commit()
    return {"rows": count, "source": source}


def _etf_historical() -> Any:
    from backend_core.data_collectors.akshare.etf_collector import ETFCollector

    if not _env_bool("ENABLE_ETF", True):
        return {"skipped": True, "reason": "ENABLE_ETF=false"}
    today_str = datetime.now().strftime("%Y-%m-%d")
    collector = ETFCollector()
    collector.sync_etf_list()
    if collector.collect_historical_quotes_from_realtime(today_str):
        return {"source": "realtime", "date": today_str}
    collector.collect_historical_data(start_date=today_str, end_date=today_str)
    return {"source": "api", "date": today_str}


def _gen_cn_weekly() -> Any:
    from backend_core.data_collectors.akshare.weekly_collector import WeeklyDataGenerator

    return WeeklyDataGenerator().generate_current_week_data()


def _gen_cn_monthly() -> Any:
    from backend_core.data_collectors.akshare.monthly_collector import MonthlyDataGenerator

    if not _is_period_end("CN", "monthly"):
        return {"skipped": True, "reason": "非月末交易日"}
    return MonthlyDataGenerator().generate_current_month_data()


def _gen_cn_quarterly() -> Any:
    from backend_core.data_collectors.akshare.quarterly_collector import QuarterlyDataGenerator

    if not _is_period_end("CN", "quarterly"):
        return {"skipped": True, "reason": "非季末交易日"}
    return QuarterlyDataGenerator().generate_current_quarter_data()


def _gen_cn_semiannual() -> Any:
    from backend_core.data_collectors.akshare.semiannual_collector import SemiAnnualDataGenerator

    if not _is_period_end("CN", "semiannual"):
        return {"skipped": True, "reason": "非半年末交易日"}
    return SemiAnnualDataGenerator().generate_current_semiannual_data()


def _gen_cn_annual() -> Any:
    from backend_core.data_collectors.akshare.annual_collector import AnnualDataGenerator

    if not _is_period_end("CN", "annual"):
        return {"skipped": True, "reason": "非年末交易日"}
    return AnnualDataGenerator().generate_current_annual_data()


def _gen_hk_weekly() -> Any:
    from backend_core.data_collectors.akshare.hk_weekly_collector import HKWeeklyDataGenerator

    return HKWeeklyDataGenerator().generate_current_week_data()


def _gen_hk_monthly() -> Any:
    from backend_core.data_collectors.akshare.hk_monthly_collector import HKMonthlyDataGenerator

    if not _is_period_end("HK", "monthly"):
        return {"skipped": True, "reason": "非月末交易日"}
    return HKMonthlyDataGenerator().generate_current_month_data()


def _gen_hk_quarterly() -> Any:
    from backend_core.data_collectors.akshare.hk_quarterly_collector import HKQuarterlyDataGenerator

    if not _is_period_end("HK", "quarterly"):
        return {"skipped": True, "reason": "非季末交易日"}
    return HKQuarterlyDataGenerator().generate_current_quarter_data()


def _gen_hk_semiannual() -> Any:
    from backend_core.data_collectors.akshare.hk_semiannual_collector import HKSemiAnnualDataGenerator

    if not _is_period_end("HK", "semiannual"):
        return {"skipped": True, "reason": "非半年末交易日"}
    return HKSemiAnnualDataGenerator().generate_current_semiannual_data()


def _gen_hk_annual() -> Any:
    from backend_core.data_collectors.akshare.hk_annual_collector import HKAnnualDataGenerator

    if not _is_period_end("HK", "annual"):
        return {"skipped": True, "reason": "非年末交易日"}
    return HKAnnualDataGenerator().generate_current_annual_data()

def _gms_cn() -> Any:
    from backend_core.strategies.gms.scheduled_precompute import scheduled_gms_signals_cn

    return scheduled_gms_signals_cn()


def _weekly_mf_cn() -> Any:
    from backend_core.strategies.gms.scheduled_precompute import scheduled_weekly_mf_cn

    return scheduled_weekly_mf_cn()


def _truthy_param(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if val is None:
        return False
    return str(val).strip().lower() in ("1", "true", "yes", "y", "on")


def exec_gms_signals_weekly_cn(ctx: WorkflowContext) -> NodeResult:
    """GMS 周线预计算；支持节点参数 force / as_of(trade_date)。"""
    from backend_core.data_collectors.workflow.signal_count import classify_signal_payload
    from backend_core.strategies.gms.scheduled_precompute import (
        scheduled_gms_signals_weekly_cn,
    )

    force = False
    as_of = None
    for src in (ctx.node_params or {}, ctx.params or {}):
        if _truthy_param(src.get("force") or src.get("force_recompute")):
            force = True
        if not as_of:
            for key in ("as_of", "trade_date", "end_date", "start_date"):
                if src.get(key):
                    as_of = str(src.get(key)).strip()[:10]
                    break
    try:
        out = scheduled_gms_signals_weekly_cn(force=force, as_of=as_of)
        decision = classify_signal_payload("GMS周线信号预计算(A股)", out)
        data = _signal_result_data(out, decision)
        data["force"] = force
        if as_of:
            data["as_of"] = as_of
        if decision["skipped"]:
            return NodeResult.skip(decision["message"], data=data)
        if decision["failed"]:
            return NodeResult.fail(
                decision["error"] or "GMS周线信号预计算(A股)失败",
                message=decision["message"],
                data=data,
            )
        return NodeResult.ok(decision["message"], data=data)
    except Exception as e:
        logger.exception("GMS周线信号预计算(A股) 异常")
        return NodeResult.fail(str(e), message="GMS周线信号预计算(A股)失败")


def _urt_cn() -> Any:
    from backend_core.strategies.urt.scheduled_precompute import scheduled_urt_signals_cn

    return scheduled_urt_signals_cn()


def _gms_hk() -> Any:
    from backend_core.strategies.gms.scheduled_precompute import scheduled_gms_signals_hk

    return scheduled_gms_signals_hk()


def _urt_hk() -> Any:
    from backend_core.strategies.urt.scheduled_precompute import scheduled_urt_signals_hk

    return scheduled_urt_signals_hk()


def _sbbr_cn() -> Any:
    from backend_core.strategies.sbbr.scheduled_precompute import scheduled_sbbr_signals_cn

    return scheduled_sbbr_signals_cn()


def _adj_factor_cn_daily() -> Any:
    from backend_core.strategies.rpe.adj_factor_gate import scheduled_adj_factor_cn_daily

    return scheduled_adj_factor_cn_daily()


def _rpe_cn() -> Any:
    from backend_core.strategies.rpe.scheduled_precompute import scheduled_rpe_signals_cn

    return scheduled_rpe_signals_cn()


def exec_csb_cn(ctx: WorkflowContext) -> NodeResult:
    """CSB 信号预计算。支持单日 trade_date 或 start_date/end_date 区间补算。"""
    from backend_core.data_collectors.workflow.signal_count import classify_signal_payload
    from backend_core.strategies.csb.scheduled_precompute import scheduled_csb_signals_cn

    trade_date: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    purge_first: Optional[bool] = None
    force = False
    for src in (ctx.node_params or {}, ctx.params or {}):
        if not isinstance(src, dict):
            continue
        if not trade_date and src.get("trade_date"):
            trade_date = str(src.get("trade_date")).strip()[:10]
        if not start_date and src.get("start_date"):
            start_date = str(src.get("start_date")).strip()[:10]
        if not end_date and src.get("end_date"):
            end_date = str(src.get("end_date")).strip()[:10]
        if purge_first is None and "purge_first" in src:
            purge_first = _truthy_param(src.get("purge_first"))
        if _truthy_param(src.get("force") or src.get("force_recompute")):
            force = True

    explicit_date = bool(trade_date or start_date or end_date)
    # 区间补算默认先清旧 trace；单日/日终默认不清
    if purge_first is None:
        purge_first = bool(start_date or end_date)
    if not explicit_date and not force and cn_session_closed_today():
        return NodeResult.skip("A股休市，跳过CSB信号预计算")

    try:
        result = scheduled_csb_signals_cn(
            trade_date=trade_date,
            start_date=start_date,
            end_date=end_date,
            purge_first=bool(purge_first),
        )
        decision = classify_signal_payload("CSB信号预计算", result)
        data = _signal_result_data(result, decision)
        if trade_date:
            data["trade_date"] = trade_date
        if start_date:
            data["start_date"] = start_date
        if end_date:
            data["end_date"] = end_date
        if purge_first:
            data["purge_first"] = True
        if decision["skipped"]:
            return NodeResult.skip(decision["message"], data=data)
        if decision["failed"]:
            return NodeResult.fail(
                decision["error"] or "CSB信号预计算失败",
                message=decision["message"],
                data=data,
            )
        return NodeResult.ok(decision["message"], data=data)
    except Exception as e:
        logger.exception("CSB信号预计算 异常")
        return NodeResult.fail(str(e), message="CSB信号预计算失败")


def exec_smc_strategy_cn(ctx: WorkflowContext) -> NodeResult:
    """SMC 独立策略信号预计算（买入层 + 观察层）。支持单日 trade_date 或 start_date/end_date 区间补算。"""
    from backend_core.data_collectors.workflow.signal_count import classify_signal_payload
    from backend_core.strategies.smc.scheduled_precompute import scheduled_smc_signals_cn

    trade_date: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    purge_first: Optional[bool] = None
    force = False
    for src in (ctx.node_params or {}, ctx.params or {}):
        if not isinstance(src, dict):
            continue
        if not trade_date and src.get("trade_date"):
            trade_date = str(src.get("trade_date")).strip()[:10]
        if not start_date and src.get("start_date"):
            start_date = str(src.get("start_date")).strip()[:10]
        if not end_date and src.get("end_date"):
            end_date = str(src.get("end_date")).strip()[:10]
        if purge_first is None and "purge_first" in src:
            purge_first = _truthy_param(src.get("purge_first"))
        if _truthy_param(src.get("force") or src.get("force_recompute")):
            force = True

    explicit_date = bool(trade_date or start_date or end_date)
    if purge_first is None:
        purge_first = bool(start_date or end_date)
    if not explicit_date and not force and cn_session_closed_today():
        return NodeResult.skip("A股休市，跳过SMC策略信号预计算")

    try:
        result = scheduled_smc_signals_cn(
            trade_date=trade_date,
            start_date=start_date,
            end_date=end_date,
            purge_first=bool(purge_first),
        )
        decision = classify_signal_payload("SMC策略信号预计算", result)
        data = _signal_result_data(result, decision)
        if trade_date:
            data["trade_date"] = trade_date
        if start_date:
            data["start_date"] = start_date
        if end_date:
            data["end_date"] = end_date
        if purge_first:
            data["purge_first"] = True
        if decision["skipped"]:
            return NodeResult.skip(decision["message"], data=data)
        if decision["failed"]:
            return NodeResult.fail(
                decision["error"] or "SMC策略信号预计算失败",
                message=decision["message"],
                data=data,
            )
        return NodeResult.ok(decision["message"], data=data)
    except Exception as e:
        logger.exception("SMC策略信号预计算 异常")
        return NodeResult.fail(str(e), message="SMC策略信号预计算失败")


def _resolve_csb_backtest_window(
    *,
    period_mode: Optional[str] = None,
    year: Any = None,
    recent_years: Any = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    today: Optional[date] = None,
) -> Tuple[str, str, str]:
    """解析 CSB 回测工作流节点的起止日期与标签。

    优先级：
    1) 显式 start_date / end_date（或 period_mode='range'）
    2) 指定自然年 year（如 2025 -> 2025-01-01 ~ 2025-12-31；当年截止 today）
    3) recent_years（默认 1 年 -> today-365天 ~ today）
    """
    from datetime import date as _date, timedelta as _timedelta

    ref_today = today or _date.today()
    mode = str(period_mode or "").strip().lower()
    sd = str(start_date or "").strip()[:10]
    ed = str(end_date or "").strip()[:10]

    if mode != "year" and (sd or ed):
        if sd and not ed:
            ed = ref_today.isoformat()
        elif ed and not sd:
            end_d = _date.fromisoformat(ed)
            sd = (end_d - _timedelta(days=365)).isoformat()
        if sd > ed:
            sd, ed = ed, sd
        return sd, ed, f"{sd}~{ed}"

    if year not in (None, ""):
        y = int(year)
        if y < 2000 or y > ref_today.year + 1:
            raise ValueError(f"无效回测年份: {year}")
        sd_y = f"{y:04d}-01-01"
        ed_d = min(_date(y, 12, 31), ref_today)
        ed_y = ed_d.isoformat()
        if sd_y > ed_y:
            sd_y = ed_y
        return sd_y, ed_y, f"{y}年"

    yrs = 1
    if recent_years not in (None, ""):
        yrs = max(1, min(10, int(recent_years)))
    ed_r = ref_today.isoformat()
    sd_r = (ref_today - _timedelta(days=365 * yrs)).isoformat()
    return sd_r, ed_r, f"近{yrs}年"


def exec_csb_backtest_cn(ctx: WorkflowContext) -> NodeResult:
    """CSB 策略回测工作流节点：支持按时间段或按年回测，报告入库供管理端查询。"""
    from backend_api.database import SessionLocal
    from backend_core.strategies.csb import backtest_storage
    from backend_core.strategies.csb.backtest_presets import apply_backtest_preset
    from backend_core.strategies.csb.backtest_runner import run_csb_backtest

    merged: Dict[str, Any] = {}
    for src in (ctx.params or {}, ctx.node_params or {}):
        if isinstance(src, dict):
            merged.update({k: v for k, v in src.items() if v is not None and v != ""})

    try:
        sd, ed, period_label = _resolve_csb_backtest_window(
            period_mode=merged.get("period_mode"),
            year=merged.get("year"),
            recent_years=merged.get("recent_years"),
            start_date=merged.get("start_date"),
            end_date=merged.get("end_date"),
        )
    except Exception as e:
        return NodeResult.fail(str(e), message=f"CSB策略回测参数错误: {e}")

    preset_id = str(merged.get("preset_id") or "").strip()
    task_cfg: Dict[str, Any] = {
        "start_date": sd,
        "end_date": ed,
        "exit_mode": str(merged.get("exit_mode") or "structure_exit"),
        "use_trace": _truthy_param(merged.get("use_trace")) if "use_trace" in merged else True,
        "source": "workflow",
        "period_mode": str(merged.get("period_mode") or ("year" if merged.get("year") else "range")),
        "year": int(merged["year"]) if merged.get("year") not in (None, "") else None,
        "compare_hit_rate": False,
    }
    for key in (
        "strategy_config_id",
        "min_score",
        "horizon_days",
        "target_pct",
        "target_pct_max",
        "min_channel_width_pct",
        "min_touch_count",
        "max_touch_count",
        "max_signals_per_board",
    ):
        if key in merged:
            task_cfg[key] = merged[key]
    if preset_id:
        try:
            task_cfg = apply_backtest_preset(preset_id, task_cfg)
        except KeyError:
            return NodeResult.fail(f"未知预设: {preset_id}", message=f"CSB回测预设不存在: {preset_id}")

    task_name = str(merged.get("task_name") or "").strip() or f"CSB工作流回测_{period_label}"
    task_id: Optional[str] = None
    db = SessionLocal()
    try:
        task_id = backtest_storage.create_task(task_cfg, name=task_name)

        def _progress(pct: int, msg: str) -> None:
            try:
                backtest_storage.update_task_progress(task_id, pct, msg, log_line=msg)
            except Exception:
                pass

        bt_filters = {
            k: task_cfg.get(k)
            for k in (
                "min_touch_count",
                "max_touch_count",
                "min_channel_width_pct",
                "min_entry_pos_in_channel",
                "probe_min_score",
                "max_signals_per_day",
                "max_signals_per_board",
                "allowed_signal_types",
            )
            if task_cfg.get(k) is not None
        }
        result = run_csb_backtest(
            db,
            start_date=sd,
            end_date=ed,
            strategy_config_id=task_cfg.get("strategy_config_id"),
            target_pct=task_cfg.get("target_pct"),
            target_pct_max=task_cfg.get("target_pct_max"),
            horizon_days=task_cfg.get("horizon_days"),
            min_score=task_cfg.get("min_score"),
            use_trace=bool(task_cfg.get("use_trace", True)),
            exit_mode=str(task_cfg.get("exit_mode") or "structure_exit"),
            progress_cb=_progress,
            backtest_filters=bt_filters or None,
            defense_overrides=task_cfg.get("defense_overrides") if isinstance(task_cfg.get("defense_overrides"), dict) else None,
        )
        summary = result.get("summary") or {}
        details = result.get("details") or []
        backtest_storage.complete_task(task_id, summary=summary, details_rows=details)

        analysis = summary.get("analysis_report") if isinstance(summary.get("analysis_report"), dict) else {}
        conclusion = str(analysis.get("conclusion") or "")
        suggestions = analysis.get("suggestions") if isinstance(analysis.get("suggestions"), list) else []
        msg = (
            f"CSB策略回测完成（{period_label}）：{summary.get('total_signals', 0)} 笔，"
            f"均盈亏 {summary.get('avg_pnl_pct', 0)}%，命中率 {round(float(summary.get('hit_rate') or 0) * 100, 2)}%，"
            f"评级「{analysis.get('overall_grade') or '-'}」，报告ID {task_id[:8]}"
        )
        return NodeResult.ok(
            msg,
            data={
                "task_id": task_id,
                "report_id": task_id,
                "task_name": task_name,
                "start_date": sd,
                "end_date": ed,
                "period_label": period_label,
                "total_signals": summary.get("total_signals", 0),
                "hit_rate": summary.get("hit_rate", 0.0),
                "win_rate": summary.get("win_rate", 0.0),
                "avg_pnl_pct": summary.get("avg_pnl_pct", 0.0),
                "bad_rate": summary.get("bad_rate", 0.0),
                "overall_grade": analysis.get("overall_grade"),
                "conclusion": conclusion,
                "suggestions_count": len(suggestions),
            },
        )
    except Exception as e:
        logger.exception("CSB策略回测工作流节点异常")
        if task_id:
            try:
                backtest_storage.fail_task(task_id, str(e))
            except Exception:
                pass
        return NodeResult.fail(str(e), message="CSB策略回测失败", data={"task_id": task_id})
    finally:
        db.close()


def _cupb_cn() -> Any:
    from backend_core.strategies.cup_bottom.scheduled_precompute import scheduled_cupb_signals_cn

    return scheduled_cupb_signals_cn()


def exec_sepa_cn(ctx: WorkflowContext) -> NodeResult:
    """SEPA 买点预计算。未指定 trade_date 时用库内最新行情日。"""
    try:
        from backend_core.analysis.sepa.scheduled_precompute import run_sepa_precompute

        trade_date = None
        if _has_explicit_trade_date(ctx):
            trade_date = _resolve_node_trade_date(ctx)
        result = run_sepa_precompute(trade_date=trade_date)
        from backend_core.data_collectors.workflow.signal_count import classify_signal_payload

        decision = classify_signal_payload("SEPA买点信号预计算", result)
        data = _signal_result_data(result, decision)
        if decision["skipped"]:
            return NodeResult.skip(decision["message"], data=data)
        if decision["failed"]:
            return NodeResult.fail(
                decision["error"] or "SEPA 预计算失败",
                message=decision["message"],
                data=data,
            )
        return NodeResult.ok(decision["message"], data=data)
    except Exception as e:
        logger.exception("SEPA买点信号预计算 异常")
        return NodeResult.fail(str(e), message="SEPA买点信号预计算失败")


def _rs_rating_cn() -> Any:
    from backend_core.indicators.rs_rating.scheduled_precompute import scheduled_rs_rating_cn

    result = scheduled_rs_rating_cn()
    if isinstance(result, dict) and result.get("ok") is False:
        raise RuntimeError(result.get("error") or "RS Rating 预计算失败")
    return result


def _rs_rating_hk() -> Any:
    from backend_core.indicators.rs_rating.scheduled_precompute_hk import scheduled_rs_rating_hk

    result = scheduled_rs_rating_hk()
    if isinstance(result, dict) and result.get("ok") is False:
        raise RuntimeError(result.get("error") or "港股 RS Rating 预计算失败")
    return result


def _fina_indicator_cn() -> Any:
    """A 股财务指标增量采集（CAN SLIM C/A）。Tushare 优先，可回退 AkShare。"""
    import logging
    import os

    from backend_core.data_collectors.tushare.fina_indicator import (
        run_fina_indicator_collect_auto,
    )

    log = logging.getLogger(__name__)
    years = _env_int("CANSLIM_FINA_YEARS_BACK", 4)
    max_stocks_raw = (os.getenv("CANSLIM_FINA_MAX_STOCKS") or "").strip()
    max_stocks = int(max_stocks_raw) if max_stocks_raw.isdigit() else None
    source = (os.getenv("CANSLIM_FINA_SOURCE") or "auto").strip().lower()
    log.info(
        "节点 fina_indicator_cn 开始 source=%s years_back=%s max_stocks=%s",
        source,
        years,
        max_stocks,
    )
    result = run_fina_indicator_collect_auto(years_back=years, max_stocks=max_stocks)
    log.info(
        "节点 fina_indicator_cn 结束 success=%s source=%s ok=%s fail=%s rows=%s",
        (result or {}).get("success") if isinstance(result, dict) else None,
        (result or {}).get("source") if isinstance(result, dict) else None,
        (result or {}).get("ok") if isinstance(result, dict) else None,
        (result or {}).get("fail") if isinstance(result, dict) else None,
        (result or {}).get("rows") if isinstance(result, dict) else None,
    )
    if isinstance(result, dict) and not result.get("success"):
        raise RuntimeError(result.get("error") or "fina_indicator 采集失败")
    return result


def _index_daily_cn() -> Any:
    """A 股指数日线。默认优先 AkShare，失败可回退 Tushare。"""
    from backend_core.data_collectors.tushare.index_daily import (
        run_index_daily_collect_auto,
    )

    years = _env_int("CANSLIM_INDEX_YEARS_BACK", 3)
    result = run_index_daily_collect_auto(years_back=years)
    if isinstance(result, dict) and not result.get("success"):
        raise RuntimeError("index_daily 采集失败")
    return result


def _market_news() -> Any:
    from backend_core.data_collectors.news_collector import NewsCollector

    return NewsCollector().collect_and_save_market_news()


def _watchlist_history() -> Any:
    from backend_core.data_collectors.akshare.watchlist_history_collector import (
        collect_watchlist_history,
    )

    return collect_watchlist_history()


def _triple_volume_scan() -> Any:
    from backend_api.database import SessionLocal
    from backend_core.strategies.triple_volume_observe.scan_job import run_triple_volume_scan

    db = SessionLocal()
    try:
        return run_triple_volume_scan(db)
    finally:
        db.close()


# 导出包装后的执行器
exec_cn_realtime = _wrap_cn(_cn_realtime, "A股实时采集")
exec_cn_historical = _wrap_cn(_cn_historical, "A股日K采集")
exec_cn_index_realtime = _wrap_cn(_cn_index_realtime, "A股指数实时")
exec_cn_index_historical = _wrap_cn(_cn_index_historical, "A股指数历史归档")
exec_cn_industry_board = _wrap_cn(_cn_industry_board, "行业板块实时")
exec_cn_board_historical = _wrap_cn(_cn_board_historical, "同花顺板块历史归档")
exec_cn_industry_constituents = _wrap_plain(_cn_industry_constituents, "行业板块成分股")
exec_cn_turnover = _wrap_plain(_cn_turnover, "历史换手率")
exec_stock_shares = _wrap_plain(_stock_shares, "股本同步")
exec_hk_realtime = _wrap_hk(_hk_realtime, "港股实时采集")
exec_hk_historical = _wrap_hk(_hk_historical, "港股日K采集")
exec_hk_index_realtime = _wrap_hk(_hk_index_realtime, "港股指数实时")
exec_hk_index_historical = _wrap_hk(_hk_index_historical, "港股指数历史")
exec_etf_realtime = _wrap_cn(_etf_realtime, "ETF实时")
exec_etf_historical = _wrap_cn(_etf_historical, "ETF历史")
exec_cn_weekly = _wrap_cn(_gen_cn_weekly, "A股周K")
exec_cn_monthly = _wrap_cn(_gen_cn_monthly, "A股月K")
exec_cn_quarterly = _wrap_cn(_gen_cn_quarterly, "A股季K")
exec_cn_semiannual = _wrap_cn(_gen_cn_semiannual, "A股半年K")
exec_cn_annual = _wrap_cn(_gen_cn_annual, "A股年K")
exec_hk_weekly = _wrap_hk(_gen_hk_weekly, "港股周K")
exec_hk_monthly = _wrap_hk(_gen_hk_monthly, "港股月K")
exec_hk_quarterly = _wrap_hk(_gen_hk_quarterly, "港股季K")
exec_hk_semiannual = _wrap_hk(_gen_hk_semiannual, "港股半年K")
exec_hk_annual = _wrap_hk(_gen_hk_annual, "港股年K")
exec_gms_cn = _wrap_signal(_gms_cn, "GMS信号预计算(A股)")
exec_gms_hk = _wrap_signal(_gms_hk, "GMS信号预计算(港股)")
exec_weekly_mf_cn = _wrap_plain(_weekly_mf_cn, "A股周频MF")
# exec_gms_signals_weekly_cn 在上方定义为 ctx 感知执行器（支持 force）
exec_urt_cn = _wrap_signal(_urt_cn, "URT信号预计算(A股)")
exec_urt_hk = _wrap_signal(_urt_hk, "URT信号预计算(港股)")
exec_sbbr_cn = _wrap_signal(_sbbr_cn, "SBBR信号预计算")
exec_adj_factor_cn_daily = _wrap_signal(_adj_factor_cn_daily, "A股复权因子日更")
exec_rpe_cn = _wrap_signal(_rpe_cn, "RPE信号预计算")
# exec_csb_cn 在上方定义为 ctx 感知执行器（支持 trade_date / start_date / end_date）
exec_cupb_cn = _wrap_signal(_cupb_cn, "CUPB信号预计算")
exec_rs_rating_cn = _wrap_plain(_rs_rating_cn, "A股相对强度RS预计算")
exec_rs_rating_hk = _wrap_plain(_rs_rating_hk, "港股相对强度RS预计算")
exec_fina_indicator_cn = _wrap_plain(_fina_indicator_cn, "A股财务指标采集")
exec_index_daily_cn = _wrap_plain(_index_daily_cn, "A股指数日线采集")
exec_market_news = _wrap_plain(_market_news, "市场新闻采集")
exec_watchlist_history = _wrap_plain(_watchlist_history, "自选股历史")
exec_triple_volume_scan = _wrap_plain(_triple_volume_scan, "3倍量扫描")


def _structure_ideas_note(result: Any) -> str:
    if not isinstance(result, dict):
        return ""
    err = result.get("structure_ideas_error")
    if err:
        return f"；结构资金失败: {err}"
    ideas = ((result.get("structure_ideas") or {}).get("ideas")) or []
    if not ideas:
        return ""
    total = 0
    for idea in ideas:
        counts = idea.get("counts") or {}
        total += int(counts.get("executable") or 0) + int(counts.get("watch") or 0)
    return f"；结构资金 {len(ideas)} 思路/{total} 条"


def _stock_recommend_brief() -> Any:
    from backend_core.recommend.scheduled import run_recommend_brief_job

    result = run_recommend_brief_job()
    if isinstance(result, dict) and result.get("ok") is False:
        raise RuntimeError(result.get("error") or "推荐简报生成失败")
    return result


def _stock_recommend_brief_late() -> Any:
    """尾盘确认：仅刷新日报 late_run。"""
    from backend_core.recommend.scheduled import run_recommend_brief_job

    result = run_recommend_brief_job(late_run=True, horizons=["daily"])
    if isinstance(result, dict) and result.get("ok") is False:
        raise RuntimeError(result.get("error") or "推荐简报尾盘确认失败")
    return result


def exec_stock_recommend_brief(ctx: WorkflowContext) -> NodeResult:
    try:
        out = _stock_recommend_brief()
        note = _structure_ideas_note(out)
        if isinstance(out, dict) and out.get("structure_ideas_error"):
            # 简报已落库，但结构资金失败：节点标红，避免监控误以为「结构资金也完成」。
            return NodeResult.fail(
                str(out.get("structure_ideas_error")),
                message=f"个股推荐简报完成{note}",
                data={"result": _safe(out)},
            )
        return NodeResult.ok(f"个股推荐简报完成{note}", data={"result": _safe(out)})
    except Exception as e:
        logger.exception("个股推荐简报 异常")
        return NodeResult.fail(str(e), message="个股推荐简报失败")


exec_stock_recommend_brief_late = _wrap_plain(
    _stock_recommend_brief_late, "个股推荐简报尾盘确认"
)


def _resolve_node_trade_date(ctx: WorkflowContext) -> Optional[str]:
    """从节点参数 / 流程覆盖参数 / 上下文解析交易日（YYYY-MM-DD）。"""
    for src in (ctx.node_params, ctx.params):
        if not src:
            continue
        raw = src.get("trade_date") or src.get("end_date")
        if raw:
            return str(raw)[:10]
    if ctx.trade_date:
        return ctx.trade_date.isoformat()
    if ctx.end_date:
        return str(ctx.end_date)[:10]
    return None


def _has_explicit_trade_date(ctx: WorkflowContext) -> bool:
    """节点或流程级是否显式指定了交易日（不含 ctx 默认当日）。"""
    for src in (ctx.node_params, ctx.params):
        if not src:
            continue
        if src.get("trade_date") or src.get("end_date"):
            return True
    return False


# 兼容旧测试名
_resolve_macd_trade_date = _resolve_node_trade_date


def exec_hk_fund_flow_daily(ctx: WorkflowContext) -> NodeResult:
    """港股资金流向文件日采；可经节点参数 trade_date 指定交易日（补采历史日）。"""
    if not _has_explicit_trade_date(ctx) and hk_session_closed_today():
        return NodeResult.skip("港股休市，跳过港股资金流向文件日采")
    try:
        from backend_core.data_collectors.akshare.hk_fund_flow_from_file import (
            collect_hk_fund_flow_from_file,
        )

        trade_date = _resolve_node_trade_date(ctx)
        result = collect_hk_fund_flow_from_file(trade_date=trade_date)
        if isinstance(result, dict) and not result.get("success"):
            return NodeResult.fail(
                result.get("error") or "港股资金流向文件采集失败",
                message="港股资金流向文件日采失败",
            )
        return NodeResult.ok(
            "港股资金流向文件日采完成",
            data={"result": _safe(result), "trade_date": trade_date},
        )
    except Exception as e:
        logger.exception("港股资金流向文件日采异常")
        return NodeResult.fail(str(e), message="港股资金流向文件日采失败")


def exec_hk_watchlist_fund_flow_westock(ctx: WorkflowContext) -> NodeResult:
    """自选股港股资金流每日补充（WeStockClient 小池子，受熔断上限保护）。"""
    if not _has_explicit_trade_date(ctx) and hk_session_closed_today():
        return NodeResult.skip("港股休市，跳过自选股港股资金流(westock)补充")
    try:
        from backend_core.data_collectors.westock.hk_fund_flow import (
            collect_westock_watchlist_hk_fund_flow,
        )

        trade_date = _resolve_node_trade_date(ctx) if _has_explicit_trade_date(ctx) else None
        limit_val = ctx.node_params.get("limit") if isinstance(ctx.node_params, dict) else None
        limit_n = int(limit_val) if limit_val else None
        result = collect_westock_watchlist_hk_fund_flow(trade_date=trade_date, limit=limit_n)
        if isinstance(result, dict) and not result.get("success"):
            return NodeResult.fail(
                result.get("error") or "自选股港股资金流(westock)补充失败",
                message="自选股港股资金流(westock)补充失败",
            )
        return NodeResult.ok(
            "自选股港股资金流(westock)补充完成",
            data={"result": _safe(result), "trade_date": trade_date},
        )
    except Exception as e:
        logger.exception("自选股港股资金流(westock)补充异常")
        return NodeResult.fail(str(e), message="自选股港股资金流(westock)补充失败")


def exec_ths_fund_flow_daily(ctx: WorkflowContext) -> NodeResult:
    """同花顺个股资金流日采；可指定交易日补历史。"""
    if not _has_explicit_trade_date(ctx) and cn_session_closed_today():
        return NodeResult.skip("A股休市，跳过同花顺资金流入流出日采")
    try:
        from backend_core.data_collectors.akshare.ths_fund_flow_daily import (
            collect_ths_fund_flow_daily,
        )

        trade_date = _resolve_node_trade_date(ctx)
        result = collect_ths_fund_flow_daily(trade_date=trade_date)
        return NodeResult.ok(
            "同花顺资金流入流出日采完成",
            data={"result": _safe(result), "trade_date": trade_date},
        )
    except Exception as e:
        logger.exception("同花顺资金流入流出日采异常")
        return NodeResult.fail(str(e), message="同花顺资金流入流出日采失败")


def exec_em_stock_fund_flow_daily(ctx: WorkflowContext) -> NodeResult:
    """东财个股主力/分档资金流日采；活跃池增量 upsert。"""
    if not _has_explicit_trade_date(ctx) and cn_session_closed_today():
        return NodeResult.skip("A股休市，跳过东财个股主力资金流日采")
    try:
        from backend_core.data_collectors.akshare.em_stock_fund_flow_daily import (
            collect_em_stock_fund_flow_daily,
        )

        trade_date = _resolve_node_trade_date(ctx)
        # 指定交易日时只落该日；日常跑近几日
        result = collect_em_stock_fund_flow_daily(trade_date=trade_date)
        if isinstance(result, dict) and result.get("success") is False:
            return NodeResult.fail(
                result.get("error") or "东财个股资金流采集失败",
                message="东财个股主力资金流日采失败",
            )
        return NodeResult.ok(
            "东财个股主力资金流日采完成",
            data={"result": _safe(result), "trade_date": trade_date},
        )
    except Exception as e:
        logger.exception("东财个股主力资金流日采异常")
        return NodeResult.fail(str(e), message="东财个股主力资金流日采失败")


def exec_tushare_moneyflow_daily(ctx: WorkflowContext) -> NodeResult:
    """Tushare moneyflow 全市场单日补档，写入 stock_fund_flow_em_daily。"""
    if not _has_explicit_trade_date(ctx) and cn_session_closed_today():
        return NodeResult.skip("A股休市，跳过 Tushare 个股资金流向")
    try:
        from backend_core.data_collectors.tushare.moneyflow import (
            collect_tushare_moneyflow_for_date,
        )

        trade_date = _resolve_node_trade_date(ctx)
        if not trade_date:
            trade_date = datetime.now().strftime("%Y-%m-%d")
        result = collect_tushare_moneyflow_for_date(trade_date)
        if isinstance(result, dict) and result.get("success") is False:
            return NodeResult.fail(
                result.get("error") or "Tushare moneyflow 采集失败",
                message="Tushare 个股资金流向日采失败",
            )
        return NodeResult.ok(
            "Tushare 个股资金流向日采完成",
            data={"result": _safe(result), "trade_date": trade_date},
        )
    except Exception as e:
        logger.exception("Tushare 个股资金流向日采异常")
        return NodeResult.fail(str(e), message="Tushare 个股资金流向日采失败")


def _prev_friday_date(as_of: Optional[datetime] = None) -> str:
    """相对 as_of（默认今天）回溯到最近一个周五，YYYY-MM-DD。"""
    from datetime import timedelta

    d = (as_of or datetime.now()).date()
    while d.weekday() != 4:  # Friday
        d = d - timedelta(days=1)
    return d.isoformat()


def _prev_cn_trade_date(as_of: Optional[datetime] = None) -> str:
    """上一 A 股交易日（YYYY-MM-DD）。

    两融明细为交易所 T+1 披露（约次日 08:30），收盘后流程不得默认采「今天」。
    """
    from datetime import timedelta

    d = (as_of or datetime.now()).date()
    start = (d - timedelta(days=20)).isoformat()
    end = d.isoformat()
    try:
        from backend_core.data_collectors.tushare.moneyflow_daily import (
            list_open_trade_dates,
            resolve_tushare_pro,
        )

        pro = resolve_tushare_pro()
        if pro is not None:
            dates = list_open_trade_dates(pro, start_date=start, end_date=end)
            before = [x for x in dates if x < d.isoformat()]
            if before:
                return before[-1]
    except Exception as e:
        logger.warning("两融上一交易日解析失败，改用工作日近似: %s", e)

    cur = d - timedelta(days=1)
    while cur.weekday() >= 5:
        cur -= timedelta(days=1)
    return cur.isoformat()


def exec_tushare_margin_daily(ctx: WorkflowContext) -> NodeResult:
    """两融日明细：Tushare 主源 + AkShare 补洞；默认上一交易日；周一额外补采上周五（深市滞后）。"""
    if not _has_explicit_trade_date(ctx) and cn_session_closed_today():
        return NodeResult.skip("A股休市，跳过两融日明细")
    try:
        from backend_core.data_collectors.tushare.margin import collect_margin_for_date

        # T+1：未在节点/流程参数显式指定时，忽略 ctx 默认「今天」，改采上一交易日
        explicit = _has_explicit_trade_date(ctx)
        if explicit:
            trade_date = _resolve_node_trade_date(ctx) or _prev_cn_trade_date()
        else:
            trade_date = _prev_cn_trade_date()
        result = collect_margin_for_date(trade_date, source="auto")
        payload: Dict[str, Any] = {
            "result": _safe(result),
            "trade_date": trade_date,
            "date_policy": "explicit" if explicit else "prev_trade_day",
        }
        # 周一补采上周五（深/北周五数据常延至周一）；默认日已是周五时不再重复
        if datetime.now().weekday() == 0 and not explicit:
            fri = _prev_friday_date()
            if fri != trade_date:
                retry = collect_margin_for_date(fri, source="auto")
                payload["szse_lag_retry"] = {
                    "trade_date": fri,
                    "result": _safe(retry),
                }
                logger.info(
                    "两融深市滞后补采 szse_lag_retry date=%s upserted=%s",
                    fri,
                    (retry or {}).get("upserted"),
                )
        if isinstance(result, dict) and result.get("success") is False:
            err = result.get("error") or "两融日明细采集失败"
            # 未指定日期且仍空：多为披露未就绪，降级为 skip，避免误报失败
            if not explicit and (
                "empty" in str(err).lower() or str(err).strip() in ("no data", "sparse")
            ):
                skipped = NodeResult.skip(
                    f"两融 {trade_date} 暂无披露（T+1），稍后再采：{err}"
                )
                skipped.data = payload
                return skipped
            failed = NodeResult.fail(err, message="两融日明细日采失败")
            failed.data = payload
            return failed
        return NodeResult.ok("两融日明细日采完成", data=payload)
    except Exception as e:
        logger.exception("两融日明细日采异常")
        return NodeResult.fail(str(e), message="两融日明细日采失败")


def exec_board_fund_flow_daily(ctx: WorkflowContext) -> NodeResult:
    """板块资金流向；可指定交易日补历史。"""
    if not _has_explicit_trade_date(ctx) and cn_session_closed_today():
        return NodeResult.skip("A股休市，跳过板块资金流向历史")
    try:
        from backend_core.data_collectors.akshare.board_fund_flow_daily import (
            collect_board_fund_flow_daily,
        )

        trade_date = _resolve_node_trade_date(ctx)
        result = collect_board_fund_flow_daily(trade_date=trade_date)
        if isinstance(result, dict) and result.get("success") is False:
            return NodeResult.fail(
                result.get("error") or "板块资金流向采集失败",
                message="板块资金流向历史失败",
            )
        return NodeResult.ok(
            "板块资金流向历史完成",
            data={"result": _safe(result), "trade_date": trade_date},
        )
    except Exception as e:
        logger.exception("板块资金流向历史异常")
        return NodeResult.fail(str(e), message="板块资金流向历史失败")


def exec_zt_pool_em_daily(ctx: WorkflowContext) -> NodeResult:
    """东财涨停股池；可指定交易日补历史。失败不阻断后续复盘节点。"""
    if not _has_explicit_trade_date(ctx) and cn_session_closed_today():
        return NodeResult.skip("A股休市，跳过东财涨停股池历史")
    try:
        from backend_core.data_collectors.akshare.zt_pool_em import collect_zt_pool_em

        trade_date = _resolve_node_trade_date(ctx)
        result = collect_zt_pool_em(trade_date=trade_date)
        # 失败仍记 success，便于 on_failure=continue；结果里带 error
        return NodeResult.ok(
            "东财涨停股池历史完成",
            data={"result": _safe(result), "trade_date": trade_date},
        )
    except Exception as e:
        logger.exception("东财涨停股池历史异常")
        return NodeResult.ok(
            f"东财涨停股池历史异常（已跳过）: {e}",
            data={"error": str(e)},
        )


def exec_review_events_external(ctx: WorkflowContext) -> NodeResult:
    """复盘事件日历（解禁/IPO）与外部变量（外汇/可选全球期货）。"""
    if not _has_explicit_trade_date(ctx) and cn_session_closed_today():
        return NodeResult.skip("A股休市，跳过复盘事件日历与外部变量采集")
    try:
        from backend_core.data_collectors.akshare.review_events_external import (
            collect_all_review_events,
        )

        trade_date = _resolve_node_trade_date(ctx)
        include_futures = bool((ctx.params or {}).get("include_futures", False))
        result = collect_all_review_events(
            trade_date=trade_date,
            include_futures=include_futures,
        )
        return NodeResult.ok(
            "复盘事件日历与外部变量采集完成",
            data={"result": _safe(result), "trade_date": trade_date, "include_futures": include_futures},
        )
    except Exception as e:
        logger.exception("复盘事件日历与外部变量采集异常")
        return NodeResult.ok(
            f"复盘事件日历与外部变量采集异常（已跳过）: {e}",
            data={"error": str(e)},
        )


def exec_market_daily_review(ctx: WorkflowContext) -> NodeResult:
    """每日复盘指标落库；可指定交易日补历史。"""
    if not _has_explicit_trade_date(ctx) and cn_session_closed_today():
        return NodeResult.skip("A股休市，跳过每日复盘指标")
    try:
        from backend_core.market_review.compute import collect_and_build_review

        trade_date = _resolve_node_trade_date(ctx)
        result = collect_and_build_review(
            trade_date=trade_date, collect_zt=False, export_md=True
        )
        return NodeResult.ok(
            "每日复盘指标完成",
            data={"result": _safe(result), "trade_date": trade_date},
        )
    except Exception as e:
        logger.exception("每日复盘指标异常")
        return NodeResult.fail(str(e), message="每日复盘指标失败")


def exec_macd_cn(ctx: WorkflowContext) -> NodeResult:
    """A股历史行情采集后的 MACD 日指标独立计算。"""
    if cn_session_closed_today():
        return NodeResult.skip("A股休市，跳过MACD(A股)")
    try:
        from backend_core.data_collectors.indicators.macd_daily import run_macd_cn

        trade_date = _resolve_node_trade_date(ctx)
        result = run_macd_cn(trade_date=trade_date)
        if isinstance(result, dict) and result.get("failed", 0) > 0 and result.get("ok", 0) == 0:
            return NodeResult.fail(
                f"全部失败 failed={result.get('failed')}",
                message="A股MACD日算失败",
            )
        return NodeResult.ok("A股MACD日算完成", data={"result": _safe(result)})
    except Exception as e:
        logger.exception("A股MACD日算异常")
        return NodeResult.fail(str(e), message="A股MACD日算失败")


def exec_macd_hk(ctx: WorkflowContext) -> NodeResult:
    """港股历史行情采集后的 MACD 日指标独立计算。"""
    if hk_session_closed_today():
        return NodeResult.skip("港股休市，跳过MACD(港股)")
    try:
        from backend_core.data_collectors.indicators.macd_daily import run_macd_hk

        trade_date = _resolve_node_trade_date(ctx)
        result = run_macd_hk(trade_date=trade_date)
        if isinstance(result, dict) and result.get("failed", 0) > 0 and result.get("ok", 0) == 0:
            return NodeResult.fail(
                f"全部失败 failed={result.get('failed')}",
                message="港股MACD日算失败",
            )
        return NodeResult.ok("港股MACD日算完成", data={"result": _safe(result)})
    except Exception as e:
        logger.exception("港股MACD日算异常")
        return NodeResult.fail(str(e), message="港股MACD日算失败")


def exec_cn_auction_final(ctx: WorkflowContext) -> NodeResult:
    """A股集合竞价终态（final）全市场采集；同步短线风向标基准。"""
    if not _has_explicit_trade_date(ctx) and cn_session_closed_today():
        return NodeResult.skip("A股休市，跳过集合竞价终态采集")
    db = None
    try:
        from backend_api.database import SessionLocal
        from backend_api.services.auction_service import collect_auction_snapshot

        trade_date = _resolve_node_trade_date(ctx)
        db = SessionLocal()
        result = collect_auction_snapshot(
            db,
            stage="final",
            trade_date=trade_date,
            refresh_benchmark=True,
        )
        if isinstance(result, dict) and result.get("success") is False:
            return NodeResult.fail(
                result.get("message") or "集合竞价采集失败",
                message="A股集合竞价终态采集失败",
            )
        return NodeResult.ok(
            "A股集合竞价终态采集完成",
            data={"result": _safe(result), "trade_date": trade_date},
        )
    except Exception as e:
        logger.exception("A股集合竞价终态采集异常")
        return NodeResult.fail(str(e), message="A股集合竞价终态采集失败")
    finally:
        if db is not None:
            db.close()


def exec_board_observe_candidates_daily(ctx: WorkflowContext) -> NodeResult:
    """行业观察池自动候选日批（不改 trade_observe_flag）。"""
    if not _has_explicit_trade_date(ctx) and cn_session_closed_today():
        return NodeResult.skip("A股休市，跳过观察池候选")
    try:
        from backend_core.board_observe.compute_daily import (
            run_board_observe_candidates_daily,
        )

        trade_date = _resolve_node_trade_date(ctx)
        result = run_board_observe_candidates_daily(trade_date=trade_date)
        if isinstance(result, dict) and result.get("success") is False:
            return NodeResult.fail(
                result.get("error") or "观察池候选失败",
                message="观察池候选失败",
            )
        return NodeResult.ok(
            "观察池候选完成",
            data={"result": _safe(result), "trade_date": trade_date},
        )
    except Exception as e:
        logger.exception("观察池候选异常")
        return NodeResult.fail(str(e), message="观察池候选失败")


def exec_board_gates_daily(ctx: WorkflowContext) -> NodeResult:
    """板块入场闸门日批（v1+v2）：资金特征/板RS/估值/三态落库。"""
    if not _has_explicit_trade_date(ctx) and cn_session_closed_today():
        return NodeResult.skip("A股休市，跳过板块入场闸门")
    try:
        from backend_core.board_gates.compute_daily import run_board_gates_daily

        trade_date = _resolve_node_trade_date(ctx)
        result = run_board_gates_daily(trade_date=trade_date)
        if isinstance(result, dict) and result.get("success") is False:
            return NodeResult.fail(
                result.get("error") or "板块入场闸门失败",
                message="板块入场闸门失败",
            )
        return NodeResult.ok(
            "板块入场闸门完成",
            data={"result": _safe(result), "trade_date": trade_date},
        )
    except Exception as e:
        logger.exception("板块入场闸门异常")
        return NodeResult.fail(str(e), message="板块入场闸门失败")


def _parse_optional_codes(raw: Any) -> Optional[list]:
    if not raw:
        return None
    if isinstance(raw, (list, tuple, set)):
        codes = [str(x).strip() for x in raw if str(x).strip()]
        return codes or None
    text_s = str(raw).replace("，", ",").replace("\r", "\n")
    codes = []
    for line in text_s.split("\n"):
        for part in line.split(","):
            p = part.strip()
            if p:
                codes.append(p)
    return codes or None


def _exec_smc_events_for_markets(
    ctx: WorkflowContext,
    *,
    market_types: list,
    display_name: str,
    period: str = "daily",
) -> NodeResult:
    """SMC 结构事件批算通用执行：支持单日/区间；可一次跑多个 market_type。"""
    from backend_core.data_collectors.workflow.signal_count import classify_signal_payload

    trade_date: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    stock_codes: Optional[list] = None
    force = False
    prd = str(period or "daily").strip().lower() or "daily"

    for src in (ctx.node_params, ctx.params):
        if not src or not isinstance(src, dict):
            continue
        if not trade_date and src.get("trade_date"):
            trade_date = str(src.get("trade_date")).strip()[:10]
        if not start_date and src.get("start_date"):
            start_date = str(src.get("start_date")).strip()[:10]
        if not end_date and src.get("end_date"):
            end_date = str(src.get("end_date")).strip()[:10]
        if stock_codes is None and src.get("stock_codes"):
            stock_codes = _parse_optional_codes(src.get("stock_codes"))
        if str(src.get("force") or "").strip().lower() in ("1", "true", "yes", "y", "on") or src.get("force") is True:
            force = True

    explicit_date = bool(trade_date or start_date or end_date)
    if not explicit_date and not force and cn_session_closed_today():
        return NodeResult.skip(f"A股休市，跳过{display_name}")

    if not explicit_date and not force and not _env_bool("ENABLE_SMC_EVENTS_PRECOMPUTE", True):
        return NodeResult.skip("SMC结构事件预计算已禁用（ENABLE_SMC_EVENTS_PRECOMPUTE=false）")

    try:
        from backend_core.analysis.smc_events.scheduled_precompute import (
            run_smc_events_precompute,
        )

        parts = []
        merged: Dict[str, Any] = {
            "ok": True,
            "market_types": list(market_types),
            "period": prd,
            "screened": 0,
            "hit_count": 0,
            "saved": 0,
            "deleted_stale": 0,
            "results_by_market": {},
        }
        for mkt in market_types:
            result = run_smc_events_precompute(
                trade_date=trade_date,
                start_date=start_date,
                end_date=end_date,
                stock_codes=stock_codes,
                market_type=mkt,
                period=prd,
            )
            parts.append(result)
            merged["results_by_market"][mkt] = result
            if not result.get("ok", True) and result.get("error"):
                merged["ok"] = False
                merged["error"] = result.get("error")
            for k in ("screened", "hit_count", "saved", "deleted_stale"):
                try:
                    merged[k] = int(merged.get(k) or 0) + int(result.get(k) or 0)
                except (TypeError, ValueError):
                    pass
            if result.get("trade_date") and not merged.get("trade_date"):
                merged["trade_date"] = result.get("trade_date")
            if result.get("dates") and not merged.get("dates"):
                merged["dates"] = result.get("dates")

        decision = classify_signal_payload(display_name, merged if len(parts) > 1 else parts[0])
        data = _signal_result_data(merged if len(parts) > 1 else parts[0], decision)
        data["period"] = prd
        if trade_date:
            data["trade_date"] = trade_date
        if start_date:
            data["start_date"] = start_date
        if end_date:
            data["end_date"] = end_date
        if decision["skipped"]:
            return NodeResult.skip(decision["message"], data=data)
        if decision["failed"]:
            return NodeResult.fail(
                decision["error"] or f"{display_name}失败",
                message=decision["message"],
                data=data,
            )
        return NodeResult.ok(decision["message"], data=data)
    except Exception as e:
        logger.exception("%s 异常", display_name)
        return NodeResult.fail(str(e), message=f"{display_name}失败")


def exec_smc_events_cn(ctx: WorkflowContext) -> NodeResult:
    """SMC 结构事件日算(A股个股)。"""
    return _exec_smc_events_for_markets(
        ctx, market_types=["CN"], display_name="SMC结构事件日算(A股)", period="daily"
    )


def exec_smc_events_cn_idx(ctx: WorkflowContext) -> NodeResult:
    """SMC 结构事件日算(A股宽基指数)。"""
    return _exec_smc_events_for_markets(
        ctx, market_types=["CN_IDX"], display_name="SMC结构事件日算(A股指数)", period="daily"
    )


def exec_smc_events_cn_board(ctx: WorkflowContext) -> NodeResult:
    """SMC 结构事件日算(A股行业+概念板块)。"""
    return _exec_smc_events_for_markets(
        ctx,
        market_types=["CN_IND", "CN_CON"],
        display_name="SMC结构事件日算(A股板块)",
        period="daily",
    )


def exec_smc_events_weekly_cn(ctx: WorkflowContext) -> NodeResult:
    """SMC 结构事件周算(A股个股)：仅已收盘周，周五标签落库。"""
    return _exec_smc_events_for_markets(
        ctx,
        market_types=["CN"],
        display_name="SMC结构事件周算(A股)",
        period="weekly",
    )


def exec_smc_events_weekly_cn_idx(ctx: WorkflowContext) -> NodeResult:
    """SMC 结构事件周算(A股宽基指数)。"""
    return _exec_smc_events_for_markets(
        ctx,
        market_types=["CN_IDX"],
        display_name="SMC结构事件周算(A股指数)",
        period="weekly",
    )


def exec_smc_events_weekly_cn_board(ctx: WorkflowContext) -> NodeResult:
    """SMC 结构事件周算(A股行业+概念板块)。"""
    return _exec_smc_events_for_markets(
        ctx,
        market_types=["CN_IND", "CN_CON"],
        display_name="SMC结构事件周算(A股板块)",
        period="weekly",
    )


def exec_smc_events_monthly_cn(ctx: WorkflowContext) -> NodeResult:
    """SMC 结构事件月算(A股个股)：仅已收盘月，月末交易日标签落库。"""
    return _exec_smc_events_for_markets(
        ctx,
        market_types=["CN"],
        display_name="SMC结构事件月算(A股)",
        period="monthly",
    )


def exec_smc_events_monthly_cn_idx(ctx: WorkflowContext) -> NodeResult:
    """SMC 结构事件月算(A股宽基指数)。"""
    return _exec_smc_events_for_markets(
        ctx,
        market_types=["CN_IDX"],
        display_name="SMC结构事件月算(A股指数)",
        period="monthly",
    )


def exec_smc_events_monthly_cn_board(ctx: WorkflowContext) -> NodeResult:
    """SMC 结构事件月算(A股行业+概念板块)。"""
    return _exec_smc_events_for_markets(
        ctx,
        market_types=["CN_IND", "CN_CON"],
        display_name="SMC结构事件月算(A股板块)",
        period="monthly",
    )


def exec_smc_liquidity_pools_cn(ctx: WorkflowContext) -> NodeResult:
    """SMC 扫荡池日快照(A股个股)：Point-in-Time 入库。"""
    from backend_core.data_collectors.workflow.signal_count import classify_signal_payload

    display_name = "SMC扫荡池日快照(A股)"
    trade_date: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    stock_codes: Optional[list] = None
    force = False
    for src in (ctx.node_params, ctx.params):
        if not src or not isinstance(src, dict):
            continue
        if not trade_date and src.get("trade_date"):
            trade_date = str(src.get("trade_date")).strip()[:10]
        if not start_date and src.get("start_date"):
            start_date = str(src.get("start_date")).strip()[:10]
        if not end_date and src.get("end_date"):
            end_date = str(src.get("end_date")).strip()[:10]
        if stock_codes is None and src.get("stock_codes"):
            stock_codes = _parse_optional_codes(src.get("stock_codes"))
        if str(src.get("force") or "").strip().lower() in ("1", "true", "yes", "y", "on") or src.get("force") is True:
            force = True

    explicit_date = bool(trade_date or start_date or end_date)
    if not explicit_date and not force and cn_session_closed_today():
        return NodeResult.skip(f"A股休市，跳过{display_name}")
    if not explicit_date and not force and not _env_bool("ENABLE_SMC_LIQ_POOL_SNAPSHOTS", True):
        return NodeResult.skip("SMC扫荡池快照已禁用（ENABLE_SMC_LIQ_POOL_SNAPSHOTS=false）")

    try:
        from backend_core.analysis.smc_events.scheduled_precompute import (
            run_smc_liquidity_pool_snapshots,
        )

        result = run_smc_liquidity_pool_snapshots(
            trade_date=trade_date,
            start_date=start_date,
            end_date=end_date,
            stock_codes=stock_codes,
            market_type="CN",
            period="daily",
        )
        decision = classify_signal_payload(display_name, result)
        data = _signal_result_data(result, decision)
        if trade_date:
            data["trade_date"] = trade_date
        if start_date:
            data["start_date"] = start_date
        if end_date:
            data["end_date"] = end_date
        if decision["skipped"]:
            return NodeResult.skip(decision["message"], data=data)
        if decision["failed"]:
            return NodeResult.fail(
                decision["error"] or f"{display_name}失败",
                message=decision["message"],
                data=data,
            )
        return NodeResult.ok(decision["message"], data=data)
    except Exception as e:
        logger.exception("%s 异常", display_name)
        return NodeResult.fail(str(e), message=f"{display_name}失败")


def exec_smc_monthly_zone_observe_cn(ctx: WorkflowContext) -> NodeResult:
    """SMC 月线看涨 OB/FVG 观察(A股)：每日收盘后扫描全 A 股接近或进入已收盘月线看涨 OB/FVG 的股票。"""
    display_name = "SMC月线OB/FVG观察(A股)"
    trade_date: Optional[str] = None
    stock_codes: Optional[list] = None
    max_near_pct: float = 15.0
    force = False

    for src in (ctx.node_params, ctx.params):
        if not src or not isinstance(src, dict):
            continue
        if not trade_date and src.get("trade_date"):
            trade_date = str(src.get("trade_date")).strip()[:10]
        if stock_codes is None and src.get("stock_codes"):
            stock_codes = _parse_optional_codes(src.get("stock_codes"))
        if src.get("max_near_pct") is not None:
            try:
                max_near_pct = max(1.0, min(30.0, float(src.get("max_near_pct"))))
            except (TypeError, ValueError):
                pass
        if str(src.get("force") or "").strip().lower() in ("1", "true", "yes", "y", "on") or src.get("force") is True:
            force = True

    explicit_date = bool(trade_date)
    if not explicit_date and not force and cn_session_closed_today():
        return NodeResult.skip(f"A股休市，跳过{display_name}")
    if not explicit_date and not force and not (
        _env_bool("ENABLE_SMC_MONTHLY_OBSERVE", True)
        and _env_bool("ENABLE_SMC_MONTHLY_ZONE_OBSERVE", True)
    ):
        return NodeResult.skip("SMC月线OB/FVG观察已禁用（ENABLE_SMC_MONTHLY_OBSERVE=false）")

    from backend_core.analysis.smc_events.monthly_zone_observer import (
        scan_monthly_bullish_zones,
    )
    from backend_core.database.db import SessionLocal

    db = SessionLocal()
    try:
        result = scan_monthly_bullish_zones(
            db,
            trade_date=trade_date,
            stock_codes=stock_codes,
            max_near_pct=max_near_pct,
            persist=True,
        )
        msg = (
            f"{display_name}完成：{result['trade_date']}（已收盘月 {result['closed_month_end']}），"
            f"共 {result['total_stocks']} 只，命中 {result['hits']} 只"
            f"（已进入 {result['inside']} / 接近 {result['near']} / 共振 {result['resonance']}），"
            f"耗时 {result['elapsed_sec']}s"
        )
        return NodeResult.ok(msg, data=result)
    except Exception as e:
        try:
            db.rollback()
        except Exception:
            pass
        logger.exception("%s 异常", display_name)
        return NodeResult.fail(str(e), message=f"{display_name}失败")
    finally:
        db.close()
