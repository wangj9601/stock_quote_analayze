<script setup lang="ts">
import { computed, inject, onMounted, ref, watch } from 'vue'
import { computePeriodReview, getPeriodReview } from '@/services/marketReview.service'
import { netClass } from '@/composables/useFundFlowDashboard'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'

function yesterday(): string {
  const d = new Date()
  d.setDate(d.getDate() - 1)
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${d.getFullYear()}-${m}-${day}`
}

const switchToDesktop = inject<(() => void) | undefined>('mobileSwitchToDesktop', undefined)

const periodType = ref<'week' | 'month'>('week')
const anchor = ref(yesterday())
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const statusText = ref('')
const data = ref<any>(null)
const seriesSheetOpen = ref(false)

const breadthSeries = computed<any[]>(() => data.value?.breadth?.series || [])

function fmt(v: unknown, digits = 2): string {
  if (v == null || v === '') return '--'
  const n = Number(v)
  if (!Number.isFinite(n)) return String(v)
  return digits === 0 ? String(Math.round(n)) : n.toFixed(digits)
}

function pctRatio(v: unknown): string {
  if (v == null || v === '') return '--'
  const n = Number(v)
  return Number.isFinite(n) ? `${(n * 100).toFixed(1)}%` : '--'
}

function spreadPp(v: unknown): string {
  if (v == null || v === '') return '--'
  const n = Number(v)
  if (!Number.isFinite(n)) return '--'
  const pp = n * 100
  return `${pp > 0 ? '+' : ''}${pp.toFixed(1)}`
}

function deltaSummary(pair: any, unit: string): string {
  if (!pair || (pair.from == null && pair.to == null)) return '--'
  const fromStr = fmt(pair.from, 0)
  const toStr = fmt(pair.to, 0)
  if (pair.from == null || pair.to == null) return `${fromStr} → ${toStr}`
  const diff = Math.round(Number(pair.to) - Number(pair.from))
  return `${fromStr} → ${toStr} (${diff > 0 ? '+' : ''}${diff}${unit})`
}

async function load(): Promise<void> {
  if (!anchor.value) return
  loading.value = true
  error.value = ''
  try {
    const res = await getPeriodReview(periodType.value, anchor.value)
    if (!res.success || !res.data) {
      data.value = null
      statusText.value = res.message || '暂无区间复盘快照'
      return
    }
    data.value = res.data
    statusText.value = `已加载 ${res.data.period_key || ''}`
  } catch (e: unknown) {
    data.value = null
    error.value = e instanceof Error ? e.message : '加载区间复盘失败'
  } finally {
    loading.value = false
  }
}

async function recompute(): Promise<void> {
  if (!anchor.value || busy.value) return
  busy.value = true
  error.value = ''
  statusText.value = '正在汇总…'
  try {
    const res = await computePeriodReview(periodType.value, anchor.value)
    if (!res.success || !res.data) {
      error.value = res.message || '重算失败'
      statusText.value = ''
      return
    }
    data.value = res.data
    statusText.value = `已重算 ${res.data.period_key || ''}`
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : '重算异常'
  } finally {
    busy.value = false
  }
}

watch(periodType, () => {
  void load()
})

onMounted(() => {
  void load()
})
</script>

<template>
  <section class="m-pr-tab">
    <div class="m-card m-pr-toolbar">
      <div class="m-pr-row">
        <div class="m-pr-toggle" role="group" aria-label="复盘周期">
          <button
            type="button"
            class="m-pr-mode-btn"
            :class="{ 'is-active': periodType === 'week' }"
            @click="periodType = 'week'"
          >
            每周
          </button>
          <button
            type="button"
            class="m-pr-mode-btn"
            :class="{ 'is-active': periodType === 'month' }"
            @click="periodType = 'month'"
          >
            每月
          </button>
        </div>
        <input v-model="anchor" type="date" class="m-pr-date" aria-label="区间内日期" />
      </div>
      <div class="m-pr-actions">
        <span class="m-pr-status">{{ statusText || '按自然周/月汇总日复盘' }}</span>
        <div class="m-pr-btns">
          <button type="button" class="m-btn" :disabled="loading || busy" @click="load">加载</button>
          <button type="button" class="m-btn m-btn--primary" :disabled="loading || busy" @click="recompute">
            {{ busy ? '汇总中' : '重算' }}
          </button>
        </div>
      </div>
    </div>

    <div v-if="error" class="m-card m-pr-error" role="alert">
      <p class="m-pr-error-msg">{{ error }}</p>
      <button type="button" class="m-btn m-btn--primary" @click="load">重试</button>
    </div>

    <div v-else-if="loading" class="m-card m-pr-sk-card">
      <div class="m-skeleton m-pr-sk-line" />
      <div class="m-skeleton m-pr-sk-line is-short" />
    </div>

    <div v-else-if="!data" class="m-card m-pr-empty">
      <p class="m-muted">{{ statusText || '暂无该区间复盘快照，可先完成日复盘后点击「重算」。' }}</p>
    </div>

    <template v-else>
      <div class="m-card m-pr-block">
        <div class="m-card-head">
          <h3 class="m-section-title">大盘成交与区间概况</h3>
          <span v-if="data.period_key" class="m-pr-badge m-num">{{ data.period_key }}</span>
        </div>
        <p v-if="data.note" class="m-pr-para">{{ data.note }}</p>
        <div class="m-pr-vol-grid">
          <div class="m-pr-kv">
            <span class="m-pr-kv-label">本期日均成交</span>
            <span class="m-pr-kv-val m-num">{{ fmt(data.vol_avg) }} 万亿</span>
          </div>
          <div class="m-pr-kv">
            <span class="m-pr-kv-label">上期日均成交</span>
            <span class="m-pr-kv-val m-num">{{ fmt(data.prev_vol_avg) }} 万亿</span>
          </div>
        </div>
      </div>

      <div v-if="(data.indexes || []).length" class="m-card m-pr-block">
        <div class="m-card-head">
          <h3 class="m-section-title">指数区间涨跌</h3>
        </div>
        <div v-for="idx in data.indexes" :key="idx.name" class="m-pr-idx-row">
          <div>
            <div class="m-pr-idx-name">{{ idx.name }}</div>
            <div class="m-muted m-pr-idx-sub m-num">
              {{ fmt(idx.start_close) }} → {{ fmt(idx.end_close) }}
            </div>
          </div>
          <span class="m-pr-idx-pct m-num" :class="netClass(idx.period_pct)">
            {{ Number(idx.period_pct) > 0 ? '+' : '' }}{{ fmt(idx.period_pct) }}%
          </span>
        </div>
      </div>

      <div class="m-card m-pr-block">
        <div class="m-card-head">
          <h3 class="m-section-title">宽广度与 TRIN 摘要</h3>
          <button
            v-if="breadthSeries.length"
            type="button"
            class="m-pr-link-btn"
            @click="seriesSheetOpen = true"
          >
            明细 ({{ breadthSeries.length }}日)
          </button>
        </div>
        <template v-if="breadthSeries.length">
          <p class="m-pr-para">
            日均上涨占比 {{ pctRatio(data.breadth?.avg_up_ratio) }}，普涨
            {{ data.breadth?.broad_up_days || 0 }} 天 / 分歧
            {{ data.breadth?.mixed_days || 0 }} 天 / 普跌
            {{ data.breadth?.broad_down_days || 0 }} 天。
          </p>
          <p class="m-pr-para">
            日均额价差 {{ spreadPp(data.breadth?.avg_amount_spread) }} 个百分点，日均 TRIN
            {{ fmt(data.breadth?.avg_trin) }}，区间合成 TRIN {{ fmt(data.breadth?.period_trin) }}。
          </p>
        </template>
        <p v-else class="m-muted m-pr-para">区间内暂无宽广度数据，请先完成日复盘后重算。</p>
      </div>

      <div class="m-card m-pr-block">
        <div class="m-card-head">
          <h3 class="m-section-title">趋势路径与主线持续性</h3>
          <span v-if="data.end_season" class="m-pr-badge">{{ data.end_season }}</span>
        </div>
        <p class="m-pr-para m-num">
          高度 {{ deltaSummary(data.delta?.height, '板') }} · 连板 {{ deltaSummary(data.delta?.cb_count, '家') }}
        </p>
        <p v-if="data.industry_confirm?.summary" class="m-pr-para m-muted">
          {{ data.industry_confirm.summary }}
        </p>
        <div v-if="(data.mainlines || []).length" class="m-pr-tags">
          <span v-for="m in data.mainlines.slice(0, 8)" :key="m.board_name" class="m-pr-tag">
            {{ m.board_name }} ({{ m.hit_days }}日)
          </span>
        </div>
      </div>

      <button
        v-if="switchToDesktop"
        type="button"
        class="m-btn m-pr-desktop-btn"
        @click="switchToDesktop()"
      >
        前往桌面版查看全部选股表与导出
      </button>
    </template>

    <MobileBottomSheet v-model="seriesSheetOpen" title="区间宽广度逐日明细" full-height>
      <div class="m-pr-sheet-list">
        <div v-for="row in breadthSeries" :key="row.trade_date" class="m-pr-sheet-row m-num">
          <div>
            <div class="m-pr-idx-name">{{ row.trade_date }} · {{ row.breadth_label || '--' }}</div>
            <div class="m-muted m-pr-idx-sub">
              涨 {{ row.up_count ?? '--' }} / 跌 {{ row.down_count ?? '--' }} · 额价差 {{ spreadPp(row.amount_spread) }}
            </div>
          </div>
          <div class="m-pr-sheet-right">
            <div>占比 {{ pctRatio(row.up_ratio) }}</div>
            <div class="m-muted">TRIN {{ fmt(row.trin) }}</div>
          </div>
        </div>
      </div>
    </MobileBottomSheet>
  </section>
</template>

<style scoped>
.m-pr-tab,
.m-pr-toolbar,
.m-pr-block,
.m-pr-sheet-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-pr-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.m-pr-toggle {
  flex-shrink: 0;
  display: inline-flex;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-sm);
  overflow: hidden;
  background: var(--m-surface-2);
}

.m-pr-mode-btn {
  min-width: 56px;
  min-height: 42px;
  padding: 0 10px;
  border: none;
  background: transparent;
  color: var(--m-muted);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}

.m-pr-mode-btn.is-active {
  background: var(--m-brand);
  color: #ffffff;
  font-weight: 600;
}

.m-pr-date {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 44px;
  padding: 0 10px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
  color: var(--m-ink);
}

.m-pr-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-pr-status {
  font-size: 12px;
  color: var(--m-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-pr-btns {
  display: flex;
  gap: 6px;
  flex-shrink: 0;
}

.m-pr-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  border-color: var(--m-rise);
  background: var(--m-rise-soft);
}

.m-pr-error-msg {
  margin: 0;
  font-size: 13px;
  color: var(--m-rise);
}

.m-pr-sk-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 16px;
}

.m-pr-sk-line {
  height: 16px;
  width: 80%;
}

.m-pr-sk-line.is-short {
  width: 50%;
}

.m-pr-empty {
  text-align: center;
  padding: 20px 12px;
}

.m-pr-empty p,
.m-pr-para {
  margin: 0;
  font-size: 13px;
  line-height: 1.55;
}

.m-pr-badge {
  padding: 2px 8px;
  border-radius: var(--m-radius-pill);
  background: var(--m-brand-soft);
  color: var(--m-brand);
  font-size: 12px;
  font-weight: 600;
}

.m-pr-vol-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.m-pr-kv {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border-radius: var(--m-radius-sm);
  background: var(--m-surface-2);
}

.m-pr-kv-label {
  font-size: 11px;
  color: var(--m-muted);
}

.m-pr-kv-val {
  font-size: 16px;
  font-weight: 700;
}

.m-pr-idx-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--m-divider);
}

.m-pr-idx-row:first-of-type {
  padding-top: 0;
  border-top: none;
}

.m-pr-idx-name {
  font-size: 13px;
  font-weight: 600;
}

.m-pr-idx-sub {
  font-size: 12px;
  margin-top: 2px;
}

.m-pr-idx-pct {
  font-size: 14px;
  font-weight: 700;
  flex-shrink: 0;
}

.is-rise {
  color: var(--m-rise);
}

.is-fall {
  color: var(--m-fall);
}

.m-pr-link-btn {
  border: none;
  background: transparent;
  color: var(--m-brand);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.m-pr-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.m-pr-tag {
  padding: 3px 8px;
  border-radius: var(--m-radius-pill);
  background: var(--m-surface-2);
  border: 1px solid var(--m-divider);
  font-size: 12px;
}

.m-pr-desktop-btn {
  width: 100%;
  font-size: 13px;
  color: var(--m-brand);
}

.m-pr-sheet-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-divider);
}

.m-pr-sheet-right {
  text-align: right;
  font-size: 12px;
  flex-shrink: 0;
}
</style>
