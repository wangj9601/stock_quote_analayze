<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import MobileCardList from '@/mobile/components/MobileCardList.vue'
import './strategy-mobile.css'
import { screeningGet } from '@/services/screeningPublicApi'
import { stockDetailUrl, stockHistoryUrl } from '@/utils/publicStockLinks'

export type SimpleStrategyKind = 'cyb' | 'oneYang'

const props = defineProps<{ strategy: SimpleStrategyKind }>()

const PAGE_SIZE = 20
const MA_OPTIONS = ['5', '10', '20', '30', '60', '120']

const loading = ref(false)
const errorMsg = ref('')
const hasQueried = ref(false)
const rows = ref<Record<string, unknown>[]>([])
const searchDate = ref('')
const page = ref(1)
const filterSheetOpen = ref(false)
const detailSheetOpen = ref(false)
const activeRow = ref<Record<string, unknown> | null>(null)

const oneYangParams = reactive({
  min_increase_percent: 3.0,
  min_body_ratio: 0.7,
  min_cross_lines: 3,
  min_volume_ratio: 2.0,
  min_turnover_rate: 3.0,
  max_turnover_rate: 10.0,
  recent_days: 1,
  ma_periods: ['5', '10', '20', '30', '60', '120'] as string[],
})

function resetOneYangDefaults(): void {
  oneYangParams.min_increase_percent = 3.0
  oneYangParams.min_body_ratio = 0.7
  oneYangParams.min_cross_lines = 3
  oneYangParams.min_volume_ratio = 2.0
  oneYangParams.min_turnover_rate = 3.0
  oneYangParams.max_turnover_rate = 10.0
  oneYangParams.recent_days = 1
  oneYangParams.ma_periods = ['5', '10', '20', '30', '60', '120']
}

watch(
  () => props.strategy,
  () => {
    rows.value = []
    errorMsg.value = ''
    searchDate.value = ''
    hasQueried.value = false
    page.value = 1
  }
)

const fetchPath = computed(() => {
  if (props.strategy === 'cyb') return 'cyb-midline-strategy?months=4'
  const q = new URLSearchParams({
    min_increase_percent: String(oneYangParams.min_increase_percent),
    min_body_ratio: String(oneYangParams.min_body_ratio),
    min_cross_lines: String(oneYangParams.min_cross_lines),
    min_volume_ratio: String(oneYangParams.min_volume_ratio),
    min_turnover_rate: String(oneYangParams.min_turnover_rate),
    max_turnover_rate: String(oneYangParams.max_turnover_rate),
    recent_days: String(oneYangParams.recent_days),
    ma_periods: oneYangParams.ma_periods.join(','),
  })
  return `one-yang-three-lines?${q.toString()}`
})

const pagedRows = computed(() => rows.value.slice((page.value - 1) * PAGE_SIZE, page.value * PAGE_SIZE))

const rowCode = (r: Record<string, unknown>) => String(r.symbol || r.code || '')
const rowName = (r: Record<string, unknown>) => String(r.name || '—')
const fmtPrice = (v: unknown) => (v != null && Number.isFinite(Number(v)) ? Number(v).toFixed(2) : '—')
const fmtPct = (v: unknown) => {
  if (v == null || !Number.isFinite(Number(v))) return '—'
  const n = Number(v)
  return `${n > 0 ? '+' : ''}${n.toFixed(2)}%`
}
const pctTone = (v: unknown) => (v == null ? '' : Number(v) > 0 ? 'm-tone-rise' : Number(v) < 0 ? 'm-tone-fall' : '')
const riskWarningsList = (r: Record<string, unknown>) =>
  Array.isArray(r.risk_warnings) ? r.risk_warnings.map((x) => String(x)) : []

async function runQuery(): Promise<void> {
  filterSheetOpen.value = false
  loading.value = true
  errorMsg.value = ''
  hasQueried.value = true
  page.value = 1
  try {
    const res = await screeningGet(fetchPath.value)
    if (!res.success || !Array.isArray(res.data)) throw new Error(res.message || '无数据')
    rows.value = res.data as Record<string, unknown>[]
    searchDate.value = res.search_date || ''
  } catch (e: unknown) {
    const msg = e instanceof Error ? e.message : String(e)
    errorMsg.value = msg
    rows.value = []
    ElMessage.error(msg)
  } finally {
    loading.value = false
  }
}

function toggleMaPeriod(period: string): void {
  const idx = oneYangParams.ma_periods.indexOf(period)
  if (idx >= 0) {
    if (oneYangParams.ma_periods.length > 1) oneYangParams.ma_periods.splice(idx, 1)
  } else {
    oneYangParams.ma_periods.push(period)
  }
}
</script>

