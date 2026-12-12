# 交易级 SMC 导出

- 区间：`2026-11-11` ~ `2026-12-12`
- 宽事件：`8310` → 交易级：`2247`（压缩至 27.0%）
- 超幅下限：`0.8%`
- 等级分布：`{'A': 2145, 'B': 102}`
- 方向分布：`{'long': 1972, 'short': 275}`

## 规则

- 排除 `structure_shift_unconfirmed`
- A：CHOCH + 同向活跃 OB
- B：CHOCH + 同向未补 FVG
- C：BOS + 同向活跃 OB
- 不自动下单，价区仅供交易观察/人工确认

明细：`trade_grade_events.csv`
