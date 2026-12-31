<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts'
import {
  formatPct,
  formatYi,
  netClass,
  useFundFlowDashboard,
  yuanToYi,
} from '@/composables/useFundFlowDashboard'
import type { BoardFundFlowRankPeriod, BoardFundFlowTodayItem } from '@/services/boardFundFlow.service'
import type { StockFundFlowRankItem } from '@/services/stockFundFlowRank.service'
import { boardDetailUrl, stockDetailUrl } from '@/utils/publicStockLinks'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import MobileCardList from '@/mobile/components/MobileCardList.vue'

type FlowTarget = 'industry' | 'concept' | 'stock'
type FlowViewMode = 'chart' | 'list'

const PAGE_SIZE = 20

const {
  boardFlowPeriods,
  boardFlowPeriod,
  boardFlowPeriodLabel,
  boardFlowRangeText,
  industryRows,
  conceptRows,
  industryTableRows,
  conceptTableRows,
  industryLoading,
  conceptLoading,
  industryEmpty,
  conceptEmpty,
  industryError,
  conceptError,
  loadBoardKind,
  constituentsVisible,
  constituentsLoading,
  constituentsEmpty,
  constituentsError,
  constituentsEmptyMsg,
  constituentsTitle,
  constituentsMetaText,
  constituentsTableRows,
  constituentsBoardKind,
  constituentsBoardCode,
  constituentsBoardName,
  openBoardConstituents,
  resetConstituents,
  stockFlowPeriod,
  stockFlowLoading,
  stockFlowEmpty,
  stockFlowError,
  stockFlowPeriodLabel,
  stockFlowRangeText,
  stockFlowRows,
  stockFlowTableRows,
  loadStockFlowRank,
} = useFundFlowDashboard()

const target = ref<FlowTarget>('industry')
const viewMode = ref<FlowViewMode>('chart')
const page = ref(1)

const stockDetailVisible = ref(false)
const selectedStock = ref<StockFundFlowRankItem | null>(null)

const chartElRef = ref<HTMLDivElement | null>(null)
let chartInstance: echarts.ECharts | null = null
let resizeObserver: ResizeObserver | null = null

const activePeriod = computed<BoardFundFlowRankPeriod>({
  get: () => (target.value === 'stock' ? stockFlowPeriod.value : boardFlowPeriod.value),
  set: (val) => {
    boardFlowPeriod.value = val
    stockFlowPeriod.value = val
  },
})

const currentLoading = computed(() => {
  if (target.value === 'industry') return industryLoading.value
  if (target.value === 'concept') return conceptLoading.value
  return stockFlowLoading.value
})

const currentEmpty = computed(() => {
  if (target.value === 'industry') return industryEmpty.value
  if (target.value === 'concept') return conceptEmpty.value
  return stockFlowEmpty.value
})

const currentError = computed(() => {
  if (target.value === 'industry') return industryError.value
  if (target.value === 'concept') return conceptError.value
  return stockFlowError.value
})

const metaSummary = computed(() => {
  const label = target.value === 'stock' ? stockFlowPeriodLabel.value : boardFlowPeriodLabel.value
  const range = target.value === 'stock' ? stockFlowRangeText.value : boardFlowRangeText.value
  const total =
    target.value === 'industry'
      ? industryTableRows.value.length
      : target.value === 'concept'
        ? conceptTableRows.value.length
        : stockFlowTableRows.value.length
  const parts = [`${label}净流入`, range, total > 0 ? `${total} 项` : ''].filter(Boolean)
  return parts.join(' · ')
})

const currentListTotal = computed(() => {
  if (target.value === 'industry') return industryTableRows.value.length
  if (target.value === 'concept') return conceptTableRows.value.length
  return stockFlowTableRows.value.length
})

const pagedBoardRows = computed<BoardFundFlowTodayItem[]>(() => {
  if (target.value === 'stock') return []
  const list = target.value === 'industry' ? industryTableRows.value : conceptTableRows.value
  const start = (page.value - 1) * PAGE_SIZE
  return list.slice(start, start + PAGE_SIZE)
})

const pagedStockRows = computed<StockFundFlowRankItem[]>(() => {
  if (target.value !== 'stock') return []
  const start = (page.value - 1) * PAGE_SIZE
  return stockFlowTableRows.value.slice(start, start + PAGE_SIZE)
})

