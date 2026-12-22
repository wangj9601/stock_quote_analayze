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
            WHERE board_code IN ('886111', 'BK0890')
               OR board_name LIKE '%玻璃基板%'
            ORDER BY board_code_source, board_code
            """
        )
    ).fetchall()
    print("BASIC", [(r[0], r[1], r[2]) for r in rows])

    yearly = db.execute(
        text(
            """
            SELECT EXTRACT(YEAR FROM trade_date)::int AS y, COUNT(*) AS n,
                   MIN(trade_date) AS min_d, MAX(trade_date) AS max_d,
                   COUNT(*) FILTER (WHERE collected_source='tonghuashun') AS ths_n,
                   COUNT(*) FILTER (WHERE collected_source='eastmoney') AS em_n
            FROM concept_board_historical_quotes
            WHERE board_code = '886111'
            GROUP BY 1
            ORDER BY 1
            """
        )
    ).mappings().all()
    print("YEARLY", [dict(r) for r in yearly])

    q = db.execute(
        text(
            """
            SELECT COUNT(*) AS n, MIN(trade_date) AS min_d, MAX(trade_date) AS max_d
            FROM concept_board_historical_quotes
            WHERE board_code = '886111'
            """
        )
    ).mappings().first()
    print("QUOTES", dict(q) if q else None)
finally:
    db.close()
