# SMC 趋势转换与 CHOCH 判定逻辑优化方案（v2 · 审查修订版）

> **文档状态**：v2 修订完成（已吸收 `SMC趋势转换与CHOCH判定逻辑优化方案_审查意见.md` 全部阻断与重要意见，待终审后进入阶段 1 实施）  
> **修订日期**：2027-01-01  
> **涉及核心模块**：
> - `backend_core/analysis/swing_zigzag.py`（分形预选与 ZigZag 波段提取）
> - `backend_core/analysis/market_structure.py`（HH/HL 标注与趋势状态判定）
> - `backend_core/analysis/smc_engine.py`（受保护位识别、破位语境映射与 CHOCH/BOS 事件检测）
> - `backend_core/analysis/smc_events/batch_engine.py`（每日 Point-in-Time 批量采集与区间回填）
> - `backend_core/analysis/smc_events/storage.py` & `trade_grade.py`（查询透出与交易级分层）
> - `scripts/backfill_smc_sweeps_only.py`（扫单回填口径同步）
> - `admin/src/views/SmcEventsView.vue`（管理端列表与详情展示）

---

## 1. 背景与现状梳理

以管理端「SMC 结构事件查询」中的 `688291 金橙子（2026-06-23）` 为例：
- **结构事件**：`CHOCH · 看涨` / `看涨性质转换`
- **趋势 / 偏向**：`趋势转换` / `偏向：中性`
- **破位关键价**：`57.28`（`2026-05-21`）
- **当日收盘 / 超幅**：`63.78`（`+11.35%`）

### 1.1 现行判定链路
1. **摆动点提取**：取最近 `180` 根前复权 K 线，用 Williams 分形（`left=2, right=2`）提取局部极值，再按窗口末日收盘价与末日 `ATR(14)` 算出固定金额阈值 `depth = max(last_close * 2.5%, ATR * 1.5)` 进行 ZigZag 交替过滤。
2. **趋势判定（`_trend_from_labels`）**：取近 `8` 个摆动点，通过 `HH/HL/LH/LL` 序列判定 `uptrend / downtrend / transition / range / insufficient`。
3. **两套“偏向”分离**：
   - **展示偏向（`trend_to_structure_bias`）**：`transition` 固定映射为 `neutral`（中性），表示大结构尚未完全翻转；
   - **破位语境（`_break_context_bias`）**：`transition` 下若 `reason == "bull_pair_after_bear"` 或近 8 点空头标注占优，映射为 `bearish`，从而向上破位归类为 `choch_bullish`。
4. **破位门槛**：收盘价需有效越过最近确认的摆动位并满足动态缓冲：
   $$\text{close} \ge \text{level} \times \left(1 + \max\left(0.5\%,\; \frac{0.3 \times \text{ATR}}{\text{level}}\right)\right)$$

### 1.2 `688291 金橙子` 样本复算校正（修正 v1 误判）
经前复权日线 180 根窗口逐日 Point-in-Time 复算，该样本的真实路径为**“内部高点先行突破，主结构收盘确认发生在 HH+HL 之后”**，而非 v1 误认为的“二次上破”：
- 制造 `2026-03-23` 低点 `34.93` 的受保护高点为 `2026-02-26` 的 `55.39`；
- **`2026-05-19`（内部高点样本）**：收盘 `53.62` 突破 `2026-05-11` 的 `50.75`（低于受保护位 `55.39`），属下跌过程中的**内部小高点突破**；
- `2026-05-21` 最高价 `57.28` 打出 `HH`（但收盘 `54.46` 未过 `55.39`），`05-22` 收盘 `55.85` 仍低于有效缓冲门槛（约 `56.23`），均未形成收盘破位；
- `2026-06-03` 确认低点 `45.68`（`HL`）后，结构形成 `HH+HL` 进入 `bull_pair_after_bear`；
- **`2026-06-23`（首次主结构收盘确认样本）**：收盘 `63.78` **首次**同时有效越过受保护高点 `55.39` 与最近摆动高点 `57.28`，因此当日记为 `choch_bullish` 在业务语义上是正确的。

---

## 2. 现行逻辑合理性评估

