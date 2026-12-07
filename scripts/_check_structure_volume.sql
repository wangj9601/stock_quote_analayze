SELECT idea_key,
       items_json->0->'volume'->>'status' AS volume_status,
       items_json->0->'space'->>'status' AS space_status
FROM stock_structure_idea
WHERE asof_date = DATE '2026-12-04'
ORDER BY idea_key;