<template>
  <div class="m-simple-pane">
    <div class="m-simple-toolbar">
      <button type="button" class="m-btn" @click="filterSheetOpen = true">
        {{ strategy === 'oneYang' ? '筛选参数' : '策略说明' }}
      </button>
      <button type="button" class="m-btn m-btn--primary" :disabled="loading" @click="runQuery">
        {{ loading ? '查询中…' : '执行查询' }}
      </button>
    </div>

    <div v-if="hasQueried && !loading && !errorMsg" class="m-simple-meta">
      <span>共 <strong class="m-num">{{ rows.length }}</strong> 只结果</span>
      <span v-if="searchDate" class="m-muted m-num">筛选日 {{ searchDate }}</span>
    </div>

    <div v-if="!hasQueried" class="m-card m-simple-hint">
      <p v-if="strategy === 'cyb'">创业板（3 开头，排除 ST）最近 4 个月中线突破筛选。点击「执行查询」加载结果。</p>
      <p v-else>一阳穿三线策略选股。可点击「筛选参数」调整条件，再点击「执行查询」。</p>
    </div>

    <MobileCardList
      v-else
      :loading="loading"
      :error="errorMsg"
      :empty="!rows.length"
      empty-text="暂无符合条件的股票"
      :page="page"
      :page-size="PAGE_SIZE"
      :total="rows.length"
      @retry="runQuery"
      @page-change="(p) => (page = p)"
    >
      <button
        v-for="(row, idx) in pagedRows"
        :key="`${rowCode(row)}-${idx}`"
        type="button"
        class="m-card m-strat-card"
        @click="activeRow = row; detailSheetOpen = true"
      >
        <div class="m-strat-card-head">
          <div class="m-strat-card-id">
            <span class="m-strat-card-name">{{ rowName(row) }}</span>
            <span class="m-strat-card-code m-code">{{ rowCode(row) }}</span>
          </div>
          <div class="m-stock-price-wrap m-num">
            <span class="m-stock-price">{{ fmtPrice(row.current_price) }}</span>
            <span
              v-if="row.current_change_percent != null"
              class="m-stock-pct"
              :class="pctTone(row.current_change_percent)"
            >
              {{ fmtPct(row.current_change_percent) }}
            </span>
          </div>
        </div>
        <div class="m-stock-tags">
          <template v-if="strategy === 'cyb'">
            <span v-if="row.limit_up_date" class="m-tag m-num">涨停 {{ row.limit_up_date }}</span>
            <span v-if="row.breakthrough_date" class="m-tag m-tag--brand m-num">突破 {{ row.breakthrough_date }}</span>
          </template>
          <template v-else>
            <span v-if="row.signal_score != null" class="m-tag m-tag--brand m-num">评分 {{ row.signal_score }}</span>
            <span v-if="row.signal_date" class="m-tag m-num">{{ row.signal_date }}</span>
            <span v-if="row.position_type" class="m-tag">{{ row.position_type }}</span>
            <span v-if="row.crossed_lines" class="m-tag">均线 {{ row.crossed_lines }}</span>
          </template>
        </div>
      </button>
    </MobileCardList>

    <MobileBottomSheet
      v-model="filterSheetOpen"
      :title="strategy === 'oneYang' ? '一阳穿三线 · 筛选参数' : '创业板中线 · 策略说明'"
    >
      <ul v-if="strategy === 'cyb'" class="m-bullets">
        <li>股票范围：创业板（代码以 3 开头），排除 ST</li>
        <li>时间范围：最近约 4 个月</li>
        <li>接口：GET /api/screening/cyb-midline-strategy?months=4</li>
      </ul>
      <div v-else class="m-strat-form">
        <div class="m-strat-field-row">
          <label class="m-strat-field">
            <span>最小涨幅 (%)</span>
            <input v-model.number="oneYangParams.min_increase_percent" type="number" step="0.1" class="m-strat-input" />
          </label>
          <label class="m-strat-field">
            <span>最小实体占比</span>
            <input v-model.number="oneYangParams.min_body_ratio" type="number" step="0.05" class="m-strat-input" />
          </label>
          <label class="m-strat-field">
            <span>最少穿越均线数</span>
            <input v-model.number="oneYangParams.min_cross_lines" type="number" step="1" class="m-strat-input" />
          </label>
          <label class="m-strat-field">
            <span>最小成交量倍数</span>
            <input v-model.number="oneYangParams.min_volume_ratio" type="number" step="0.1" class="m-strat-input" />
          </label>
          <label class="m-strat-field">
            <span>换手率下限 (%)</span>
            <input v-model.number="oneYangParams.min_turnover_rate" type="number" step="0.5" class="m-strat-input" />
          </label>
          <label class="m-strat-field">
            <span>换手率上限 (%)</span>
            <input v-model.number="oneYangParams.max_turnover_rate" type="number" step="0.5" class="m-strat-input" />
          </label>
        </div>
        <label class="m-strat-field">
          <span>检查最近 N 个交易日</span>
          <input v-model.number="oneYangParams.recent_days" type="number" min="1" max="10" class="m-strat-input" />
        </label>
        <div class="m-strat-field">
          <span>均线周期（穿越判定）</span>
          <div class="m-ma-grid">
            <button
              v-for="p in MA_OPTIONS"
              :key="p"
              type="button"
              class="m-ma-pill"
              :class="{ 'is-active': oneYangParams.ma_periods.includes(p) }"
              @click="toggleMaPeriod(p)"
            >
              MA{{ p }}
            </button>
          </div>
        </div>
      </div>
      <template #footer>
        <div v-if="strategy === 'oneYang'" class="m-strat-sheet-footer">
          <button type="button" class="m-btn" @click="resetOneYangDefaults">重置默认</button>
          <button type="button" class="m-btn m-btn--primary" @click="runQuery">应用并查询</button>
        </div>
        <button v-else type="button" class="m-btn m-btn--primary m-full" @click="runQuery">立即查询</button>
      </template>
    </MobileBottomSheet>

    <MobileBottomSheet
      v-model="detailSheetOpen"
      :title="activeRow ? `${rowName(activeRow)} ${rowCode(activeRow)}` : '股票详情'"
    >
      <dl v-if="activeRow" class="m-strat-dl">
        <dt>当前价格</dt><dd class="m-num">{{ fmtPrice(activeRow.current_price) }}</dd>
        <template v-if="activeRow.current_change_percent != null">
          <dt>涨跌幅</dt>
          <dd class="m-num" :class="pctTone(activeRow.current_change_percent)">{{ fmtPct(activeRow.current_change_percent) }}</dd>
        </template>
        <template v-if="strategy === 'cyb'">
          <dt>涨停日期</dt><dd class="m-num">{{ activeRow.limit_up_date || '—' }}</dd>
          <dt>涨停价格</dt><dd class="m-num">{{ fmtPrice(activeRow.limit_up_price) }}</dd>
          <dt>突破日期</dt><dd class="m-num">{{ activeRow.breakthrough_date || '—' }}</dd>
          <dt>突破价格</dt><dd class="m-num">{{ fmtPrice(activeRow.breakthrough_price) }}</dd>
          <dt>MA5 / 10 / 20</dt>
          <dd class="m-num">{{ fmtPrice(activeRow.ma5) }} / {{ fmtPrice(activeRow.ma10) }} / {{ fmtPrice(activeRow.ma20) }}</dd>
        </template>
        <template v-else>
          <dt>信号日</dt><dd class="m-num">{{ activeRow.signal_date || '—' }}</dd>
          <dt>评分</dt><dd class="m-num">{{ activeRow.signal_score ?? '—' }}</dd>
          <dt>穿越均线</dt><dd>{{ activeRow.crossed_lines || '—' }}</dd>
          <dt>量比 / 换手</dt><dd class="m-num">{{ fmtPrice(activeRow.volume_ratio) }} / {{ fmtPct(activeRow.turnover_rate) }}</dd>
          <dt>位置 / 回撤</dt><dd class="m-num">{{ activeRow.position_type || '—' }} / {{ fmtPct(activeRow.retracement) }}</dd>
          <dt>BIAS30</dt><dd class="m-num">{{ fmtPct(activeRow.bias30) }}</dd>
          <dt>风险提示</dt><dd>{{ riskWarningsList(activeRow).join('；') || '—' }}</dd>
        </template>
      </dl>
      <template #footer>
        <div v-if="activeRow" class="m-strat-sheet-footer">
          <a class="m-btn m-strat-link" :href="stockHistoryUrl(rowCode(activeRow))" target="_blank" rel="noopener">历史信号</a>
          <a class="m-btn m-btn--primary m-strat-link" :href="stockDetailUrl(rowCode(activeRow), rowName(activeRow))" target="_blank" rel="noopener">个股详情</a>
        </div>
      </template>
    </MobileBottomSheet>
  </div>
