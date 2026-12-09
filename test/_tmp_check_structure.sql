SELECT to_regclass('public.stock_structure_idea') AS table_name;
SELECT version_num FROM alembic_version;

SELECT asof_date::text,
       idea_key,
       idea_name,
       COALESCE(jsonb_array_length(items_json), 0) AS item_count,
       updated_at
FROM stock_structure_idea
WHERE asof_date >= CURRENT_DATE - 7
ORDER BY asof_date DESC, idea_key;

SELECT horizon,
       asof_date::text,
       COALESCE(jsonb_array_length(items_json), 0) AS item_count,
       updated_at
FROM stock_recommend_brief
WHERE asof_date >= CURRENT_DATE - 7
ORDER BY asof_date DESC, horizon;