### 2.1 保留的合理设计
- **收盘确认 + ATR 动态破位缓冲**：区分盘中插针与实体破位，适配高波动板块。
- **右侧 2 根确认（`pivot_index + 2 < bar_index`）与已破位去重**：防前视、防同一价位反复触发。
- **展示偏向与破位语境解耦**：单次 CHOCH 不立刻将大结构偏向改写为看涨。

### 2.2 需解决的核心问题清单

| 编号 | 类别 | 问题点 | 代码位置 | 影响 |
| :--- | :--- | :--- | :--- | :--- |
| **Q1** | 趋势底层 | 趋势判定未对齐右侧确认时点，窗口末端未确认极值提前改写 `trend`；且计数规则（`hh_hl_count`）可压过最新 `LL/LH` | `market_structure.py`<br>`_trend_from_labels()` | 直接污染破位语境与列表趋势标签（如 `688291` 在 `06-04` 仍以 `34.93 LL` 为最近低点时已被计数判为 `uptrend`）。 |
| **Q2** | 破位语境 | `mixed_legs` 是残余分类桶，按近 8 点多空点数强行归边，会把扩张/收敛震荡误报成 `CHOCH` | `market_structure.py`<br>`smc_engine.py` | 无序震荡里产生伪 `CHOCH`，并混入默认交易级观察名单。 |
| **Q3** | 关键价位 | 未区分“主结构受保护位（Protected Swing）”与“下跌中继内部弱反弹小高点” | `smc_engine.py`<br>`detect_structure_events()` | 如 `688291` `05-19` 突破 `50.75` 的内部反弹也会报主 `CHOCH`，拉低信号纯度。 |
| **Q4** | 波段尺度 | ZigZag 使用窗口末日收盘价与末日 ATR 算出的固定金额 `depth` 过滤整段 180 根 K 线 | `swing_zigzag.py`<br>`zigzag_from_fractals()` | 半年内大涨/大跌股前后尺度严重失真，导致早期 `HH/LH` 计数偏移。 |
| **Q5** | 列表可读性 | 管理端只展示 `趋势转换 / 偏向：中性`，未展示 `trend_reason`、已确认结构链及“破位语境” | `storage.py`<br>`SmcEventsView.vue` | 使用者无法理解“中性偏向为何报看涨 CHOCH”，也无法区分空转多与混合震荡。 |

> **已知次级边界（本次登记观察，暂不强行大改）**：等高/等低标为 `—` 后不进入最近高低点序列；近 8 点滑窗边界移出旧点导致 `transition / range / uptrend` 切换。将在 2 年全市场回测中统计其发生频率再评估是否单独处理。

---

## 3. 分项优化方案（按依赖顺序设计）

### 优化项 A（阶段 1 · 展示先行）：管理端透出结构依据与双偏向

**改动范围**：`storage.py`、`smc_events_admin_routes.py`、`SmcEventsView.vue`（**零风险，不改任何计算和落库口径**）

1. **后端从既有 `detail` 提取透出字段**（无需改表结构）：
   - `trend_reason` / `trend_reason_label`（如 `空转多转换`、`多转空转换`、`扩张震荡`、`高低点交叉`、`连续抬升`）；
   - `confirmed_structure_chain`：**仅拼接已完成右侧确认（`index + confirm_right < bar_index`）的近 4~6 个摆动点标签**（如 `LH→LL→HL→HH`），避免把当日末端未确认极值写进依据；
   - `structure_bias`（展示偏向，如 `中性`）与 `break_context_bias`（来自 `detail.last_event.structure_bias`，即破位语境，如 `空头`）；
   - 预留 `is_internal` 字段展示位（阶段 2B 上线后自动亮出 `主结构` / `内部结构` 标签）。
2. **前端列表与详情展示**：
   - 「趋势 / 偏向」列保留原有标签，下方或 Tooltip 清晰展示：`近端结构链`、`原因说明`、`破位语境`（明确标注“展示偏向：中性 / 破位语境：空头”）。

---

### 优化项 B（阶段 2A · 趋势底层与 `mixed_legs` 拆分）：先净化趋势与语境

