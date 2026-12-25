-- =============================================================================
-- Phase 1：修正「A股收盘后标准流程」(workflow_id=1) 节点顺序
-- 目标：确保 cn_historical -> cn_board_historical -> cn_industry_board -> GMS / ... -> RPE
-- 作用：1) 消除 GMS / RPE 读到上一交易日过期斜率的问题
--       2) 消除 RPE 与 cn_industry_board 重复计算行业/概念板块斜率
-- 用法：sudo -u postgres psql -d stock_analysis -v ON_ERROR_STOP=1 -f phase1_reorder_wf1.sql
-- =============================================================================

BEGIN;

-- 先整体平移，避免唯一约束 uq_wf_node_order (workflow_id, order_index) 更新中间态冲突
UPDATE collection_workflow_nodes
SET order_index = order_index + 10000
WHERE workflow_id = 1;

-- 将 cn_board_historical 与 cn_industry_board 重排到 cn_historical 紧后方，其余节点保持原有相对顺序
WITH ordered AS (
    SELECT
        id,
        node_key,
        order_index,
        CASE
            WHEN node_key = 'cn_realtime'         THEN 0
            WHEN node_key = 'cn_historical'       THEN 1
            WHEN node_key = 'cn_board_historical' THEN 2
            WHEN node_key = 'cn_industry_board'   THEN 3
            ELSE 100 + (order_index - 10000)
        END AS sort_key
    FROM collection_workflow_nodes
    WHERE workflow_id = 1
),
renumbered AS (
    SELECT
        id,
        ROW_NUMBER() OVER (ORDER BY sort_key ASC, order_index ASC) - 1 AS new_order_index
    FROM ordered
)
UPDATE collection_workflow_nodes n
SET order_index = r.new_order_index
FROM renumbered r
WHERE n.id = r.id;

-- 打印调整后的前 20 个节点供核对
SELECT order_index, node_key, display_name, enabled
FROM collection_workflow_nodes
WHERE workflow_id = 1
ORDER BY order_index ASC
LIMIT 25;

COMMIT;
