# 指数与板块 SMC 影子对照报告（benchmark · 2025-01-01 ~ 2026-12-31）

- **耗时**：`205.8s`

## 1. 样本覆盖与有效深度主导项（百分比下限 vs 滚动 ATR）

| 市场类型 | 标的总数 | 满180根 | <60根(不入2年胜率) | Exp-2 下限主导天数占比 | Exp-3 下限主导天数占比 |
| :--- | ---: | ---: | ---: | ---: | ---: |
| CN_IDX | 6 | 6 | 0 | 54.6% | 18.1% |
| CN_IND | 20 | 20 | 0 | 21.7% | 1.3% |

## 2. 三口径事件量级与收益对照

| 市场 | 口径 | 宽事件 | CHOCH | BOS | 未确认 | 交易级(S/A/B) | 内部占比 | 宽事件 T+10 | 交易级 T+10 |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |
| CN_IDX | baseline | 162 | 79 | 70 | 13 | 66 | -- | +0.29% / 51.0% | -0.56% / 40.0% |
| CN_IDX | exp2 | 164 | 62 | 79 | 23 | 52 | 43.3% | +0.35% / 51.6% | -1.09% / 41.2% |
| CN_IDX | exp3 | 190 | 60 | 100 | 30 | 54 | 45.3% | +0.49% / 56.0% | -0.95% / 43.4% |
| CN_IND | baseline | 660 | 316 | 277 | 67 | 272 | -- | +0.56% / 54.3% | +0.90% / 59.6% |
| CN_IND | exp2 | 664 | 232 | 304 | 128 | 203 | 36.0% | +0.50% / 53.6% | +0.80% / 57.5% |
| CN_IND | exp3 | 753 | 260 | 351 | 142 | 212 | 37.3% | +0.44% / 54.1% | +0.68% / 56.9% |

## 3. 标杆宽基逐笔对照（最近 40 笔）

