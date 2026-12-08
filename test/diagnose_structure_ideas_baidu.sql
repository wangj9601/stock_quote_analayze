-- 百度云 RDP 上排查「结构资金」当日无数据：
--   psql -U postgres -d stock_analysis -f test\diagnose_structure_ideas_baidu.sql
-- 或在 pgAdmin / DBeaver 中整段执行。

SELECT to_regclass('public.stock_structure_idea') AS structure_table;
SELECT version_num FROM alembic_version;

SELECT asof_date::text,
       idea_key,
       idea_name,
       COALESCE(jsonb_array_length(items_json::jsonb), 0) AS item_count,
       updated_at
FROM stock_structure_idea
WHERE asof_date >= CURRENT_DATE - 7
ORDER BY asof_date DESC, idea_key;

SELECT horizon,
       asof_date::text,
       COALESCE(jsonb_array_length(items_json::jsonb), 0) AS item_count,
       updated_at
FROM stock_recommend_brief
WHERE asof_date >= CURRENT_DATE - 7
ORDER BY asof_date DESC, horizon;

SELECT id,
       run_id,
       node_key,
       status,
       left(coalesce(message, ''), 300) AS message,
       left(coalesce(error_message, ''), 300) AS error_message,
       finished_at
FROM collection_workflow_node_runs
WHERE node_key = 'stock_recommend_brief'
ORDER BY id DESC
LIMIT 8;