#### B1. 修正趋势判定底层规则（`market_structure.py`）
1. **统一确认时点**：`analyze_market_structure` 计算用于展示与入库的 `trend` 时，采用与 `detect_structure_events` 一致的右侧确认过滤（排除 `index + fractal_right >= last_bar_index` 的未确认末端极值），消除“事件等确认、趋势不等确认”的口径撕裂。
2. **禁止计数规则压过最新反向极值**：
   - 当最新已确认低点 `last_low_st == "LL"` 时，`hh_hl_count` 不能单独判定为 `uptrend`（应降为 `transition` 或 `range`）；
   - 对称地，当最新已确认高点 `last_high_st == "HH"` 时，`lh_ll_count` 不能单独判定为 `downtrend`。

#### B2. 拆开 `mixed_legs` 残余分类桶（`market_structure.py` & `smc_engine.py`）
将当前混在一起的 `mixed_legs` 拆分为 3 个明确原因码：
- `expanding_range` / `contracting_range`（扩张 `HH+LL` 或收敛 `LH+HL`）：破位语境严格为 **`neutral`**，破位事件记为 **`structure_shift_unconfirmed`**；
- `single_bull_pair` / `single_bear_pair`（仅有单组 `HH+HL` 或 `LH+LL`，未达连续或转换门槛）：单独标识，不与无序震荡混用；
- `mixed_legs`（其余真正打架的混合态）：破位语境严格为 **`neutral`**，不再按近 8 点多空数量硬凑成 `CHOCH`。

---

### 优化项 C（阶段 2B · 受保护位与事件分类合成规则）：修正 CHOCH / BOS 口径

> **核心原则（吸收阻断审查意见 #1、#2、#3、#5）**：  
> **以“主结构受保护位是否已被收盘有效突破”作为趋势转换是否兑现的唯一标准**，不再用“是否已出现 `HH+HL` 标签”代替收盘确认。

#### C1. 受保护摆动位（Protected Swing）明确定义
- **空头语境下的受保护高点（Protected High）**：最近一个**制造了最低低点（`LL`，或区间主要低点）之前的最后一个已确认摆动高点**。
  - 若该高点仅被影线刺破但收盘未越过缓冲门槛（如 `688291` 的 `55.39` 在 `05-21/05-22` 的表现），**该受保护位依然有效**，继续作为主结构 CHOCH 观察位；
  - 一旦出现更高的新确认高点（如 `57.28`），在收盘有效越过受保护高点或新确认高点时触发首次主结构收盘转换。
- **多头语境下的受保护低点（Protected Low）**：对称定义为制造最近最高高点（`HH`）之前的最后一个已确认摆动低点；新的 `HL` 确认后，主结构延续所要保护的低点同步上移至该 `HL`。
- **移除 `min_swing_bars` 并列写法**：不将当前未在 SMC 链路生效的 `min_swing_bars` 作为受保护位替代条件。

#### C2. 破位分类的严格合成顺序（第一阶段采用方案 A：分层标记，不丢数据）
1. **第一步（判级别）**：判断本次收盘突破的 `level` 是**主结构受保护位**还是**内部摆动位**：
   - 若为内部摆动位（例如下跌中继里低于受保护高点的小反弹高点，如 `688291` `05-19` 突破 `50.75`）：保留事件记录，标记 **`is_internal = True`**（事件摘要与列表标明“内部结构”）；
   - 若为主结构位：标记 **`is_internal = False`**。
2. **第二步（判类型：CHOCH vs BOS，严格对称）**：
   - **主结构转换完成前**（含 `downtrend`，以及 `bull_pair_after_bear` 但受保护高点尚未被收盘有效突破）：
     - 向上有效收盘突破主结构高点 → **`CHOCH · 看涨`**（首次主结构收盘确认，保护现有单测 `test_transition_prior_bear_break_high_is_choch_bullish` 及 `688291` `06-23` 样本）；
     - 向下有效收盘跌破新 `HL` / 低点 → **`BOS · 看跌`**（与现行空头语境保持严格对称，代表空翻多失败、空头延续）。
   - **主结构转换完成后**（受保护高点已被收盘有效突破，且新延续结构已确认）：
     - 继续向上有效收盘突破更新的 `HH` → **`BOS · 看涨`**（多头结构延续）；
     - 反手向下有效收盘跌破受保护低点（新 `HL`） → **`CHOCH · 看跌`**（多转空性质转换）。
   - **中性震荡态**（`expanding_range` / `contracting_range` / `mixed_legs` / `range`）：
     - 向上或向下破位 → **`structure_shift_unconfirmed`**。

