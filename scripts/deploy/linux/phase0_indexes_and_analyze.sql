-- =============================================================================
-- Phase 0：在线补齐缺失索引 + 清理冗余索引 + 刷新规划器统计信息
-- 特性：全部使用 CONCURRENTLY（零写锁表，可幂等重复执行）
-- 建议执行窗口：避开 15:00~21:00 收盘采集与晚间补拉窗口
-- 用法：sudo -u postgres psql -d stock_analysis -v ON_ERROR_STOP=1 -f phase0_indexes_and_analyze.sql
-- =============================================================================

\timing on

-- 1. 港股日K按日查询（消除 234 万行全表扫描）
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_historical_quotes_hk_date
    ON historical_quotes_hk (date);

-- 2. 三大技术指标表按市场 + 日期查询（消除 430~650 万行全表扫描）
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_ma_indicators_mkt_date
    ON ma_indicators (market_type, date);

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_mavol_indicators_mkt_date
    ON mavol_indicators (market_type, date);

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_macd_indicators_mkt_date
    ON macd_indicators (market_type, date);

-- 3. 实时行情表按日同步（消除 Seq Scan）
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_stock_realtime_quote_trade_date
    ON stock_realtime_quote (trade_date);

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_stock_realtime_quote_hk_trade_date
    ON stock_realtime_quote_hk (trade_date);

-- 4. 清理已被主键 (code, date) 左前缀完全覆盖的冗余索引，降低日K写入放大
DROP INDEX CONCURRENTLY IF EXISTS idx_historical_quotes_code;

-- 5. 刷新核心大表规划器统计信息
ANALYZE historical_quotes;
ANALYZE historical_quotes_hk;
ANALYZE stock_realtime_quote;
ANALYZE stock_realtime_quote_hk;
ANALYZE mean_frequency_resonance_indicators;
ANALYZE ma_indicators;
ANALYZE mavol_indicators;
ANALYZE macd_indicators;
ANALYZE gms_signal_trace;
ANALYZE urt_signal_trace;
ANALYZE rs_ratings;
ANALYZE stock_adj_factor;
