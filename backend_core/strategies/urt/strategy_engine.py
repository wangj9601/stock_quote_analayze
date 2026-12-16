# -*- coding: utf-8 -*-
"""URT 选股引擎。"""

from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend_core.strategies.precompute_progress import maybe_log_precompute_progress

from .data_loader import URTDataLoader
from .signal_detector import evaluate_buy_signal, history_calendar_days_for_fetch

logger = logging.getLogger(__name__)

ProgressCb = Callable[[int, int, str], None]
CancelCheck = Callable[[], bool]


def _screen_workers() -> int:
    raw = (os.getenv("URT_SCREEN_WORKERS") or "").strip()
    if raw.isdigit():
        return max(1, min(16, int(raw)))
    n = os.cpu_count() or 4
    return max(1, min(4, n))


def _hits_for_stock_dates(
    code: str,
    name: str,
    hist: List[Dict[str, Any]],
    dates: List[str],
    cfg: Dict[str, Any],
    require_pass: bool,
    regime_map: Optional[Dict[str, bool]] = None,
) -> List[Dict[str, Any]]:
    """对同一只股票的已拉行情，按多个交易日切片评买点（hist 为日期 DESC）。"""
    if not hist or not dates:
        return []
    wanted = {str(d)[:10] for d in dates}
    date_to_i: Dict[str, int] = {}
    for i, b in enumerate(hist):
        ds = str(b.get("date") or "")[:10]
        if ds in wanted and ds not in date_to_i:
            date_to_i[ds] = i
    out: List[Dict[str, Any]] = []
    for d in dates:
        i = date_to_i.get(d)
        if i is None:
            continue
        mr_ok = regime_map.get(d) if isinstance(regime_map, dict) else None
        if require_pass and mr_ok is False and bool(cfg.get("market_regime_filter_enabled")):
            continue
        try:
            detail = evaluate_buy_signal(
                hist[i:], cfg, require_pass=require_pass, market_regime_ok=mr_ok
            )
        except Exception as e:
            logger.debug("URT range-screen skip %s %s: %s", code, d, e)
            continue
        if not detail:
            continue
        if str(detail.get("signal_date") or "")[:10] != d:
            continue
        out.append({"code": code, "name": name, **detail})
    return out