| 指数 | 日期 | 收盘 | Baseline | Exp-2(同参) | Exp-3(低波) | Exp-2内部? | T+10 |
| :--- | :--- | ---: | :--- | :--- | :--- | :---: | ---: |
| 399001.SZ 深证成指 | 2026-06-08 | 14821.19 | choch_bearish | choch_bearish | choch_bearish | True | -6.97 |
| 399001.SZ 深证成指 | 2026-06-22 | 16372.5 | choch_bullish | choch_bullish | choch_bullish | False | -5.837 |
| 399001.SZ 深证成指 | 2026-07-07 | 15225.11 | bos_bearish | bos_bearish | bos_bearish | True | 6.311 |
| 399001.SZ 深证成指 | 2026-07-17 | 13706.88 | choch_bearish | bos_bearish | bos_bearish | False | 0.934 |
| 399001.SZ 深证成指 | 2026-08-17 | 14704.27 | choch_bullish | choch_bullish | choch_bullish | False | -4.688 |
| 399001.SZ 深证成指 | 2026-09-28 | 12858.75 | choch_bearish | bos_bearish | bos_bearish | False | 8.098 |
| 399001.SZ 深证成指 | 2026-11-16 | 10690.78 | bos_bearish | bos_bearish | bos_bearish | False | -4.33 |
| 399001.SZ 深证成指 | 2026-12-23 | 10437.28 | bos_bearish | -- | -- |  | -- |
| 399001.SZ 深证成指 | 2026-12-25 | 10310.05 | -- | bos_bearish | bos_bearish | False | -- |
| 399006.SZ 创业板指 | 2025-02-07 | 2174.35 | bos_bullish | choch_bullish | choch_bullish | True | 4.928 |
| 399006.SZ 创业板指 | 2025-02-14 | 2215.3 | choch_bullish | choch_bullish | choch_bullish | True | -2.027 |
| 399006.SZ 创业板指 | 2025-02-21 | 2281.51 | choch_bullish | choch_bullish | choch_bullish | True | -3.34 |
| 399006.SZ 创业板指 | 2025-03-26 | 2139.9 | bos_bearish | bos_bearish | bos_bearish | False | 11.186 |
| 399006.SZ 创业板指 | 2025-03-31 | 2103.7 | bos_bearish | bos_bearish | bos_bearish | False | 8.238 |
| 399006.SZ 创业板指 | 2025-04-03 | 2065.4 | bos_bearish | bos_bearish | bos_bearish | False | 7.332 |
| 399006.SZ 创业板指 | 2025-05-06 | 1986.41 | choch_bullish | choch_bullish | choch_bullish | True | 3.124 |
| 399006.SZ 创业板指 | 2025-05-26 | 2005.26 | bos_bearish | bos_bearish | bos_bearish | False | -1.596 |
| 399006.SZ 创业板指 | 2025-06-25 | 2128.39 | bos_bullish | choch_bullish | choch_bullish | False | 2.644 |
| 399006.SZ 创业板指 | 2025-07-11 | 2207.1 | choch_bullish | choch_bullish | choch_bullish | False | 6.024 |
| 399006.SZ 创业板指 | 2025-08-13 | 2496.5 | choch_bullish | bos_bullish | bos_bullish | False | 9.08 |
| 399006.SZ 创业板指 | 2025-09-11 | 3053.75 | bos_bullish | bos_bullish | bos_bullish | False | 5.96 |
| 399006.SZ 创业板指 | 2025-10-24 | 3171.57 | bos_bullish | bos_bullish | bos_bullish | False | 1.155 |
| 399006.SZ 创业板指 | 2025-11-20 | 3042.34 | choch_bearish | choch_bearish | choch_bearish | True | -0.826 |
| 399006.SZ 创业板指 | 2025-12-08 | 3190.27 | bos_bullish | bos_bullish | bos_bullish | True | 0.054 |
| 399006.SZ 创业板指 | 2026-01-05 | 3294.55 | choch_bullish | bos_bullish | bos_bullish | False | 1.307 |
| 399006.SZ 创业板指 | 2026-03-04 | 3164.37 | choch_bearish | choch_bearish | choch_bearish | True | -5.751 |
| 399006.SZ 创业板指 | 2026-03-23 | 3235.22 | -- | bos_bearish | bos_bearish | True | 2.3 |
| 399006.SZ 创业板指 | 2026-04-10 | 3448.79 | bos_bullish | bos_bullish | bos_bullish | False | 6.35 |
| 399006.SZ 创业板指 | 2026-05-07 | 3833.06 | choch_bullish | bos_bullish | bos_bullish | False | -0.086 |
| 399006.SZ 创业板指 | 2026-05-28 | 4125.07 | bos_bullish | bos_bullish | bos_bullish | False | -7.608 |
| 399006.SZ 创业板指 | 2026-06-08 | 3811.78 | choch_bearish | choch_bearish | choch_bearish | False | -9.98 |
| 399006.SZ 创业板指 | 2026-06-22 | 4359.39 | bos_bullish | structure_shift_unconfirmed | structure_shift_unconfirmed | False | -9.417 |
| 399006.SZ 创业板指 | 2026-07-02 | 4017.27 | choch_bearish | choch_bearish | choch_bearish | True | 8.085 |
| 399006.SZ 创业板指 | 2026-07-30 | 3244.62 | choch_bearish | choch_bearish | choch_bearish | False | -10.523 |
| 399006.SZ 创业板指 | 2026-08-17 | 3740.16 | choch_bullish | choch_bullish | choch_bullish | False | -8.061 |
| 399006.SZ 创业板指 | 2026-08-25 | 3397.51 | bos_bearish | bos_bearish | bos_bearish | True | 1.113 |
| 399006.SZ 创业板指 | 2026-09-02 | 3312.24 | bos_bearish | bos_bearish | bos_bearish | True | 0.023 |
| 399006.SZ 创业板指 | 2026-09-28 | 3139.82 | bos_bearish | bos_bearish | bos_bearish | True | 12.534 |
| 399006.SZ 创业板指 | 2026-11-16 | 2320.02 | bos_bearish | bos_bearish | bos_bearish | False | -9.576 |
| 399006.SZ 创业板指 | 2026-12-23 | 2227.33 | bos_bearish | bos_bearish | bos_bearish | False | -- |