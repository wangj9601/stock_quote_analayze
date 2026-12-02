# -*- coding: utf-8 -*-
"""同花顺板块每日历史归档：THS 指数 API 优先，行业实时快照兜底。"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Set

from sqlalchemy import text

from backend_api.utils.board_code_source import DEFAULT_BOARD_CODE_SOURCE
from backend_core.data_collectors.akshare.board_historical_ths import (
    BoardHistoricalThsCollector,
)
from backend_core.database.db import SessionLocal

logger = logging.getLogger(__name__)


class BoardDailyArchiveCollector:
    """收盘后将同花顺板块行情写入历史 OHLC 表。"""

    def __init__(self) -> None:
        self.ths_collector = BoardHistoricalThsCollector()
        self.logger = logger

    def _existing_boards_for_date(self, trade_date: str) -> Set[str]:
        """已写入「完整 OHLC」的 board_code（行业+概念）。

        仅有 close、缺 open/high/low 的 realtime 兜底行不算齐全，
        否则会挡住后续 THS 重拉判断，导致 SMC 等依赖高低价的链路 screened=0。
        """
        session = SessionLocal()
        codes: Set[str] = set()
        try:
            for table in (
                "industry_board_historical_quotes",
                "concept_board_historical_quotes",
            ):
                rows = session.execute(
                    text(
                        f"""
                        SELECT board_code FROM {table}
                        WHERE trade_date = CAST(:d AS DATE)
                          AND high IS NOT NULL
                          AND low IS NOT NULL
                          AND close IS NOT NULL
                        """
                    ),
                    {"d": trade_date},
                ).fetchall()
                codes.update(r.board_code for r in rows)
        finally:
            session.close()
        return codes

    def _archive_industry_from_realtime(self, trade_date: str) -> Dict[str, Any]:
        """行业板：从 realtime 表取当日最后快照作为 close 兜底。"""
        session = SessionLocal()
        success = 0
        failed = 0
        try:
            rows = session.execute(
                text(
                    """
                    SELECT DISTINCT ON (q.board_code)
                        q.board_code,
                        q.board_name,
                        q.latest_price,
                        q.change_amount,
                        q.change_percent,
                        q.volume,
                        q.amount
                    FROM industry_board_realtime_quotes q
                    INNER JOIN industry_board_basic_info b
                        ON b.board_code = q.board_code
                    WHERE b.board_code_source = :src
                      AND LEFT(CAST(q.update_time AS TEXT), 10) = :trade_date
                    ORDER BY q.board_code, q.update_time DESC
                    """
                ),
                {"src": DEFAULT_BOARD_CODE_SOURCE, "trade_date": trade_date},
            ).fetchall()

            insert_sql = text(
                """
                INSERT INTO industry_board_historical_quotes (
                    board_code, trade_date, board_name,
                    open, high, low, close, volume, amount,
                    collected_source, update_time
                ) VALUES (
                    :board_code, CAST(:trade_date AS DATE), :board_name,
                    NULL, NULL, NULL, :close, :volume, :amount,
                    'realtime_archive', CURRENT_TIMESTAMP
                )
                ON CONFLICT (board_code, trade_date) DO NOTHING
                """
            )

            for row in rows:
                try:
                    close_v = row.latest_price
                    # 仅指数点位可写入历史 close；同花顺均价/空值跳过
                    if close_v is None:
                        failed += 1
                        continue
                    try:
                        close_f = float(close_v)
                    except (TypeError, ValueError):
                        failed += 1
                        continue
                    chg = row.change_amount
                    index_like = close_f >= 100 or (
                        chg is not None and str(chg).strip() not in ("", "None")
                    )
                    if not index_like:
                        failed += 1
                        continue
                    session.execute(
                        insert_sql,
                        {
                            "board_code": row.board_code,
                            "trade_date": trade_date,
                            "board_name": row.board_name,
                            "close": close_f,
                            "volume": row.volume,
                            "amount": row.amount,
                        },
                    )
                    success += 1
                except Exception as exc:
                    self.logger.warning(
                        "行业板实时兜底失败 code=%s: %s", row.board_code, exc
                    )
                    failed += 1
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

        return {"success": success, "failed": failed}

    def run(self, trade_date: Optional[str] = None) -> Dict[str, Any]:
        if trade_date is None:
            trade_date = datetime.now().strftime("%Y-%m-%d")

        self.logger.info("开始同花顺板块日归档 trade_date=%s", trade_date)

        ths_result = self.ths_collector.collect(
            mode="daily",
            trade_date=trade_date,
            board_kinds=("industry", "concept"),
        )

        existing = self._existing_boards_for_date(trade_date)
        # 注意：THS daily 窗口可能只返回到 T-1，boards_ok 不代表「当日」已入库。
        # 兜底只看当日历史表是否已有该 board_code，与窗口内其它日是否成功无关。
        industry_boards = self.ths_collector.load_boards("industry")
        missing_industry = [
            code for code, _ in industry_boards if code not in existing
        ]
        if missing_industry:
            fallback_result = self._archive_industry_from_realtime(trade_date)
            fallback_result["skipped"] = False
            fallback_result["missing_count"] = len(missing_industry)
        else:
            fallback_result = {"success": 0, "failed": 0, "skipped": True, "missing_count": 0}

        sync_result: Dict[str, Any] = {}
        try:
            from backend_core.data_collectors.akshare.industry_board_quote_sync import (
                supplement_industry_board_quotes,
            )

            sync_result = supplement_industry_board_quotes(trade_date=trade_date)
            self.logger.info(
                "行业板实时<->历史互补 rt+=%s hist+=%s",
                sync_result.get("realtime_from_hist", {}).get("updated"),
                sync_result.get("hist_from_realtime", {}).get("upserted"),
            )
        except Exception as sync_err:
            self.logger.warning("行业板实时<->历史互补跳过: %s", sync_err)
            sync_result = {"error": str(sync_err)}

        return {
            "success": ths_result.get("success") or fallback_result.get("success", 0) > 0,
            "trade_date": trade_date,
            "ths": ths_result,
            "realtime_fallback": fallback_result,
            "quote_sync": sync_result,
        }


def run_board_daily_archive(trade_date: Optional[str] = None) -> Dict[str, Any]:
    return BoardDailyArchiveCollector().run(trade_date=trade_date)