const currentConstituentsBoardUrl = computed(() => {
  if (!constituentsBoardCode.value) return ''
  return boardDetailUrl({
    boardKind: constituentsBoardKind.value,
    boardCode: constituentsBoardCode.value,
    boardName: constituentsBoardName.value,
  })
})

function cssVar(name: string, fallback: string): string {
  if (typeof window === 'undefined') return fallback
  const val = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return val || fallback
}

function buildBarOption(
  names: string[],
  values: number[],
  periodLabel: string,
  hint: string
): echarts.EChartsOption {
  const muted = cssVar('--m-muted', '#4b5866')
  const divider = cssVar('--m-divider', '#e7e2d9')
  const rise = cssVar('--m-rise', '#c23b3b')
  const fall = cssVar('--m-fall', '#2f9e6b')
  const useZoom = names.length > 16
  const startPct = useZoom ? Math.max(0, ((names.length - 16) / names.length) * 100) : 0

  return {
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      confine: true,
      formatter: (params: unknown) => {
        const list = Array.isArray(params) ? params : [params]
        const p = list[0] as { name?: string; value?: number }
        const v = Number(p?.value ?? 0)
        const sign = v > 0 ? '+' : ''
        return `${p?.name || ''}<br/>${periodLabel}净流入：${sign}${v.toFixed(2)} 亿<br/>${hint}`
      },
    },
    grid: { left: 84, right: useZoom ? 32 : 16, top: 10, bottom: 26 },
    dataZoom: useZoom
      ? [
          {
            type: 'slider',
            yAxisIndex: 0,
            width: 12,
            right: 2,
            start: startPct,
            end: 100,
            brushSelect: false,
          },
          { type: 'inside', yAxisIndex: 0, start: startPct, end: 100 },
        ]
      : [],
    xAxis: {
      type: 'value',
      axisLabel: { fontSize: 10, color: muted },
      splitLine: { lineStyle: { type: 'dashed', color: divider } },
    },
    yAxis: {
      type: 'category',
      data: names,
      axisLabel: { fontSize: 11, color: muted, width: 76, overflow: 'truncate' },
    },
    series: [
      {
        type: 'bar',
        data: values.map((v) => ({
          value: v,
          itemStyle: {
            color: v >= 0 ? rise : fall,
            borderRadius: v >= 0 ? [0, 3, 3, 0] : [3, 0, 0, 3],
          },
        })),
        barMaxWidth: 10,
      },
    ],
  }
}

function handleChartClick(params: { dataIndex?: number }): void {
  const idx = Number(params?.dataIndex)
  if (!Number.isFinite(idx)) return
  if (target.value === 'stock') {
    const row = stockFlowRows.value[idx]
    if (row) openStockSheet(row)
    return
  }
  const kind = target.value
  const rows = kind === 'industry' ? industryRows.value : conceptRows.value
  const row = rows[idx]
  if (row?.board_code) {
    void openBoardConstituents(kind, row.board_code, row.board_name || '')
  }
}

function paintChart(): void {
  if (viewMode.value !== 'chart' || currentEmpty.value || currentError.value) {
    chartInstance?.clear()
    return
  }
  const el = chartElRef.value
  if (!el) return
  if (!chartInstance) {
    chartInstance = echarts.init(el)
    chartInstance.on('click', handleChartClick)
  }

  if (target.value === 'stock') {
    const rows = stockFlowRows.value
    const names = rows.map((r) => String(r.name || r.code || '--'))
    const values = rows.map((r) => yuanToYi(r.net_amount) ?? 0)
    chartInstance.setOption(
      buildBarOption(names, values, stockFlowPeriodLabel.value || '日', '点击查看个股详情'),
      true
    )
  } else {
    const rows = target.value === 'industry' ? industryRows.value : conceptRows.value
    const names = rows.map((r) => String(r.board_name || r.board_code || '--'))
    const values = rows.map((r) => yuanToYi(r.main_net_inflow) ?? 0)
    chartInstance.setOption(
      buildBarOption(names, values, boardFlowPeriodLabel.value || '日', '点击查看成分股'),
      true
    )
  }
  chartInstance.resize()
}