3. **交易级（`trade_grade`）联动**：
   - 第一阶段影子对照时，同步评估 `is_internal = True` 的内部 CHOCH 是否从默认交易级（S/A/B）剔除或降级，避免误删有效主结构信号。
   - **方案 B（直接丢弃内部破位）** 留待 2 年全市场对照完成后，再决定是否作为主 CHOCH 的唯一入口。

---

### 优化项 D（阶段 2B · ZigZag 相对波幅与时点 ATR）

#### D1. 相对比例 + 滚动 ATR 过滤
将 `zigzag_from_fractals` 的过滤条件由固定金额 `move < depth` 升级为相对前一确认摆动点的比例过滤：
$$\frac{|p.\text{price} - \text{last.price}|}{\text{last.price}} < \max\left(\text{MIN\_DEPTH\_PCT},\; \frac{\text{ATR\_DEPTH\_MULT} \times \text{ATR}(p)}{\text{last.price}}\right)$$
- **时点防前视**：直接复用 `swing_zigzag.wilder_atr_series`（严格仅用 `[0..i]` 历史 TR）；
- **ATR 取值点约定**：统一取**候选点 `p` 当日的滚动 ATR**（`atr_series[p["index"]]`），更贴合该段波幅形成时的真实波动环境（无 ATR 序列时退化为 `MIN_DEPTH_PCT = 2.5%`）。

#### D2. 调用方隔离清单（严禁误伤非 SMC 策略）

| 调用方 | 本次是否启用新相对深度 | 说明 |
| :--- | :---: | :--- |
| `backend_core/analysis/market_structure.py` | **是** | SMC 与趋势结构主入口 |
| `backend_core/analysis/smc_events/batch_engine.py`（Stage 1 预筛 + Stage 2 正式事件） | **是** | 必须与 `market_structure.py` 100% 同源，避免预筛与正式结果分叉 |
| `scripts/backfill_smc_sweeps_only.py` | **是** | 扫单回填依赖同一摆动链，必须同步口径 |
| `swing_zigzag.py::extract_zigzag_swing`（Fib / KDE 结构锚） | **否（保持原参数默认）** | 暂不联动，避免影响现有 Fibonacci / KDE 展示与策略 |
| `backend_core/analysis/sepa/vcp.py` | **否（保持原参数默认）** | 独立 VCP 策略，暂不改动 |
| `backend_core/analysis/chart_patterns/pivots.py` | **否（保持原参数默认）** | 独立形态识别，暂不改动 |

---

## 4. 全 A 股 2 年期新旧逻辑对照回测方案

在正式修改生产事件表之前，必须通过**独立影子回测脚本**完成全 A 股近 2 年（约 480~500 个交易日）的新旧口径对照。

### 4.1 回测口径与防重绘要求
- **标的池**：全 A 股（`CN`，剔除 ST/退市可选单独统计），覆盖近 2 年完整行情（覆盖震荡市、急跌市、结构性牛市）。
- **严格 Point-in-Time 重算**：由于同一股票换截止日会导致 ZigZag 历史重绘，新旧两套逻辑均必须按**“每个交易日 `T` 仅使用 `<= T` 的最近 180 根前复权日线重算，并仅取 `bar_date == T` 的当日事件”**执行，并与数据库现存落库事件做一致性核对。
- **分层对照实验（便于归因）**：
  - `Baseline`：现行线上逻辑；
  - `Exp-1 (阶段 2A)`：`Baseline` + 趋势确认时点对齐 + 计数不压过最新 `LL/LH` + `mixed_legs` 拆分；
  - `Exp-2 (阶段 2B)`：`Exp-1` + ZigZag 相对波幅（时点 ATR） + 受保护位 `is_internal` 分层标记。