class URTStrategyEngine:
    def __init__(self, loader: URTDataLoader, config: Dict[str, Any]):
        self.loader = loader
        self.config = config

    def _load_hist_map(
        self,
        stock_rows: List[Tuple[str, str]],
        start_s: str,
        end_s: str,
        *,
        chunk_size: Optional[int] = None,
    ) -> Optional[Dict[str, List[Dict[str, Any]]]]:
        codes = [str(c) for c, _n in stock_rows]
        try:
            return self.loader.fetch_historical_desc_batch(
                codes,
                start_date=start_s,
                end_date=end_s,
                chunk_size=chunk_size,
            )
        except Exception as e:
            # 批量失败（含 PG OOM）后会话常处于 aborted，必须 rollback 才能逐股回退
            try:
                self.loader.db.rollback()
            except Exception:
                pass
            logger.warning("URT 批量拉行情失败，回退逐股: %s", e)
            return None

    def screen_universe(
        self,
        stock_rows: List[Tuple[str, str]],
        *,
        as_of_end_date: Optional[str] = None,
        require_pass: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        require_pass=True：仅返回硬筛+得分通过的买点（全部A股/港股全量选股）。
        require_pass=False：始终返回可计算的信号明细（自选/板块/单股，对齐 GMS 列表不过滤）。

        外部分块拉行情→评点→丢弃 hist，避免日终全市场 K 线同时驻留导致 PG/客户端 OOM。
        （与 screen_universe_for_dates 同策略；内部 OOM 缩分块仅作兜底。）
        """
        cal_days = history_calendar_days_for_fetch(self.config)
        start_s, end_s = URTDataLoader.default_date_window(cal_days, as_of_end_date)
        results: List[Dict[str, Any]] = []
        if not stock_rows:
            return results

        n_chunk = URTDataLoader.resolve_hist_batch_chunk_size(
            start_date=start_s, end_date=end_s
        )
        regime_map: Optional[Dict[str, bool]] = None
        if bool(self.config.get("market_regime_filter_enabled")) and hasattr(self.loader, "fetch_market_regime_map"):
            regime_map = self.loader.fetch_market_regime_map(
                index_code=str(self.config.get("market_regime_index_code") or "000300"),
                ma_period=int(self.config.get("market_regime_ma_period") or 20),
                end_date=end_s,
            )
            anchor_d = str(as_of_end_date)[:10] if as_of_end_date else end_s
            if require_pass and regime_map and regime_map.get(anchor_d) is False:
                logger.info("URT 全市场扫描跳过：大盘趋势滤网(%s)在 %s 处于弱势", self.config.get("market_regime_index_code") or "000300", anchor_d)
                return results
        total = len(stock_rows)
        logger.info(
            "URT 全市场扫描 stocks=%s window=%s~%s outer_batch_codes=%s",
            total,
            start_s,
            end_s,
            n_chunk,
        )
        progress_state: Dict[str, Any] = {"last": 0}

        for i in range(0, total, n_chunk):
            chunk = stock_rows[i : i + n_chunk]
            # 每批独立拉取；评完即离开作用域，不把整池 hist 叠在一起
            hist_map = self._load_hist_map(chunk, start_s, end_s, chunk_size=n_chunk)
            for code, name in chunk:
                try:
                    if hist_map is not None:
                        hist = list(hist_map.get(code) or [])
                    else:
                        hist = self.loader.fetch_historical_desc(
                            code, start_date=start_s, end_date=end_s
                        )
                    if not hist:
                        continue
                    if as_of_end_date:
                        anchor = str(as_of_end_date)[:10]
                        hist = [
                            b for b in hist if str(b.get("date") or "")[:10] <= anchor
                        ]
                    sig_d = str(hist[0].get("date") or "")[:10] if hist else ""
                    mr_ok = regime_map.get(sig_d) if isinstance(regime_map, dict) and sig_d else None
                    detail = evaluate_buy_signal(
                        hist, self.config, require_pass=require_pass, market_regime_ok=mr_ok
                    )
                    if not detail:
                        continue
                    results.append({"code": code, "name": name, **detail})
                except Exception as e:
                    logger.debug("URT screen skip %s: %s", code, e)
                    continue
            # 显式释放本批引用，便于长跑预计算及时回收
            hist_map = None
            done = min(total, i + len(chunk))
            maybe_log_precompute_progress(
                logger, "URT", done, total, state=progress_state
            )

        results.sort(key=lambda x: float(x.get("score") or 0), reverse=True)
        return results

    def screen_universe_for_dates(
        self,
        stock_rows: List[Tuple[str, str]],
        dates: List[str],
        *,
        require_pass: bool = True,
        progress_cb: Optional[ProgressCb] = None,
        cancel_check: Optional[CancelCheck] = None,
        chunk_size: Optional[int] = None,
    ) -> Tuple[Dict[str, List[Dict[str, Any]]], bool]:
        """
        一次拉齐 [最早日-回看, 最晚日] 行情，在内存中对多个交易日评买点。

        避免回测/补预计算按日重复拉取约 1200 个自然日的全市场 K 线。
        返回 (按日命中, 是否完整跑完)。取消或中断时不要把未完成日标成已扫描。
        """
        date_list = [str(d)[:10] for d in dates if str(d).strip()]
        date_list = list(dict.fromkeys(date_list))
        hits_by_date: Dict[str, List[Dict[str, Any]]] = {d: [] for d in date_list}
        if not stock_rows or not date_list:
            return hits_by_date, True

        cal_days = history_calendar_days_for_fetch(self.config)
        # 回看相对最早扫描日，结束日取区间最晚，整段只拉一次行情
        start_s, _ = URTDataLoader.default_date_window(cal_days, min(date_list))
        end_s = max(date_list)
        n_chunk = URTDataLoader.resolve_hist_batch_chunk_size(
            start_date=start_s, end_date=end_s, chunk_size=chunk_size
        )
        workers = _screen_workers()
        total = len(stock_rows)
        done_stocks = 0
        cfg = self.config
        regime_map: Optional[Dict[str, bool]] = None
        if bool(cfg.get("market_regime_filter_enabled")) and hasattr(self.loader, "fetch_market_regime_map"):
            regime_map = self.loader.fetch_market_regime_map(
                index_code=str(cfg.get("market_regime_index_code") or "000300"),
                ma_period=int(cfg.get("market_regime_ma_period") or 20),
                end_date=end_s,
            )

        logger.info(
            "URT 区间扫描 stocks=%s days=%s window=%s~%s batch_codes=%s workers=%s",
            total,
            len(date_list),
            start_s,
            end_s,
            n_chunk,
            workers,
        )
        if progress_cb:
            progress_cb(0, total, f"区间一次扫描 0/{total} 只（{len(date_list)} 个交易日）")
        progress_state: Dict[str, Any] = {"last": 0}

        for i in range(0, total, n_chunk):
            if cancel_check and cancel_check():
                logger.info("URT 区间扫描已取消 stocks_done=%s/%s", done_stocks, total)
                return hits_by_date, False
            chunk = stock_rows[i : i + n_chunk]
            hist_map = self._load_hist_map(chunk, start_s, end_s, chunk_size=n_chunk)
            jobs: List[Tuple[str, str, List[Dict[str, Any]]]] = []
            for code, name in chunk:
                if hist_map is not None:
                    hist = list(hist_map.get(code) or [])
                else:
                    try:
                        hist = self.loader.fetch_historical_desc(
                            code, start_date=start_s, end_date=end_s
                        )
                    except Exception as e:
                        logger.debug("URT range fetch skip %s: %s", code, e)
                        hist = []
                jobs.append((str(code), str(name), hist))

            def _run_job(item: Tuple[str, str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
                code, name, hist = item
                return _hits_for_stock_dates(code, name, hist, date_list, cfg, require_pass, regime_map=regime_map)

            if workers <= 1 or len(jobs) <= 1:
                chunk_hits = [_run_job(j) for j in jobs]
            else:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    chunk_hits = list(pool.map(_run_job, jobs))
            for hits in chunk_hits:
                for h in hits:
                    d = str(h.get("signal_date") or "")[:10]
                    if d in hits_by_date:
                        hits_by_date[d].append(h)
            done_stocks += len(chunk)
            maybe_log_precompute_progress(
                logger,
                "URT",
                done_stocks,
                total,
                state=progress_state,
                extra=f"（区间 {len(date_list)} 日）",
            )
            if progress_cb:
                progress_cb(
                    done_stocks,
                    total,
                    f"区间一次扫描 {done_stocks}/{total} 只（{len(date_list)} 个交易日）",
                )

        for d in date_list:
            hits_by_date[d].sort(key=lambda x: float(x.get("score") or 0), reverse=True)
        return hits_by_date, True