</template>

<style scoped>
.m-simple-pane { display: flex; flex-direction: column; gap: 10px; }
.m-simple-toolbar { display: grid; grid-template-columns: 1fr 1.4fr; gap: 8px; }
.m-simple-meta { display: flex; justify-content: space-between; align-items: center; font-size: 13px; }
.m-simple-hint p { margin: 0; font-size: 13px; line-height: 1.5; color: var(--m-muted); }
.m-stock-price-wrap { display: flex; align-items: baseline; gap: 6px; flex-shrink: 0; }
.m-stock-price { font-size: 15px; font-weight: 600; }
.m-stock-pct { font-size: 13px; font-weight: 600; }
.m-stock-tags { display: flex; flex-wrap: wrap; gap: 6px; }
.m-tag { padding: 2px 8px; border-radius: var(--m-radius-pill); background: var(--m-surface-2); color: var(--m-muted); font-size: 12px; }
.m-tag--brand { background: var(--m-brand-soft); color: var(--m-brand); font-weight: 600; }
.m-bullets { margin: 0; padding-left: 18px; font-size: 14px; line-height: 1.65; }
.m-ma-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; }
.m-ma-pill { min-height: 44px; border: 1px solid var(--m-border); border-radius: var(--m-radius-sm); background: var(--m-surface); color: var(--m-ink); font-size: 13px; font-weight: 500; cursor: pointer; }
.m-ma-pill.is-active { background: var(--m-brand); border-color: var(--m-brand); color: #fff; }
.m-full { width: 100%; }
</style>
