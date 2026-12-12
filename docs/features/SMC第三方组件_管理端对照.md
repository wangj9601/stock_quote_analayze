# SMC 第三方组件（管理端对照）

> **状态**：已落地  
> **库**：可选依赖 `smartmoneyconcepts`  
> **原则**：只读现算、不入库、不替代自研生产口径

---

## 菜单

| 菜单 | 路由 | API |
| :--- | :--- | :--- |
| SMC 结构事件-第三方组件 | `/smc-events-thirdparty` | `GET /api/admin/smc-thirdparty/events` |
| SMC 扫荡池-第三方组件 | `/smc-liquidity-thirdparty` | `GET /api/admin/smc-thirdparty/liquidity` |

状态探测：`GET /api/admin/smc-thirdparty/status`

---

## 能力

- **结构**：BOS / CHOCH / FVG / OB（`swing_length` 可调）
- **扫荡池**：`smc.liquidity` 等高/等低池 + Swept 推导扫单
- 行情来源与自研相同（本地库 OHLC，个股可点时前复权）
- 支持日/周/月与 CN/HK/指数/板块

---

## 安装

仅运行管理端后端的环境需要（生产若不装，菜单会提示不可用，自研链路不受影响）：

```bash
pip install smartmoneyconcepts pandas
```

---

## 非目标

- 不写 `smc_structure_events` / `smc_liquidity_sweeps`
- 不改采集工作流
- 不替代自研 SMC 结构事件 / 扫荡池菜单
