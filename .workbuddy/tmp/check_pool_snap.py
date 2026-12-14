from backend_core.database.db import SessionLocal
from sqlalchemy import text

db = SessionLocal()
try:
    print("table", db.execute(text("SELECT to_regclass('smc_liquidity_pool_snapshots')")).scalar())
    row = db.execute(
        text(
            """
            SELECT n.node_key, n.display_name
            FROM collection_workflow_nodes n
            JOIN collection_workflows w ON w.id = n.workflow_id
            WHERE w.name = :name AND n.node_key = :nk
            """
        ),
        {"name": "A股收盘后标准流程", "nk": "smc_liquidity_pools_cn"},
    ).fetchone()
    print("node", tuple(row) if row else None)
finally:
    db.close()
