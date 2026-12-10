# -*- coding: utf-8 -*-
import psycopg2
from pathlib import Path
root = Path(r"E:/wangxw/股票分析软件/编码/stock_quote_analayze")
env = {}
for line in (root / ".env").read_text(encoding="utf-8", errors="ignore").splitlines():
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
conn = psycopg2.connect(host=env.get("DB_HOST", "localhost"), port=env.get("DB_PORT", "5446"),
                        user=env.get("DB_USER", "postgres"), password=env.get("DB_PASSWORD", ""),
                        dbname=env.get("DB_NAME", "stock_analysis"))
cur = conn.cursor()
print("=== 最近 12 个交易日行情覆盖")
cur.execute("""SELECT date, count(*) FROM historical_quotes GROUP BY date ORDER BY date DESC LIMIT 12""")
for r in cur.fetchall():
    print("  ", r)
print("=== MA/MAVOL 最近覆盖")
for tbl in ("ma_indicators", "mavol_indicators"):
    try:
        cur.execute(f"SELECT date, count(*) FROM {tbl} GROUP BY date ORDER BY date DESC LIMIT 5")
        print("  ", tbl, cur.fetchall())
    except Exception as e:
        print("  ", tbl, "ERR", e)
print("=== enabled urt_daily 配置")
cur.execute("""SELECT id, user_id, enabled, channels FROM user_push_configs WHERE report_type='urt_daily' ORDER BY id""")
for r in cur.fetchall():
    print("  ", r)
print("=== push_records 总数/最大id")
cur.execute("SELECT count(*), max(id) FROM push_records")
print("  ", cur.fetchone())
conn.close()
