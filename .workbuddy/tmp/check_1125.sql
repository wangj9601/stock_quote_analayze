SELECT date, count(*) FROM historical_quotes WHERE date >= '2026-11-20' GROUP BY date ORDER BY date DESC;
SELECT 'MA' t, date, count(*) FROM ma_indicators WHERE date >= '2026-11-20' GROUP BY date ORDER BY date DESC LIMIT 5;
SELECT 'MAVOL' t, date, count(*) FROM mavol_indicators WHERE date >= '2026-11-20' GROUP BY date ORDER BY date DESC LIMIT 5;
SELECT max(id) FROM push_records;
