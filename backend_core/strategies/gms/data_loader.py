"""
GMS 数据加载器
从 mean_frequency_resonance_indicators 表加载指标，并计算 Δ/d、量比
"""

import logging
import os
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional
from sqlalchemy.orm import Session
from sqlalchemy import bindparam, cast, String, text

logger = logging.getLogger(__name__)

_GMS_BARS_BATCH_SIZE = max(50, int(os.getenv("GMS_BARS_BATCH_SIZE") or "500"))


def _gms_fast_loader_enabled() -> bool:
    raw = (os.getenv("GMS_FAST_LOADER") or "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


class GMSDataLoader:
    """从 mean_frequency_resonance_indicators（或周频表）加载 GMS 所需指标"""

    def __init__(self, db: Session, timeframe: str = "daily"):
        self.db = db
        self.timeframe = (timeframe or "daily").strip().lower()
        if self.timeframe not in ("daily", "weekly"):
            self.timeframe = "daily"

    def _indicator_table_name(self) -> str:
        return (
            "mean_frequency_resonance_indicators_weekly"
            if self.timeframe == "weekly"
            else "mean_frequency_resonance_indicators"
        )

    @staticmethod
    def _row_tuple_to_indicator_dict(r: Any, fallback_date: str, fallback_mt: str, include_extra: bool = True) -> Dict[str, Any]:
        delta = r[3] or 0.0
        ma20_d = r[4] or 0.0
        mavol20_m = r[10] or 0.0
        eff_m20_m = r[11] or 0.0
        ratio_d = r[12]
        current_volume = eff_m20_m + mavol20_m if mavol20_m else 0.0
        volume_ratio = (current_volume / mavol20_m) if (mavol20_m and mavol20_m > 0) else None
        d = {
            "code": r[0],
            "date": str(r[1])[:10] if r[1] else fallback_date,
            "market_type": r[2] or fallback_mt,
            "macro_displacement_delta": delta,
            "ma20_d": ma20_d,
            "ratio_d20": r[5],
            "ratio_d1": r[6],
            "instant_deviation": r[7] or 0.0,
            "rising_days_z": r[8] or 0,
            "falling_days_f": r[9] or 0,
            "mavol20_m": mavol20_m,
            "efficiency_m20_minus_m": eff_m20_m,
            "ratio_d": ratio_d,
            "current_volume": current_volume,
            "volume_ratio": volume_ratio,
        }
        if include_extra:
            d["d1"] = r[13]
            d["d1_date"] = r[14]
            d["d20"] = r[15]
            d["d20_date"] = r[16]
            d["ma60_d"] = r[17]
        return d

    def _query_indicators_window_sql(
        self,
        codes: List[str],
        date_str: str,
        market_type: str,
        *,
        limit_per_code: int,
        min_date: Optional[str],
        exact_date: bool = False,
    ) -> List[Any]:
        if not codes:
            return []
        table = self._indicator_table_name()
        cols = (
            "code, date, market_type, macro_displacement_delta, ma20_d, "
            "ratio_d20, ratio_d1, instant_deviation, rising_days_z, falling_days_f, "
            "mavol20_m, efficiency_m20_minus_m, bias, d1, d1_date, d20, d20_date, ma60_d"
        )
        params: Dict[str, Any] = {"codes": list(codes), "d": date_str, "mt": market_type}
        if exact_date:
            sql = text(
                f"""
                SELECT {cols}
                FROM {table}
                WHERE code IN :codes
                  AND date = :d
                  AND market_type = :mt
                """
            ).bindparams(bindparam("codes", expanding=True))
            return self.db.execute(sql, params).fetchall()

        min_clause = ""
        if min_date:
            min_clause = "AND date >= :min_d"
            params["min_d"] = min_date
        params["lim"] = int(limit_per_code)
        sql = text(
            f"""
            SELECT {cols}
            FROM (
                SELECT {cols},
                       ROW_NUMBER() OVER (PARTITION BY code ORDER BY date DESC) AS rn
                FROM {table}
                WHERE code IN :codes
                  AND date <= :d
                  {min_clause}
                  AND market_type = :mt
            ) t
            WHERE rn <= :lim
            ORDER BY code ASC, date DESC
            """
        ).bindparams(bindparam("codes", expanding=True))
        return self.db.execute(sql, params).fetchall()

    def _load_indicators_fast_sql(
        self,
        codes: List[str],
        date_str: str,
        market_type: str,
        *,
        use_latest_per_stock: bool,
    ) -> List[Dict[str, Any]]:
        if not use_latest_per_stock:
            rows = self._query_indicators_window_sql(
                codes, date_str, market_type, limit_per_code=1, min_date=None, exact_date=True
            )
            return [self._row_tuple_to_indicator_dict(r, date_str, market_type, True) for r in rows]

        lookback = 180 if self.timeframe == "weekly" else 45
        try:
            min_date = (datetime.strptime(date_str, "%Y-%m-%d") - timedelta(days=lookback)).strftime("%Y-%m-%d")
        except ValueError:
            min_date = None
        rows = self._query_indicators_window_sql(
            codes, date_str, market_type, limit_per_code=1, min_date=min_date, exact_date=False
        )
        found_codes = {str(r[0]) for r in rows}
        # 对极少数长期停牌未落在 45 天窗口内的股票，回退无下界补查，保证 0 遗漏
        if min_date is not None:
            missing = [c for c in codes if str(c) not in found_codes]
            if missing:
                rows.extend(
                    self._query_indicators_window_sql(
                        missing, date_str, market_type, limit_per_code=1, min_date=None, exact_date=False
                    )
                )
        return [self._row_tuple_to_indicator_dict(r, date_str, market_type, True) for r in rows]

    def _load_indicators_multi_day_fast_sql(
        self,
        codes: List[str],
        end_dt: str,
        market_type: str,
        *,
        days: int,
    ) -> List[Dict[str, Any]]:
        lookback = max(180 if self.timeframe == "weekly" else 45, int(days) * (14 if self.timeframe == "weekly" else 5))
        try:
            min_date = (datetime.strptime(end_dt, "%Y-%m-%d") - timedelta(days=lookback)).strftime("%Y-%m-%d")
        except ValueError:
            min_date = None
        rows = self._query_indicators_window_sql(
            codes, end_dt, market_type, limit_per_code=days, min_date=min_date, exact_date=False
        )
        count_by_code: Dict[str, int] = {}
        for r in rows:
            c = str(r[0])
            count_by_code[c] = count_by_code.get(c, 0) + 1
        # 仅对窗口内不足 days 行的极少数股票回退补查，保证与全历史查询 100% 等价
        if min_date is not None:
            incomplete = [c for c in codes if count_by_code.get(str(c), 0) < days]
            if incomplete:
                incomplete_set = {str(c) for c in incomplete}
                rows = [r for r in rows if str(r[0]) not in incomplete_set]
                rows.extend(
                    self._query_indicators_window_sql(
                        incomplete, end_dt, market_type, limit_per_code=days, min_date=None, exact_date=False
                    )
                )
        result = [self._row_tuple_to_indicator_dict(r, "", market_type, False) for r in rows]
        result.sort(key=lambda x: (x["code"], x["date"]))
        return result

    def _indicator_model(self):
        if self.timeframe == "weekly":
            from backend_api.models import MeanFrequencyResonanceIndicatorsWeekly

            return MeanFrequencyResonanceIndicatorsWeekly
        from backend_api.models import MeanFrequencyResonanceIndicators

        return MeanFrequencyResonanceIndicators

    def load_indicators(
        self,
        codes: List[str],
        date: str,
        market_type: str = "CN",
        use_latest_per_stock: bool = False,
        scoring_config: Optional[Dict[str, Any]] = None,
        gms_config: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        批量加载指定日期、市场的指标数据。

        Args:
            codes: 股票代码列表
            date: 目标日期 (YYYY-MM-DD)；周线为已收盘周周五标签
            market_type: CN 或 HK
            use_latest_per_stock: 若为 True，当某股票在目标日无数据时，使用该股票
                date <= date 的最近一天的数据（历史行情表中无当天数据时以最近一天为筛选条件）

        Returns:
            每只股票的指标字典列表，包含表字段及衍生的 ratio_d、volume_ratio
        """
        if not codes:
            return []

        try:
            from sqlalchemy import desc

            MeanFrequencyResonanceIndicators = self._indicator_model()

            date_str = str(date).strip()[:10]
            if _gms_fast_loader_enabled():
                result = self._load_indicators_fast_sql(
                    codes,
                    date_str,
                    market_type,
                    use_latest_per_stock=use_latest_per_stock,
                )
            else:
                if use_latest_per_stock:
                    # 每只股票取 date <= date_str 的最近一条记录（无当天数据则用最近可用日）
                    query = (
                        self.db.query(MeanFrequencyResonanceIndicators)
                        .filter(
                            MeanFrequencyResonanceIndicators.code.in_(codes),
                            MeanFrequencyResonanceIndicators.date <= date_str,
                            MeanFrequencyResonanceIndicators.market_type == market_type,
                        )
                        .order_by(
                            MeanFrequencyResonanceIndicators.code,
                            desc(MeanFrequencyResonanceIndicators.date),
                        )
                    )
                    rows = query.all()
                    # 按 code 去重，保留每个 code 的第一条（即最近日期）
                    seen = set()
                    unique_rows = []
                    for item in rows:
                        if item.code not in seen:
                            seen.add(item.code)
                            unique_rows.append(item)
                    rows = unique_rows
                else:
                    query = self.db.query(MeanFrequencyResonanceIndicators).filter(
                        MeanFrequencyResonanceIndicators.code.in_(codes),
                        MeanFrequencyResonanceIndicators.date == date_str,
                        MeanFrequencyResonanceIndicators.market_type == market_type,
                    )
                    rows = query.all()

                result = []
                for item in rows:
                    delta = item.macro_displacement_delta or 0.0
                    ma20_d = item.ma20_d or 0.0
                    mavol20_m = item.mavol20_m or 0.0
                    eff_m20_m = item.efficiency_m20_minus_m or 0.0

                    # Δ/d 从表的 bias 字段取值
                    ratio_d = getattr(item, "bias", None)

                    # 计算 m₂₀ 和量比: m20 = efficiency_m20_minus_m + mavol20_m
                    current_volume = eff_m20_m + mavol20_m if mavol20_m else 0.0
                    volume_ratio = None
                    if mavol20_m and mavol20_m > 0:
                        volume_ratio = current_volume / mavol20_m

                    row_dict = {
                        "code": item.code,
                        "date": str(item.date)[:10] if item.date else str(date)[:10],
                        "market_type": item.market_type or market_type,
                        "macro_displacement_delta": delta,
                        "ma20_d": ma20_d,
                        "ratio_d20": getattr(item, "ratio_d20", None),
                        "ratio_d1": getattr(item, "ratio_d1", None),
                        "instant_deviation": item.instant_deviation or 0.0,
                        "rising_days_z": item.rising_days_z or 0,
                        "falling_days_f": item.falling_days_f or 0,
                        "mavol20_m": mavol20_m,
                        "efficiency_m20_minus_m": eff_m20_m,
                        "ratio_d": ratio_d,
                        "current_volume": current_volume,
                        "volume_ratio": volume_ratio,
                        "d1": getattr(item, "d1", None),
                        "d1_date": getattr(item, "d1_date", None),
                        "d20": getattr(item, "d20", None),
                        "d20_date": getattr(item, "d20_date", None),
                        "ma60_d": getattr(item, "ma60_d", None),
                    }
                    result.append(row_dict)

            if self.timeframe != "weekly":
                self._enrich_ma60_missing(result, market_type)
            self._enrich_ma60_flat(result, scoring_config, gms_config)
            self._enrich_observation_range(result, gms_config)

            logger.info(
                f"GMS 加载 {len(result)} 条指标, date={date}, market={market_type}, tf={self.timeframe}"
                + (", 无当日数据时已用最近可用日" if use_latest_per_stock else "")
            )
            return result

        except Exception as e:
            logger.error(f"GMS 加载指标失败: {e}", exc_info=True)
            try:
                self.db.rollback()
            except Exception:
                pass
            raise

    def load_indicators_multi_day(
        self,
        codes: List[str],
        end_date: str,
        market_type: str = "CN",
        days: int = 3,
    ) -> List[Dict[str, Any]]:
        """
        加载指定日期范围内最近 N 日的指标数据，用于计算「站稳3日」等多日逻辑

        Args:
            codes: 股票代码列表
            end_date: 截止日期 (YYYY-MM-DD)，取 date <= end_date 的最近 days 日
            market_type: CN 或 HK
            days: 需要的天数，默认 3

        Returns:
            List[Dict]，按 code + date 升序，每只股票可含多行
        """
        if not codes:
            return []

        try:
            MeanFrequencyResonanceIndicators = self._indicator_model()

            end_dt = str(end_date).strip()[:10]
            if _gms_fast_loader_enabled():
                result = self._load_indicators_multi_day_fast_sql(
                    codes, end_dt, market_type, days=days
                )
                logger.info(f"GMS 多日加载 {len(result)} 条, end_date={end_dt}, market={market_type}, days={days}")
                return result

            # 直接查 date <= end_date，按 code, date desc，在 Python 中取每只股票前 days 条
            query = (
                self.db.query(MeanFrequencyResonanceIndicators)
                .filter(
                    MeanFrequencyResonanceIndicators.code.in_(codes),
                    MeanFrequencyResonanceIndicators.date <= end_dt,
                    MeanFrequencyResonanceIndicators.market_type == market_type,
                )
                .order_by(
                    MeanFrequencyResonanceIndicators.code,
                    MeanFrequencyResonanceIndicators.date.desc(),
                )
            )
            rows = query.all()

            # 按 code 分组，每只股票取最近 days 日
            by_code: Dict[str, List] = {}
            for item in rows:
                c = item.code
                if c not in by_code:
                    by_code[c] = []
                if len(by_code[c]) < days:
                    by_code[c].append(item)

            result = []
            for code in codes:
                for item in (by_code.get(code) or []):
                    delta = item.macro_displacement_delta or 0.0
                    ma20_d = item.ma20_d or 0.0
                    mavol20_m = item.mavol20_m or 0.0
                    eff_m20_m = item.efficiency_m20_minus_m or 0.0
                    ratio_d = getattr(item, "bias", None)
                    current_volume = eff_m20_m + mavol20_m if mavol20_m else 0.0
                    volume_ratio = current_volume / mavol20_m if mavol20_m and mavol20_m > 0 else None

                    row_dict = {
                        "code": item.code,
                        "date": str(item.date)[:10] if item.date else "",
                        "market_type": item.market_type or market_type,
                        "macro_displacement_delta": delta,
                        "ma20_d": ma20_d,
                        "ratio_d20": getattr(item, "ratio_d20", None),
                        "ratio_d1": getattr(item, "ratio_d1", None),
                        "instant_deviation": item.instant_deviation or 0.0,
                        "rising_days_z": item.rising_days_z or 0,
                        "falling_days_f": item.falling_days_f or 0,
                        "mavol20_m": mavol20_m,
                        "efficiency_m20_minus_m": eff_m20_m,
                        "ratio_d": ratio_d,
                        "current_volume": current_volume,
                        "volume_ratio": volume_ratio,
                    }
                    result.append(row_dict)

            # 按 code, date 升序（日期从小到大，便于算“最近3日”）
            result.sort(key=lambda x: (x["code"], x["date"]))

            logger.info(f"GMS 多日加载 {len(result)} 条, end_date={end_dt}, market={market_type}, days={days}")
            return result

        except Exception as e:
            logger.error(f"GMS 多日加载指标失败: {e}", exc_info=True)
            try:
                self.db.rollback()
            except Exception:
                pass
            raise

    def _enrich_ma60_missing(self, rows: List[Dict[str, Any]], market_type: str) -> None:
        """为缺失 ma60_d 的行从 ma_indicators.ma60 补全（GMS 减分唯一数据源）。"""
        from .ma60_source import enrich_rows_ma60_d

        enrich_rows_ma60_d(self.db, rows)

    def _enrich_ma60_flat(
        self,
        rows: List[Dict[str, Any]],
        scoring_config: Optional[Dict[str, Any]] = None,
        gms_config: Optional[Dict[str, Any]] = None,
    ) -> None:
        """补全 MA60 走平判定字段（ma60_d_lag / ma60_flat）。"""
        from .ma60_source import (
            DEFAULT_MA60_FLAT_TOL,
            enrich_rows_ma60_flat,
            is_ma60_flat,
            resolve_ma60_flat_lookback_days,
        )

        merged_cfg: Dict[str, Any] = dict(gms_config or {})
        if scoring_config:
            merged_cfg.setdefault("scoring", {})
            if isinstance(merged_cfg["scoring"], dict):
                merged_cfg["scoring"] = {**merged_cfg["scoring"], **scoring_config}
            else:
                merged_cfg["scoring"] = dict(scoring_config)
        elif not merged_cfg.get("scoring") and scoring_config is not None:
            merged_cfg["scoring"] = scoring_config

        scoring = merged_cfg.get("scoring") or scoring_config or {}
        lookback = resolve_ma60_flat_lookback_days(merged_cfg if merged_cfg else {"scoring": scoring})
        tol = float(scoring.get("ma60_flat_tol") or DEFAULT_MA60_FLAT_TOL)
        if self.timeframe == "weekly":
            self._enrich_ma60_flat_weekly(rows, lookback_days=lookback, tol=tol)
        else:
            enrich_rows_ma60_flat(self.db, rows, lookback_days=lookback, tol=tol)
        for r in rows:
            r["ma60_flat_lookback_days"] = lookback

    def _enrich_ma60_flat_weekly(
        self,
        rows: List[Dict[str, Any]],
        *,
        lookback_days: int,
        tol: float,
    ) -> None:
        """周线：用周频 MF 表中的 ma60_d 序列做走平判定。"""
        from sqlalchemy import desc

        from .ma60_source import is_ma60_flat

        Model = self._indicator_model()
        lookback = max(1, int(lookback_days))
        for r in rows:
            code = str(r.get("code") or "").strip()
            date = str(r.get("date") or "").strip()[:10]
            mt = str(r.get("market_type") or "CN").strip()
            if not code or not date:
                continue
            hist = (
                self.db.query(Model.date, Model.ma60_d)
                .filter(
                    Model.code == code,
                    Model.market_type == mt,
                    Model.date <= date,
                    Model.ma60_d.isnot(None),
                )
                .order_by(desc(Model.date))
                .limit(lookback + 1)
                .all()
            )
            ma60_now = r.get("ma60_d")
            ma60_lag = None
            if len(hist) > lookback:
                ma60_lag = hist[lookback][1]
            r["ma60_d_lag"] = ma60_lag
            r["ma60_flat"] = is_ma60_flat(ma60_now, ma60_lag, tol)
            if ma60_now is not None and ma60_lag is not None:
                try:
                    lag_f = float(ma60_lag)
                    if lag_f > 0:
                        r["ma60_flat_change_pct"] = abs(float(ma60_now) - lag_f) / lag_f
                except (TypeError, ValueError):
                    pass

    def _enrich_observation_range(
        self,
        rows: List[Dict[str, Any]],
        gms_config: Optional[Dict[str, Any]] = None,
    ) -> None:
        """补全观察周期内最高/最低及区间振幅。"""
        from .observation_range import enrich_rows_observation_range, resolve_observation_period_days

        period = resolve_observation_period_days(gms_config or {})
        enrich_rows_observation_range(
            self.db, rows, period_days=period, timeframe=self.timeframe
        )

    def load_bars(
        self,
        code: str,
        market_type: str = "CN",
        end_date: Optional[str] = None,
        limit: int = 800,
    ) -> List[Dict[str, Any]]:
        """
        加载 K 线（日期 DESC，最新在前），供 KDE 支撑/阻力计算。

        daily: CN → historical_quotes；HK → historical_quotes_hk；ETF → fund_historical_quotes。
        weekly: weekly_quotes（第一期仅 CN）。
        """
        code_n = str(code or "").strip()
        if not code_n:
            return []
        mt = str(market_type or "CN").strip().upper()
        lim = int(limit) if limit and int(limit) > 0 else 800
        end_str = str(end_date).strip()[:10] if end_date else None

        try:
            from sqlalchemy import cast, String
            from backend_api.models import (
                HistoricalQuotes,
                HistoricalQuotesHK,
                FundHistoricalQuotes,
            )

            if self.timeframe == "weekly":
                rows = self.db.execute(
                    text(
                        """
                        SELECT date, open, high, low, close, volume
                        FROM weekly_quotes
                        WHERE code = :code
                          AND (:end_date = '' OR date <= :end_date)
                        ORDER BY date DESC
                        LIMIT :lim
                        """
                    ),
                    {"code": code_n, "end_date": end_str or "", "lim": lim},
                ).fetchall()
                bars: List[Dict[str, Any]] = []
                for r in rows:
                    d = r[0]
                    ds = d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d).strip()[:10]
                    if not ds:
                        continue
                    bars.append(
                        {
                            "date": ds,
                            "open": float(r[1] or 0),
                            "high": float(r[2] or 0),
                            "low": float(r[3] or 0),
                            "close": float(r[4] or 0),
                            "volume": float(r[5] or 0),
                        }
                    )
                return bars

            if mt == "HK":
                q = self.db.query(
                    HistoricalQuotesHK.date,
                    HistoricalQuotesHK.open,
                    HistoricalQuotesHK.high,
                    HistoricalQuotesHK.low,
                    HistoricalQuotesHK.close,
                    HistoricalQuotesHK.volume,
                ).filter(HistoricalQuotesHK.code == code_n)
                if end_str:
                    q = q.filter(HistoricalQuotesHK.date <= end_str)
                rows = q.order_by(HistoricalQuotesHK.date.desc()).limit(lim).all()
            elif mt == "ETF":
                q = self.db.query(
                    FundHistoricalQuotes.date,
                    FundHistoricalQuotes.open,
                    FundHistoricalQuotes.high,
                    FundHistoricalQuotes.low,
                    FundHistoricalQuotes.close,
                    FundHistoricalQuotes.volume,
                ).filter(FundHistoricalQuotes.code == code_n)
                if end_str:
                    q = q.filter(FundHistoricalQuotes.date <= end_str)
                rows = q.order_by(FundHistoricalQuotes.date.desc()).limit(lim).all()
            else:
                q = self.db.query(
                    HistoricalQuotes.date,
                    HistoricalQuotes.open,
                    HistoricalQuotes.high,
                    HistoricalQuotes.low,
                    HistoricalQuotes.close,
                    HistoricalQuotes.volume,
                ).filter(HistoricalQuotes.code == code_n)
                if end_str:
                    q = q.filter(cast(HistoricalQuotes.date, String) <= end_str)
                rows = q.order_by(HistoricalQuotes.date.desc()).limit(lim).all()

            bars = []
            for r in rows:
                d = r[0]
                ds = d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d).strip()[:10]
                if not ds:
                    continue
                bars.append(
                    {
                        "date": ds,
                        "open": float(r[1] or 0),
                        "high": float(r[2] or 0),
                        "low": float(r[3] or 0),
                        "close": float(r[4] or 0),
                        "volume": float(r[5] or 0),
                    }
                )
            return bars
        except Exception as e:
            logger.warning("GMS load_bars %s (%s) failed: %s", code_n, mt, e)
            try:
                self.db.rollback()
            except Exception:
                pass
            return []

    def load_bars_batch(
        self,
        codes: List[str],
        market_type: str = "CN",
        end_date: Optional[str] = None,
        limit: int = 800,
        batch_size: int = _GMS_BARS_BATCH_SIZE,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """
        批量加载 K 线（每 code 最多 limit 根，日期 DESC），供 KDE 结构位预加载。
        """
        code_list = [str(c).strip() for c in codes if str(c).strip()]
        if not code_list:
            return {}
        mt = str(market_type or "CN").strip().upper()
        lim = int(limit) if limit and int(limit) > 0 else 800
        end_str = str(end_date).strip()[:10] if end_date else None
        out: Dict[str, List[Dict[str, Any]]] = {}

        try:
            if self.timeframe == "weekly":
                table = "weekly_quotes"
                date_filter = "AND date <= :end_date" if end_str else ""
            elif mt == "HK":
                table = "historical_quotes_hk"
                date_filter = "AND date <= :end_date" if end_str else ""
            elif mt == "ETF":
                table = "fund_historical_quotes"
                date_filter = "AND date <= :end_date" if end_str else ""
            else:
                table = "historical_quotes"
                date_filter = "AND CAST(date AS TEXT) <= :end_date" if end_str else ""

            stmt = text(
                f"""
                SELECT code, date, open, high, low, close, volume
                FROM {table}
                WHERE code IN :codes
                {date_filter}
                ORDER BY code ASC, date DESC
                """
            ).bindparams(bindparam("codes", expanding=True))

            params_base: Dict[str, Any] = {}
            if end_str:
                params_base["end_date"] = end_str

            for i in range(0, len(code_list), batch_size):
                batch = code_list[i : i + batch_size]
                params = {**params_base, "codes": batch}
                rows = self.db.execute(stmt, params).fetchall()
                for code, dt, opn, high, low, close, volume in rows:
                    key = str(code)
                    bucket = out.setdefault(key, [])
                    if len(bucket) >= lim:
                        continue
                    d = dt.strftime("%Y-%m-%d") if hasattr(dt, "strftime") else str(dt).strip()[:10]
                    if not d:
                        continue
                    bucket.append(
                        {
                            "date": d,
                            "open": float(opn or 0),
                            "high": float(high or 0),
                            "low": float(low or 0),
                            "close": float(close or 0),
                            "volume": float(volume or 0),
                        }
                    )

            logger.info(
                "GMS 批量 load_bars market=%s tf=%s codes=%s hit=%s limit=%s",
                mt,
                self.timeframe,
                len(code_list),
                len(out),
                lim,
            )
            return out
        except Exception as e:
            logger.warning("GMS load_bars_batch failed market=%s: %s", mt, e)
            try:
                self.db.rollback()
            except Exception:
                pass
            return {}