async function loadCurrent(): Promise<void> {
  page.value = 1
  if (target.value === 'stock') {
    await loadStockFlowRank(40)
  } else {
    await loadBoardKind(target.value)
  }
  await nextTick()
  paintChart()
}

function openBoardSheet(row: BoardFundFlowTodayItem): void {
  if (!row?.board_code) return
  const kind = target.value === 'concept' ? 'concept' : 'industry'
  void openBoardConstituents(kind, row.board_code, row.board_name || '')
}

function openStockSheet(row: StockFundFlowRankItem): void {
  selectedStock.value = row
  stockDetailVisible.value = true
}

function handleConstituentsClosed(open: boolean): void {
  constituentsVisible.value = open
  if (!open) {
    resetConstituents()
  }
}

function retryConstituents(): void {
  if (!constituentsBoardCode.value) return
  void openBoardConstituents(
    constituentsBoardKind.value,
    constituentsBoardCode.value,
    constituentsBoardName.value
  )
}

watch([target, activePeriod], () => {
  void loadCurrent()
})

watch(viewMode, async (mode) => {
  if (mode !== 'chart') return
  await nextTick()
  paintChart()
})

onMounted(() => {
  if (typeof ResizeObserver !== 'undefined' && chartElRef.value) {
    resizeObserver = new ResizeObserver(() => {
      chartInstance?.resize()
    })
    resizeObserver.observe(chartElRef.value)
  }
  void loadCurrent()
})

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  resizeObserver = null
  chartInstance?.dispose()
  chartInstance = null
})
</script>

