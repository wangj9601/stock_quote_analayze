SELECT market_type, COUNT(*) AS n, MIN(trade_date)::text, MAX(trade_date)::text
FROM smc_structure_events
WHERE period = 'monthly'
  AND trade_date >= DATE '2025-12-08'
GROUP BY market_type
ORDER BY market_type;
