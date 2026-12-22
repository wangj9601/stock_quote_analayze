# -*- coding: utf-8 -*-
import sys

sys.path.insert(0, "/opt/stock_quote/current")

from sqlalchemy import text
from backend_core.database.db import SessionLocal

CODE = "886111"

db = SessionLocal()
try:
    yearly = db.execute(
        text(
            """
            SELECT EXTRACT(YEAR FROM trade_date)::int AS y, COUNT(*) AS n,
                   MIN(trade_date) AS min_d, MAX(trade_date) AS max_d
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
            SELECT COUNT(*) AS n,
                   MIN(trade_date) AS min_d,
                   MAX(trade_date) AS max_d,
                   COUNT(*) FILTER (WHERE close IS NULL OR high IS NULL OR low IS NULL) AS bad_ohlc
            FROM concept_board_historical_quotes
            WHERE board_code = :code
            """
        ),
        {"code": CODE},
    ).mappings().first()
    print("QUOTES", dict(q) if q else None)

    missing = db.execute(
        text(
            """
            SELECT COUNT(*) AS n
            FROM (
              SELECT DISTINCT CAST(date AS date) AS d
              FROM historical_quotes
              WHERE CAST(date AS date) >= DATE '2026-07-02'
                AND CAST(date AS date) <= DATE '2026-12-22'
            ) t
            LEFT JOIN concept_board_historical_quotes q
              ON q.board_code = :code AND q.trade_date = t.d
            WHERE q.trade_date IS NULL
            """
        ),
        {"code": CODE},
    ).scalar()
    print("MISSING_VS_CN", missing)

    tail = db.execute(
        text(
            """
            SELECT trade_date, open, high, low, close
            FROM concept_board_historical_quotes
            WHERE board_code = :code
            ORDER BY trade_date DESC
            LIMIT 2
            """
        ),
        {"code": CODE},
    ).mappings().all()
    print("QUOTE_TAIL", [dict(r) for r in tail])

    ev = db.execute(
        text(
            """
            SELECT period, COUNT(*) AS n,
                   MIN(trade_date) AS min_d,
                   MAX(trade_date) AS max_d
            FROM smc_structure_events
            WHERE market_type = 'CN_CON' AND code = :code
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
            WHERE market_type = 'CN_CON' AND code = :code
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
            SELECT period, COUNT(*) AS n,
                   MIN(trade_date) AS min_d,
                   MAX(trade_date) AS max_d
            FROM smc_liquidity_sweeps
            WHERE market_type = 'CN_CON' AND code = :code
            GROUP BY period
            ORDER BY period
            """
        ),
        {"code": CODE},
    ).mappings().all()
    print("SWEEPS", [dict(r) for r in sw])
finally:
    db.close()
