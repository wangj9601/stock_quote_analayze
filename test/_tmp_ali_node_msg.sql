SELECT id, run_id, node_key, status, left(coalesce(message,''), 400) AS message, started_at, finished_at
FROM collection_workflow_node_run
WHERE node_key = 'stock_recommend_brief'
ORDER BY id DESC
LIMIT 8;
