# -*- coding: utf-8 -*-
import sys

sys.path.insert(0, "/opt/stock_quote/current")

from sqlalchemy import text
from backend_core.database.db import SessionLocal

db = SessionLocal()
try:
    rows = db.execute(
        text(
            """
            SELECT board_code, board_name, board_code_source
            FROM concept_board_basic_info
            WHERE board_code = '886048'
               OR board_name LIKE '%英伟达%'
            """
        )
    ).fetchall()
    print("BASIC", [(r[0], r[1], r[2]) for r in rows])

    q = db.execute(
        text(
            """
            SELECT COUNT(*) AS n,
                   MIN(trade_date) AS min_d,
                   MAX(trade_date) AS max_d,
                   COUNT(*) FILTER (WHERE close IS NULL OR high IS NULL OR low IS NULL) AS bad_ohlc
            FROM concept_board_historical_quotes
            WHERE board_code = '886048'
            """
        )
    ).mappings().first()
    print("QUOTES", dict(q) if q else None)

    sample = db.execute(
        text(
            """
            SELECT trade_date, open, high, low, close, volume, amount, collected_source
            FROM concept_board_historical_quotes
            WHERE board_code = '886048'
            ORDER BY trade_date DESC
            LIMIT 3
            """
        )
    ).mappings().all()
    print("QUOTE_TAIL", [dict(r) for r in sample])

    ev = db.execute(
        text(
            """
            SELECT period, COUNT(*) AS n,
                   MIN(trade_date) AS min_d,
                   MAX(trade_date) AS max_d
            FROM smc_structure_events
            WHERE market_type = 'CN_CON' AND code = '886048'
            GROUP BY period
            ORDER BY period
            """
        )
    ).mappings().all()
    print("EVENTS", [dict(r) for r in ev])

    evk = db.execute(
        text(
            """
            SELECT period, event_key, COUNT(*) AS n
            FROM smc_structure_events
            WHERE market_type = 'CN_CON' AND code = '886048'
            GROUP BY period, event_key
            ORDER BY period, event_key
            """
        )
    ).mappings().all()
    print("EVENT_KEYS", [dict(r) for r in evk])

    sw = db.execute(
        text(
            """
            SELECT period, COUNT(*) AS n,
                   MIN(trade_date) AS min_d,
                   MAX(trade_date) AS max_d
            FROM smc_liquidity_sweeps
            WHERE market_type = 'CN_CON' AND code = '886048'
            GROUP BY period
            ORDER BY period
            """
        )
    ).mappings().all()
    print("SWEEPS", [dict(r) for r in sw])
finally:
    db.close()