<template>
  <section class="m-ff-tab">
    <div class="m-ff-controls">
      <select v-model="target" class="m-ff-select" aria-label="资金流向类别">
        <option value="industry">行业板块</option>
        <option value="concept">概念板块</option>
        <option value="stock">个股排行</option>
      </select>

      <select v-model="activePeriod" class="m-ff-select m-ff-select--period" aria-label="统计周期">
        <option v-for="p in boardFlowPeriods" :key="p.value" :value="p.value">
          {{ p.label }}
        </option>
      </select>

      <div class="m-ff-view-toggle" role="group" aria-label="展示模式">
        <button
          type="button"
          class="m-ff-mode-btn"
          :class="{ 'is-active': viewMode === 'chart' }"
          @click="viewMode = 'chart'"
        >
          排行图
        </button>
        <button
          type="button"
          class="m-ff-mode-btn"
          :class="{ 'is-active': viewMode === 'list' }"
          @click="viewMode = 'list'"
        >
          列表
        </button>
      </div>
    </div>

    <div class="m-ff-meta">
      <span>{{ metaSummary || '资金流向排行' }}</span>
      <span v-if="target !== 'stock'" class="m-ff-hint">点击柱条/卡片看成分股</span>
    </div>

    <div v-show="viewMode === 'chart'" class="m-card m-ff-chart-card">
      <div v-if="currentLoading" class="m-ff-chart-state">
        <div class="m-skeleton m-ff-chart-sk" />
      </div>
      <div v-else-if="currentError" class="m-ff-chart-state is-error" role="alert">
        <p class="m-ff-state-msg">{{ currentError }}</p>
        <button type="button" class="m-btn m-btn--primary" @click="loadCurrent">重试</button>
      </div>
      <div v-else-if="currentEmpty" class="m-ff-chart-state">
        <p class="m-muted m-ff-state-msg">暂无资金流向数据（请先完成日采）</p>
      </div>
      <div
        v-show="!currentLoading && !currentError && !currentEmpty"
        ref="chartElRef"
        class="m-ff-chart"
      />
    </div>

    <MobileCardList
      v-show="viewMode === 'list'"
      :loading="currentLoading"
      :empty="currentEmpty"
      empty-text="暂无资金流向数据（请先完成日采）"
      :error="currentError"
      :page="page"
      :page-size="PAGE_SIZE"
      :total="currentListTotal"
      @retry="loadCurrent"
      @page-change="(next) => (page = next)"
    >
      <template v-if="target !== 'stock'">
        <button
          v-for="(row, idx) in pagedBoardRows"
          :key="row.board_code"
          type="button"
          class="m-card m-ff-item-card"
          @click="openBoardSheet(row)"
        >
          <div class="m-ff-item-top">
            <div class="m-ff-item-title">
              <span class="m-ff-rank m-num">#{{ (page - 1) * PAGE_SIZE + idx + 1 }}</span>
              <span class="m-ff-name">{{ row.board_name || row.board_code }}</span>
              <span class="m-ff-code m-code">{{ row.board_code }}</span>
            </div>
            <span class="m-ff-net m-num" :class="netClass(row.main_net_inflow)">
              {{ formatYi(row.main_net_inflow) }} 亿
            </span>
          </div>
          <div class="m-ff-item-sub">
            <span class="m-num" :class="netClass(row.change_percent)">
              涨跌 {{ formatPct(row.change_percent) }}
            </span>
            <span v-if="row.days_count != null" class="m-muted m-num">
              覆盖 {{ row.days_count }} 日
            </span>
          </div>
        </button>
      </template>

      <template v-else>
        <button
          v-for="(row, idx) in pagedStockRows"
          :key="row.code"
          type="button"
          class="m-card m-ff-item-card"
          @click="openStockSheet(row)"
        >
          <div class="m-ff-item-top">
            <div class="m-ff-item-title">
              <span class="m-ff-rank m-num">#{{ (page - 1) * PAGE_SIZE + idx + 1 }}</span>
              <span class="m-ff-name">{{ row.name || row.code }}</span>
              <span class="m-ff-code m-code">{{ row.code }}</span>
            </div>
            <span class="m-ff-net m-num" :class="netClass(row.net_amount)">
              {{ formatYi(row.net_amount) }} 亿
            </span>
          </div>
          <div class="m-ff-item-sub">
            <span class="m-muted m-num">流入 {{ formatYi(row.inflow_amount) }} 亿</span>
            <span class="m-muted m-num">流出 {{ formatYi(row.outflow_amount) }} 亿</span>
          </div>
        </button>
      </template>
    </MobileCardList>

    <MobileBottomSheet
      :model-value="constituentsVisible"
      :title="constituentsTitle"
      full-height
      @update:model-value="handleConstituentsClosed"
    >
      <div class="m-ff-sheet-head">
        <p v-if="constituentsMetaText" class="m-ff-sheet-meta">{{ constituentsMetaText }}</p>
        <a
          v-if="currentConstituentsBoardUrl"
          :href="currentConstituentsBoardUrl"
          target="_blank"
          rel="noopener noreferrer"
          class="m-ff-ext-link"
        >
          板块详情 ↗
        </a>
      </div>

      <MobileCardList
        :loading="constituentsLoading"
        :empty="constituentsEmpty"
        :empty-text="constituentsEmptyMsg || '暂无成分股资金流'"
        :error="constituentsError"
        @retry="retryConstituents"
      >
        <a
          v-for="(item, idx) in constituentsTableRows"
          :key="item.code"
          :href="stockDetailUrl(item.code, item.name)"
          target="_blank"
          rel="noopener noreferrer"
          class="m-card m-ff-item-card m-ff-item-link"
        >
          <div class="m-ff-item-top">
            <div class="m-ff-item-title">
              <span class="m-ff-rank m-num">#{{ idx + 1 }}</span>
              <span class="m-ff-name">{{ item.name || item.code }}</span>
              <span class="m-ff-code m-code">{{ item.code }}</span>
            </div>
            <span class="m-ff-net m-num" :class="netClass(item.net_amount)">
              {{ formatYi(item.net_amount) }} 亿
            </span>
          </div>
          <div class="m-ff-item-sub">
            <span class="m-num" :class="netClass(item.change_percent)">
              涨跌 {{ formatPct(item.change_percent) }}
            </span>
            <span class="m-muted m-num">
              入 {{ formatYi(item.inflow_amount) }} / 出 {{ formatYi(item.outflow_amount) }} 亿
            </span>
          </div>
        </a>
      </MobileCardList>
    </MobileBottomSheet>

    <MobileBottomSheet
      v-model="stockDetailVisible"
      :title="selectedStock ? `${selectedStock.name || selectedStock.code} (${selectedStock.code})` : '个股资金流'"
    >
      <div v-if="selectedStock" class="m-ff-stock-detail">
        <div class="m-ff-kv-grid">
          <div class="m-ff-kv">
            <span class="m-ff-kv-label">{{ stockFlowPeriodLabel }}净流入</span>
            <span class="m-ff-kv-val m-num" :class="netClass(selectedStock.net_amount)">
              {{ formatYi(selectedStock.net_amount) }} 亿
            </span>
          </div>
          <div class="m-ff-kv">
            <span class="m-ff-kv-label">流入金额</span>
            <span class="m-ff-kv-val m-num">{{ formatYi(selectedStock.inflow_amount) }} 亿</span>
          </div>
          <div class="m-ff-kv">
            <span class="m-ff-kv-label">流出金额</span>
            <span class="m-ff-kv-val m-num">{{ formatYi(selectedStock.outflow_amount) }} 亿</span>
          </div>
          <div class="m-ff-kv">
            <span class="m-ff-kv-label">成交总额</span>
            <span class="m-ff-kv-val m-num">{{ formatYi(selectedStock.turnover_amount) }} 亿</span>
          </div>
        </div>
        <a
          :href="stockDetailUrl(selectedStock.code, selectedStock.name || '')"
          target="_blank"
          rel="noopener noreferrer"
          class="m-btn m-btn--primary m-ff-detail-cta"
        >
          查看行情详情 ↗
        </a>
      </div>
    </MobileBottomSheet>
  </section>
