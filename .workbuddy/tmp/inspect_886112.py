# -*- coding: utf-8 -*-
import sys

sys.path.insert(0, "/opt/stock_quote/current")

from sqlalchemy import text
from backend_core.database.db import SessionLocal

CODE = "886112"
db = SessionLocal()
try:
    yearly = db.execute(
        text(
            """
            SELECT EXTRACT(YEAR FROM trade_date)::int AS y, COUNT(*) AS n,
                   MIN(trade_date) AS min_d, MAX(trade_date) AS max_d,
                   COUNT(*) FILTER (WHERE collected_source='tonghuashun') AS ths_n,
                   COUNT(*) FILTER (WHERE collected_source='eastmoney') AS em_n
            FROM concept_board_historical_quotes
            WHERE board_code = :code
            GROUP BY 1
            ORDER BY 1
            """
        ),
        {"code": CODE},
    ).mappings().all()
    print("YEARLY", [dict(r) for r in yearly])

    q = db.execute(
        text(
            """
            SELECT COUNT(*) AS n, MIN(trade_date) AS min_d, MAX(trade_date) AS max_d,
                   COUNT(*) FILTER (WHERE close IS NULL OR high IS NULL OR low IS NULL) AS bad_ohlc
            FROM concept_board_historical_quotes
            WHERE board_code = :code
            """
        ),
        {"code": CODE},
    ).mappings().first()
    print("QUOTES", dict(q) if q else None)

    ev = db.execute(
        text(
            """
            SELECT period, COUNT(*) AS n, MIN(trade_date) AS min_d, MAX(trade_date) AS max_d
            FROM smc_structure_events
            WHERE market_type='CN_CON' AND code=:code
            GROUP BY period
            ORDER BY period
            """
        ),
        {"code": CODE},
    ).mappings().all()
    print("EVENTS", [dict(r) for r in ev])

    evk = db.execute(
        text(
            """
            SELECT period, event_key, COUNT(*) AS n
            FROM smc_structure_events
            WHERE market_type='CN_CON' AND code=:code
            GROUP BY period, event_key
            ORDER BY period, event_key
            """
        ),
        {"code": CODE},
    ).mappings().all()
    print("EVENT_KEYS", [dict(r) for r in evk])

    sw = db.execute(
        text(
            """
            SELECT period, COUNT(*) AS n, MIN(trade_date) AS min_d, MAX(trade_date) AS max_d
            FROM smc_liquidity_sweeps
            WHERE market_type='CN_CON' AND code=:code
            GROUP BY period
            ORDER BY period
            """
        ),
        {"code": CODE},
    ).mappings().all()
    print("SWEEPS", [dict(r) for r in sw])
finally:
    db.close()
