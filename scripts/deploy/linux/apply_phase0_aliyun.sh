#!/usr/bin/env bash
# =============================================================================
# Phase 0 阿里云生产环境安全执行脚本（PostgreSQL 18.7 S 档 + 在线索引）
# 用法：
#   sudo bash apply_phase0_aliyun.sh --indexes-only   # 仅建索引 + ANALYZE（零重启）
#   sudo bash apply_phase0_aliyun.sh --apply-pg-conf  # 部署 S 档配置并重启 PG（避开收盘窗口）
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PG_CONF_SRC="${SCRIPT_DIR}/pg18_s_tier.conf"
PG_CONF_DST="/etc/postgresql/18/main/conf.d/99-stockquote-s-tier.conf"
SQL_FILE="${SCRIPT_DIR}/phase0_indexes_and_analyze.sql"

MODE="${1:---indexes-only}"

echo "=== [Phase 0] 前置资源检查 ==="
free -h
df -h /var/lib/postgresql/18/main
sudo -u postgres psql -d stock_analysis -c "SELECT count(*) AS active_conns FROM pg_stat_activity WHERE datname='stock_analysis';"

if [[ "${MODE}" == "--indexes-only" || "${MODE}" == "--all" ]]; then
  echo "=== [Phase 0] 执行前 EXPLAIN 基线 ==="
  sudo -u postgres psql -d stock_analysis -c "
    EXPLAIN (ANALYZE, BUFFERS)
    SELECT DISTINCT code FROM historical_quotes_hk
    WHERE date = (SELECT MAX(date) FROM historical_quotes_hk);
  "
  echo "=== [Phase 0] 在线建索引与 ANALYZE（零锁表） ==="
  sudo -u postgres psql -d stock_analysis -v ON_ERROR_STOP=1 -f "${SQL_FILE}"

  echo "=== [Phase 0] 执行后 EXPLAIN 对比 ==="
  sudo -u postgres psql -d stock_analysis -c "
    EXPLAIN (ANALYZE, BUFFERS)
    SELECT DISTINCT code FROM historical_quotes_hk
    WHERE date = (SELECT MAX(date) FROM historical_quotes_hk);
  "
fi

if [[ "${MODE}" == "--apply-pg-conf" || "${MODE}" == "--all" ]]; then
  echo "=== [Phase 0] 部署 PostgreSQL 18.7 S 档配置 ==="
  mkdir -p /etc/postgresql/18/main/conf.d
  cp "${PG_CONF_SRC}" "${PG_CONF_DST}"
  chown postgres:postgres "${PG_CONF_DST}"
  chmod 644 "${PG_CONF_DST}"
  echo "正在重启 postgresql 服务..."
  systemctl restart postgresql
  sudo -u postgres psql -d stock_analysis -c "
    SELECT name, setting, unit FROM pg_settings
    WHERE name IN (
      'shared_buffers','effective_cache_size','work_mem','maintenance_work_mem',
      'max_connections','max_parallel_workers','max_parallel_workers_per_gather',
      'random_page_cost','wal_buffers'
    ) ORDER BY name;
  "
fi

echo "=== [Phase 0] 完成！请在 /opt/stock_quote/shared/.env 确认并发锁死参数 ==="
echo "  CSB_SCREEN_WORKERS=1"
echo "  URT_SCREEN_WORKERS=1"
echo "  MA_MAVOL_COMPUTE_WORKERS=1"
echo "  DB_POOL_SIZE=6"
echo "  DB_MAX_OVERFLOW=6"
