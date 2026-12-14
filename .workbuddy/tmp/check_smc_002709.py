# -*- coding: utf-8 -*-
from backend_core.database.db import SessionLocal
from sqlalchemy import text

db = SessionLocal()
try:
    for prd in ("daily", "weekly", "monthly"):
        n = db.execute(
            text("SELECT COUNT(*) FROM smc_structure_events WHERE code=:c AND period=:p"),
            {"c": "002709", "p": prd},
        ).scalar()
        print(prd, n)

    n2 = db.execute(
        text(
            "SELECT COUNT(*) FROM smc_structure_events "
            "WHERE period='monthly' AND trade_date = DATE '2025-09-30'"
        )
    ).scalar()
    print("monthly on 2025-09-30 total:", n2)

    rows = db.execute(
        text(
            "SELECT trade_date::text, COUNT(*) FROM smc_structure_events "
            "WHERE period='monthly' AND trade_date BETWEEN DATE '2025-08-01' AND DATE '2025-11-30' "
            "GROUP BY trade_date ORDER BY trade_date"
        )
    ).fetchall()
    print("2025 Aug-Nov monthly:")
    for r in rows:
        print(tuple(r))

    latest = db.execute(
        text(
            "SELECT MAX(trade_date)::text FROM smc_structure_events "
            "WHERE period='monthly' AND market_type='CN'"
        )
    ).scalar()
    print("latest monthly CN:", latest)
finally:
    db.close()