### 4.2 核心量化与人工验收指标
1. **事件量级分拆统计**（必须分三组，避免漏估交易级影响）：
   - 宽事件总数（`CHOCH`、`BOS`、`structure_shift_unconfirmed` 各自占比与增减幅）；
   - **默认交易级名单数量（S/A/B，不含 BOS 延续）** 变化；
   - **打开 BOS 延续后的交易级数量（S/A/B/C）** 变化；
   - `is_internal = True` 内部结构事件占比。
2. **收益与胜率对照（辅助指标）**：
   - 各档信号（主结构 CHOCH、内部 CHOCH、原 `mixed_legs` 被降级样本、被转 BOS 样本）触发后的 `T+5 / T+10 / T+20` 均收益、中位数收益、胜率及最大回撤。
3. **逐笔人工结构抽检（必选项，不可仅凭收益率拍板）**：
   - 固定抽检清单（含 `688291 金橙子` 的 `05-19` 与 `06-23`，以及新旧分歧最大的 30~50 笔样本），逐笔核对：
     - `被突破价`、`是否为受保护位`、`此前收盘是否已越过受保护位`、`当日趋势原因`；
     - 确认**没有把首次主结构收盘突破误改成 BOS**，且**内部弱反弹突破已被准确标记为 `is_internal`**。

---

## 5. 双云（阿里云 & 百度云）发布与历史数据回填计划

对照回测报告通过审查、代码合入并补齐单测后，按以下流程在**阿里云**与**百度云**同步执行上线与 2 年历史数据回填。

### 5.1 回填覆盖范围与数据策略
- **覆盖周期**：`daily`（日线）、`weekly`（周线）、`monthly`（月线），以及扫单事件（`backfill_smc_sweeps_only.py`）。
- **覆盖市场**：优先全 A 股个股（`CN`）；按需同步 `CN_IDX / CN_IND / CN_CON / HK`。
- **回填前备份**：回填前在阿里云和百度云数据库分别对旧表做逻辑备份或按日期范围导出汇总快照（保留对比基线与回滚能力）。
- **幂等覆盖**：复用 `batch_engine.py` 既有的 `upsert_smc_events` + `delete_stale_smc_events` 机制，确保旧口径下不再触发的脏记录被干净清理，不留新旧混杂数据。

### 5.2 双云执行约束与防 OOM 策略
- **阿里云环境特别注意**：阿里云采集机内存约 **3.5GB 且无 swap**，全 A 股 2 年区间直接一次性跑极易触发 OOM 被系统强杀。
  - **分段回填**：按**季度或自然月**切分时间窗（例如每批 1~2 个月，循环执行），支持按日期断点续跑；
  - **参数限流**：显式控制环境变量 `SMC_EVENTS_WORKERS=2`（或 `1`）、`SMC_EVENTS_CODE_BATCH=200~300`，将单批驻留 K 线压在安全水位内；
  - **避开盘后高峰**：在非采集高峰窗口执行，监控进程内存与数据库连接数。
- **百度云环境**：根据实际机器内存配置对应 `SMC_EVENTS_WORKERS` 与 `SMC_EVENTS_CODE_BATCH`，同样采用按月/按季分段脚本执行，保持与阿里云一致的命令行参数与校验口径。
- **双云一致性校验**：回填完成后，在阿里云与百度云分别抽查同批交易日的事件总条数、多空分布、默认交易级条数及 `688291` 等标杆样本，确认两云数据 100% 一致。

---

## 6. 实施路线图

1. **阶段 1（立即执行，无口径风险）**：落地优化项 A（管理端透出 `trend_reason`、已确认结构链、展示偏向 vs 破位语境）。
2. **阶段 2（影子对照，不改生产库）**：实现 `Exp-1` 与 `Exp-2` 开关及全 A 股 2 年期 Point-in-Time 影子回测脚本，输出量化对照报告与 30~50 笔人工结构抽检表。
3. **阶段 3（终审合入与双云回填）**：
   - 回测报告审查通过后，正式切换默认逻辑并更新 `test/test_smc_engine.py`、`test/test_market_structure.py` 等单测；
   - 阿里云、百度云发版并按月/按季分段执行 2 年历史数据回填（日/周/月 + 扫单）与双云一致性核验。
