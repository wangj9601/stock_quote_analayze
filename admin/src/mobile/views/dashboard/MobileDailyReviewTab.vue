<script setup lang="ts">
import { computed, inject, onMounted, ref } from 'vue'
import {
  collectZtPool,
  computeDailyReview,
  getDailyReview,
} from '@/services/marketReview.service'
import { netClass } from '@/composables/useFundFlowDashboard'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import MobileStatStrip, { type MobileStatItem } from '@/mobile/components/MobileStatStrip.vue'

function yesterday(): string {
  const d = new Date()
  d.setDate(d.getDate() - 1)
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${d.getFullYear()}-${m}-${day}`
}

const switchToDesktop = inject<(() => void) | undefined>('mobileSwitchToDesktop', undefined)

const tradeDate = ref(yesterday())
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const statusText = ref('')
const data = ref<any>(null)
const detailSheetOpen = ref(false)

function fmt(v: unknown, digits = 2): string {
  if (v == null || v === '') return '--'
  const n = Number(v)
  if (!Number.isFinite(n)) return String(v)
  return digits === 0 ? String(Math.round(n)) : n.toFixed(digits)
}

function pctRatio(v: unknown): string {
  if (v == null || v === '') return '--'
  const n = Number(v)
  if (!Number.isFinite(n)) return '--'
  return `${(n * 100).toFixed(1)}%`
}

function spreadPp(v: unknown): string {
  if (v == null || v === '') return '--'
  const n = Number(v)
  if (!Number.isFinite(n)) return '--'
  const pp = n * 100
  return `${pp > 0 ? '+' : ''}${pp.toFixed(1)}`
}

const kpiItems = computed<MobileStatItem[]>(() => {
  const d = data.value
  if (!d) return []
  const b = d.rules_json?.market_env?.breadth || {}
  const delta = d.rules_json?.market_env?.vol_delta_yi
  const deltaHint =
    delta != null && delta !== '' && Number.isFinite(Number(delta))
      ? `较昨日 ${Number(delta) > 0 ? '+' : ''}${fmt(delta, 0)} 亿`
      : undefined
  const fgi = d.rules_json?.market_env?.fgi
  const fgiVal =
    fgi && fgi.score != null ? `${fmt(fgi.score, 1)}${fgi.label ? ` ${fgi.label}` : ''}` : '--'

  return [
    {
      key: 'up-down',
      label: '上涨 / 下跌',
      value: `${b.up_count ?? '--'} / ${b.down_count ?? '--'}`,
      hint: b.up_ratio != null ? `上涨占比 ${pctRatio(b.up_ratio)}` : undefined,
      tone: 'neutral',
      clickable: false,
    },
    {
      key: 'limits',
      label: '涨停 / 跌停',
      value: `${fmt(d.limit_up_count, 0)} / ${b.limit_down_count ?? '--'}`,
      hint: d.height != null ? `最高 ${fmt(d.height, 0)} 板 · 连板 ${fmt(d.cb_count, 0)}` : undefined,
      tone: 'rise',
      clickable: false,
    },
    {
      key: 'vol',
      label: '成交额 (万亿)',
      value: fmt(d.vol_trillion),
      hint: deltaHint,
      tone: 'brand',
      clickable: false,
    },
    {
      key: 'trin',
      label: 'TRIN / 恐贪',
      value: `${fmt(b.trin)} · ${fgiVal}`,
      hint: d.rules_json?.tape?.label ? `盘面：${d.rules_json.tape.label}` : undefined,
      tone: 'neutral',
      clickable: false,
    },
  ]
})

const envSummary = computed(() => {
  const d = data.value
  if (!d) return ''
  const env = d.rules_json?.market_env || {}
  const b = env.breadth || {}
  let line = `成交额 ${fmt(env.vol_trillion ?? d.vol_trillion)} 万亿`
  if (env.vol_delta_yi != null && env.vol_delta_yi !== '') {
    const n = Number(env.vol_delta_yi)
    const verb = n > 0 ? '放量' : n < 0 ? '缩量' : '变化'
    line += `，较昨日${verb} ${fmt(Math.abs(n), 0)} 亿`
  }
  if (env.above_2t) line += '，站上 2 万亿'
  line += `。上涨 ${b.up_count ?? '--'}，下跌 ${b.down_count ?? '--'}，平盘 ${b.flat_count ?? '--'}；涨停 ${d.limit_up_count ?? '--'}，跌停 ${b.limit_down_count ?? '--'}。`
  if (b.up_ratio != null) line += `上涨占比 ${pctRatio(b.up_ratio)}。`
  return line
})

const mainSideText = computed(() => {
  const sec = data.value?.mainline_json?.sector || {}
  const main = sec.main
  if (!main?.board_name) return '当日主线不明确。'
  const sides = (sec.sidelines || []).map((s: any) => s?.board_name).filter(Boolean)
  const sideBit = sides.length ? `支线：${sides.join('、')}。` : ''
  return `当日主线：${main.board_name}（${fmt(main.change_percent)}%，净流入 ${fmt(main.net_inflow_yi ?? main.net_inflow)} 亿）。${sideBit}`
})

const indexRows = computed<any[]>(() => data.value?.rules_json?.market_env?.indexes || [])
const breadthSeries = computed<any[]>(() => data.value?.rules_json?.market_env?.breadth_series || [])
const gateRows = computed<any[]>(() => data.value?.hard_gates?.items || [])

async function load(): Promise<void> {
  if (!tradeDate.value) return
  loading.value = true
  error.value = ''
  try {
    const res = await getDailyReview(tradeDate.value)
    if (!res.success || !res.data) {
      data.value = null
      statusText.value = res.message || '该交易日暂无复盘快照'
      return
    }
    data.value = res.data
    if (res.fallback_used && res.resolved_trade_date) {
      tradeDate.value = res.resolved_trade_date
      statusText.value = `非交易日，已回退至 ${res.resolved_trade_date}`
    } else {
      statusText.value = `已加载 ${res.data.trade_date || tradeDate.value}`
    }
  } catch (e: unknown) {
    data.value = null
    error.value = e instanceof Error ? e.message : '加载每日复盘失败'
  } finally {
    loading.value = false
  }
}

async function recompute(): Promise<void> {
  if (!tradeDate.value || busy.value) return
  busy.value = true
  error.value = ''
  statusText.value = '正在重算…'
  try {
    const res = await computeDailyReview(tradeDate.value, true)
    if (!res.success || !res.data) {
      error.value = res.message || '重算失败'
      statusText.value = ''
      return
    }
    data.value = res.data
    statusText.value = `已重算 ${res.data.trade_date || tradeDate.value}`
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : '重算异常'
  } finally {
    busy.value = false
  }
}

async function handleCollectZt(): Promise<void> {
  if (!tradeDate.value || busy.value) return
  busy.value = true
  statusText.value = '正在补采涨停池…'
  try {
    const res = await collectZtPool(tradeDate.value)
    if (!res.success) {
      statusText.value = res.message || res.error || '补采涨停池失败'
      return
    }
    statusText.value = `涨停池已更新 (${res.written ?? 0} 条)`
  } catch (e: unknown) {
    statusText.value = e instanceof Error ? e.message : '补采异常'
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  void load()
})
</script>

<template>
  <section class="m-dr-tab">
    <div class="m-card m-dr-toolbar">
      <div class="m-dr-row">
        <input v-model="tradeDate" type="date" class="m-dr-date" aria-label="复盘交易日" />
        <button type="button" class="m-btn" :disabled="loading || busy" @click="load">加载</button>
        <button type="button" class="m-btn m-btn--primary" :disabled="loading || busy" @click="recompute">
          {{ busy ? '处理中' : '重算' }}
        </button>
      </div>
      <div class="m-dr-subbar">
        <span class="m-dr-status">{{ statusText || '每日市场复盘快照' }}</span>
        <button type="button" class="m-dr-link-btn" :disabled="busy" @click="handleCollectZt">
          补采涨停池
        </button>
      </div>
    </div>

    <div v-if="error" class="m-card m-dr-error" role="alert">
      <p class="m-dr-error-msg">{{ error }}</p>
      <button type="button" class="m-btn m-btn--primary" @click="load">重试</button>
    </div>

    <MobileStatStrip v-if="loading || data" :items="kpiItems" :loading="loading" :columns="2" />

    <div v-if="!loading && !error && !data" class="m-card m-dr-empty">
      <p class="m-muted">{{ statusText || '暂无该交易日复盘数据，可点击「重算」生成。' }}</p>
    </div>

    <template v-if="!loading && data">
      <div class="m-card m-dr-block">
        <div class="m-card-head">
          <h3 class="m-section-title">大盘环境与主线</h3>
          <span v-if="data.season" class="m-dr-badge">{{ data.season }}</span>
        </div>
        <p class="m-dr-para">{{ envSummary }}</p>
        <p class="m-dr-para">{{ mainSideText }}</p>
        <p v-if="data.rules_json?.summary" class="m-dr-para m-muted">
          趋势：{{ data.rules_json.summary }}
        </p>
      </div>

      <div v-if="indexRows.length" class="m-card m-dr-block">
        <div class="m-card-head">
          <h3 class="m-section-title">主要指数</h3>
        </div>
        <div class="m-dr-index-list">
          <div v-for="idx in indexRows" :key="idx.name" class="m-dr-index-row">
            <div class="m-dr-index-main">
              <span class="m-dr-index-name">{{ idx.name }}</span>
              <span v-if="idx.note" class="m-dr-index-note">{{ idx.note }}</span>
            </div>
            <div class="m-dr-index-vals m-num">
              <span>{{ fmt(idx.close) }}</span>
              <span class="m-dr-index-pct" :class="netClass(idx.pct_chg)">
                {{ Number(idx.pct_chg) > 0 ? '+' : '' }}{{ fmt(idx.pct_chg) }}%
              </span>
            </div>
          </div>
        </div>
      </div>

      <div class="m-card m-dr-block">
        <div class="m-card-head">
          <h3 class="m-section-title">宽广度与硬门槛</h3>
          <button
            type="button"
            class="m-dr-link-btn"
            @click="detailSheetOpen = true"
          >
            展开详情 ({{ breadthSeries.length }}日 / {{ data.hard_gates?.rate || '门槛' }})
          </button>
        </div>
        <div v-if="breadthSeries.length" class="m-dr-breadth-preview">
          <div v-for="b in breadthSeries.slice(0, 3)" :key="b.trade_date" class="m-dr-breadth-row m-num">
            <span>{{ b.trade_date }}</span>
            <span>涨占比 {{ pctRatio(b.up_ratio) }}</span>
            <span>TRIN {{ fmt(b.trin) }}</span>
          </div>
        </div>
        <p v-else class="m-muted m-dr-para">暂无宽广度序列（可重算生成）</p>
      </div>

      <button
        v-if="switchToDesktop"
        type="button"
        class="m-btn m-dr-desktop-btn"
        @click="switchToDesktop()"
      >
        前往桌面版编辑观点 / 导出 MD·PDF
      </button>
    </template>

    <MobileBottomSheet v-model="detailSheetOpen" title="宽广度序列与硬门槛" full-height>
      <div class="m-dr-sheet-sec">
        <h4 class="m-section-title">五项硬门槛 ({{ data?.hard_gates?.rate || '--' }})</h4>
        <div v-if="gateRows.length" class="m-dr-list">
          <div v-for="g in gateRows" :key="g.id" class="m-dr-sheet-row">
            <div>
              <div class="m-dr-row-title">{{ g.name }}</div>
              <div class="m-muted m-dr-row-sub">标准 {{ g.standard }} · 今日 {{ fmt(g.value) }}</div>
            </div>
            <span class="m-dr-pill" :class="g.passed ? 'is-pass' : 'is-fail'">
              {{ g.passed ? '达标' : '未达标' }}
            </span>
          </div>
        </div>
        <p v-else class="m-muted m-dr-para">暂无硬门槛记录</p>
      </div>

      <div class="m-dr-sheet-sec">
        <h4 class="m-section-title">宽广度 / 阿姆士序列</h4>
        <div v-if="breadthSeries.length" class="m-dr-list">
          <div v-for="row in breadthSeries" :key="row.trade_date" class="m-dr-sheet-row m-num">
            <div>
              <div class="m-dr-row-title">{{ row.trade_date }}</div>
              <div class="m-muted m-dr-row-sub">
                涨 {{ row.up_count ?? '--' }} / 跌 {{ row.down_count ?? '--' }} · 额价差 {{ spreadPp(row.amount_spread) }}
              </div>
            </div>
            <div class="m-dr-sheet-right">
              <div>占比 {{ pctRatio(row.up_ratio) }}</div>
              <div class="m-muted">TRIN {{ fmt(row.trin) }}</div>
            </div>
          </div>
        </div>
        <p v-else class="m-muted m-dr-para">暂无序列数据</p>
      </div>
    </MobileBottomSheet>
  </section>
</template>

<style scoped>
.m-dr-tab,
.m-dr-toolbar,
.m-dr-block,
.m-dr-list,
.m-dr-index-list,
.m-dr-breadth-preview {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-dr-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.m-dr-date {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 44px;
  padding: 0 10px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
  color: var(--m-ink);
}

.m-dr-subbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
}

.m-dr-status {
  color: var(--m-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-dr-link-btn {
  flex-shrink: 0;
  min-height: 36px;
  padding: 0 8px;
  border: none;
  background: transparent;
  color: var(--m-brand);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.m-dr-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  border-color: var(--m-rise);
  background: var(--m-rise-soft);
}

.m-dr-error-msg {
  margin: 0;
  font-size: 13px;
  color: var(--m-rise);
}

.m-dr-empty {
  text-align: center;
  padding: 20px 12px;
}

.m-dr-empty p,
.m-dr-para {
  margin: 0;
  font-size: 13px;
  line-height: 1.55;
}

.m-dr-badge {
  padding: 2px 8px;
  border-radius: var(--m-radius-pill);
  background: var(--m-brand-soft);
  color: var(--m-brand);
  font-size: 12px;
  font-weight: 600;
}

.m-dr-index-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--m-divider);
}

.m-dr-index-row:first-child {
  padding-top: 0;
  border-top: none;
}

.m-dr-index-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.m-dr-index-name {
  font-size: 13px;
  font-weight: 600;
}

.m-dr-index-note {
  font-size: 11px;
  color: var(--m-muted);
}

.m-dr-index-vals {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: 13px;
  flex-shrink: 0;
}

.m-dr-index-pct {
  font-weight: 700;
}

.is-rise {
  color: var(--m-rise);
}

.is-fall {
  color: var(--m-fall);
}

.m-dr-breadth-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  padding: 6px 8px;
  border-radius: var(--m-radius-sm);
  background: var(--m-surface-2);
}

.m-dr-desktop-btn {
  width: 100%;
  font-size: 13px;
  color: var(--m-brand);
}

.m-dr-sheet-sec {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 16px;
}

.m-dr-sheet-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-divider);
  background: var(--m-surface);
}

.m-dr-row-title {
  font-size: 13px;
  font-weight: 600;
}

.m-dr-row-sub {
  font-size: 12px;
  margin-top: 2px;
}

.m-dr-sheet-right {
  text-align: right;
  font-size: 12px;
  flex-shrink: 0;
}

.m-dr-pill {
  padding: 2px 8px;
  border-radius: var(--m-radius-pill);
  font-size: 11px;
  font-weight: 600;
  flex-shrink: 0;
}

.m-dr-pill.is-pass {
  background: var(--m-fall-soft);
  color: var(--m-fall);
}

.m-dr-pill.is-fail {
  background: var(--m-rise-soft);
  color: var(--m-rise);
}
</style>
