# SMC 交易级过滤 — 规则说明

> **状态**：已落地（v1）  
> **实现**：`backend_core/analysis/smc_events/trade_grade.py`  
> **原则**：宽事件批算入库口径不变；交易级是查询/导出层的二次收窄，服务交易观察。

---

## 1. 为什么要两层

| 层级 | 用途 | 密度预期 |
| :--- | :--- | :--- |
| 宽事件 `smc_structure_events` | 复盘、全市场扫描、启动观察前置 | 可偏密 |
| 交易级（本规则） | 交易观察候选、人工确认价区 | **少而准** |

最终目标是为交易服务时：**不能把宽事件直接当买卖触发**。

---

## 2. 交易级收录规则（v1）

必须同时满足：

1. **事件键** ∈ `choch_bullish` / `choch_bearish` / `bos_bullish` / `bos_bearish`  
   - **排除** `structure_shift_unconfirmed`
2. **破位超幅** `|excess_pct| ≥ 0.8`（百分点，可调）
3. **同向价区**  
   - CHOCH：同向活跃 OB **或** 同向未补 FVG  
   - BOS：必须同向活跃 OB（仅有 FVG 不收录，降噪）

### 等级

| 等级 | 条件 | 默认 | 含义 |
| :--- | :--- | :--- | :--- |
| A | CHOCH + 同向活跃 OB | 开 | 优先观察 |
| B | CHOCH + 同向未补 FVG（无合格 OB） | 开 | 次优 |
| C | BOS + 同向活跃 OB | **关** | 趋势延续；需 `include_bos_continuation=true` |

附加字段：`trade_side`（long/short）、`trade_zone_*`、`trade_hint`（明确不自动下单）。

> 默认关闭 C：近一个月样本里 BOS 延续占比过高，不利于交易观察密度。

---

## 3. 使用方式

### 管理端 API / UI

```
GET /api/admin/smc-events?trade_grade=true&start_date=YYYY-MM-DD&end_date=YYYY-MM-DD
GET /api/admin/smc-events/export?trade_grade=true&start_date=...&end_date=...
```

可选：`min_abs_excess_pct=0.8`、`include_bos_continuation=true`（纳入等级 C）

管理端 **SMC 结构事件查询**页：勾选「仅交易级」/「含 BOS 延续(C)」即可按同口径筛选与导出。

### 复盘页 API / UI

```
GET /api/market_review/smc-trade-grade?trade_date=YYYY-MM-DD
```

可选：`include_bos_continuation=true`。管理端每日复盘与分析页「每日复盘」均展示「交易级 SMC」区块。

### 命令行导出

```bash
cd /opt/stock_quote/current
/opt/stock_quote/run_prod.sh test/export_smc_trade_grade.py --days 31
```

输出目录：`exported_docs/smc_trade_grade/<stamp>/`  
（生产建议写到 `/opt/stock_quote/shared/reports/smc_trade_grade/`）

---

## 4. 非目标（本期不做）

- 不改 `smc_engine` / 批算写入规则  
- 不自动写入交易观察 / 正式交易  
- 不把第三方 `smartmoneyconcepts` 写入生产事件表（对照见独立菜单 / `smc-thirdparty` API）  
- 不把交易级结果回写覆盖宽事件表  

后续可选项：一键「加入交易观察」、量能/板块环境再收窄。