</template>

<style scoped>
.m-ff-tab {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-ff-controls {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
}

.m-ff-select {
  flex: 1 1 0;
  min-width: 0;
  min-height: 44px;
  padding: 0 8px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface);
  color: var(--m-ink);
  font-weight: 500;
}

.m-ff-select--period {
  flex: 0 0 68px;
}

.m-ff-view-toggle {
  flex: 0 0 auto;
  display: inline-flex;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-sm);
  overflow: hidden;
  background: var(--m-surface);
}

.m-ff-mode-btn {
  min-width: 52px;
  min-height: 42px;
  padding: 0 10px;
  border: none;
  background: transparent;
  color: var(--m-muted);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}

.m-ff-mode-btn.is-active {
  background: var(--m-brand);
  color: #ffffff;
  font-weight: 600;
}

.m-ff-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: var(--m-muted);
}

.m-ff-hint {
  flex-shrink: 0;
  color: var(--m-brand);
}

.m-ff-chart-card {
  padding: 8px 6px;
}

.m-ff-chart {
  width: 100%;
  height: 300px;
}

.m-ff-chart-state {
  height: 300px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 16px;
  text-align: center;
}

.m-ff-chart-sk {
  width: 100%;
  height: 100%;
}

.m-ff-state-msg {
  margin: 0;
  font-size: 13px;
}

.m-ff-chart-state.is-error .m-ff-state-msg {
  color: var(--m-rise);
}

.m-ff-item-card {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 6px;
  text-align: left;
  cursor: pointer;
}

.m-ff-item-link {
  text-decoration: none;
  color: inherit;
}

.m-ff-item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-ff-item-title {
  display: flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;
}

.m-ff-rank {
  font-size: 12px;
  color: var(--m-muted);
  flex-shrink: 0;
}

.m-ff-name {
  font-size: 14px;
  font-weight: 600;
  color: var(--m-ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-ff-code {
  font-size: 12px;
  color: var(--m-muted);
  flex-shrink: 0;
}

.m-ff-net {
  font-size: 14px;
  font-weight: 700;
  flex-shrink: 0;
}

.m-ff-item-sub {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
}

.is-rise {
  color: var(--m-rise);
}

.is-fall {
  color: var(--m-fall);
}

.m-ff-sheet-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}

.m-ff-sheet-meta {
  margin: 0;
  font-size: 12px;
  color: var(--m-muted);
}

.m-ff-ext-link {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  min-height: 36px;
  padding: 0 10px;
  border-radius: var(--m-radius-sm);
  background: var(--m-brand-soft);
  color: var(--m-brand);
  font-size: 12px;
  font-weight: 600;
  text-decoration: none;
}

.m-ff-stock-detail {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.m-ff-kv-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.m-ff-kv {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px;
  border-radius: var(--m-radius-sm);
  background: var(--m-surface-2);
}

.m-ff-kv-label {
  font-size: 12px;
  color: var(--m-muted);
}

.m-ff-kv-val {
  font-size: 16px;
  font-weight: 700;
}

.m-ff-detail-cta {
  width: 100%;
  text-decoration: none;
}
</style>
