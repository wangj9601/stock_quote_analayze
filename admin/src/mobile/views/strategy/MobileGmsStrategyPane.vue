<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import MobileCardList from '@/mobile/components/MobileCardList.vue'
import MobileGmsParamSheet, { type GmsOverrideField } from './MobileGmsParamSheet.vue'
import MobileGmsScoreSheet from './MobileGmsScoreSheet.vue'
import './strategy-mobile.css'
import {
  gmsApiService,
  type GMSStrategyConfig,
  type GmsStrategyScreeningResult,
} from '@/services/gmsApi'
import { configParamsToFlatForm } from '@/utils/gmsFlatFormParams'
import {
  gmsSignalStrength,
  mergeGmsScoreDetail,
  type GmsStockRow,
} from '@/utils/gmsScreeningFormat'

const PREF_SESSION_KEY = 'adminGmsScreeningPrefs'
const GMS_PAGE_SIZE = 100

const SCOPE_LABELS: Record<string, string> = {
  cn: '全部A股',
  hk: '全部港股',
  etf: '全部ETF',
  watchlist: '我的自选',
  gms_watchlist: 'GMS观察股',
}

const BOARD_LABELS: Record<string, string> = {
  ALL: '全部A股',
  MAIN: '主板',
  CYB: '创业板',
  SZ_SME: '中小板',
  KCB: '科创板',
  BJ: '北证',
}

const scope = ref<'cn' | 'hk' | 'etf' | 'watchlist' | 'gms_watchlist'>('cn')
const cnBoardSegment = ref<'ALL' | 'MAIN' | 'CYB' | 'SZ_SME' | 'KCB' | 'BJ'>('ALL')
const gmsWatchlistMarket = ref<'all' | 'cn' | 'hk'>('all')
const watchlistUserId = ref<number | undefined>(undefined)
const watchlistUsers = ref<Array<{ user_id: number; username: string; watchlist_count: number }>>([])
const strategyConfigs = ref<GMSStrategyConfig[]>([])
const selectedConfigId = ref<number | undefined>(undefined)
const paramOverride = ref(false)

const gmsForm = reactive<Record<string, string | number | undefined>>({
  single_stock_code: '',
  start_date: '',
  observation_period: 20,
  ratio_d20_max: 0.015,
  volume_ratio_max: 0.8,
  left_buy_min_accumulation: 0,
  volume_ratio_min: 1.5,
  accumulation_fz_min: 1.5,
  balance_ratio_max: 0.01,
  watch_threshold: 60,
  alert_threshold: 90,
  overbought_ratio: 0.15,
  accumulation_s_threshold: 85,
  accumulation_a_threshold: 70,
  momentum_full_threshold: 90,
  momentum_batch_threshold: 80,
  instant_deviation_stable_days: 3,
  weight_acc_fz: 30,
  weight_acc_balance: 40,
  weight_acc_volume: 30,
  weight_mom_ratio_d1: 40,
  weight_mom_deviation: 30,
  weight_mom_volume: 30,
})

const overrideFields: GmsOverrideField[] = [
  { k: 'ratio_d20_max', label: '左侧 Δ/d₂₀ 上限', step: 0.005 },
  { k: 'volume_ratio_max', label: '左侧 量比上限', step: 0.1 },
  { k: 'left_buy_min_accumulation', label: '左侧 蓄势分下限', step: 1 },
  { k: 'volume_ratio_min', label: '右侧 量比下限', step: 0.1 },
  { k: 'accumulation_fz_min', label: '蓄势 F/Z 下限', step: 0.1 },
  { k: 'balance_ratio_max', label: '平衡 |Δ/d₂₀| 上限', step: 0.005 },
  { k: 'watch_threshold', label: '重点关注分数', step: 1 },
  { k: 'alert_threshold', label: '突变预警分数', step: 1 },
  { k: 'overbought_ratio', label: '乖离过大阈值', step: 0.01 },
  { k: 'accumulation_s_threshold', label: '均值收敛 S 级阈值', step: 1 },
  { k: 'accumulation_a_threshold', label: '均值收敛 A 级阈值', step: 1 },
  { k: 'momentum_full_threshold', label: '动量全速切入阈值', step: 1 },
  { k: 'momentum_batch_threshold', label: '动量分批买入阈值', step: 1 },
  { k: 'instant_deviation_stable_days', label: '推力支撑站稳天数', step: 1 },
  { k: 'weight_acc_fz', label: '收敛 F/Z 权重', step: 1 },
  { k: 'weight_acc_balance', label: '收敛 |Δ/d| 权重', step: 1 },
  { k: 'weight_acc_volume', label: '收敛量缩权重', step: 1 },
  { k: 'weight_mom_ratio_d1', label: '动量 Δ/d₁ 权重', step: 1 },
  { k: 'weight_mom_deviation', label: '动量 d₂₀-d 权重', step: 1 },
  { k: 'weight_mom_volume', label: '动量攻击权重', step: 1 },
]

const showClickRefreshHint = ref(true)
const loading = ref(false)
const errorMsg = ref('')
const tableRows = ref<any[]>([])
const paging = ref<GmsStrategyScreeningResult['paging'] | null>(null)
const searchDateStr = ref('')
const traceHint = ref('')
const gmsPage = ref(1)
const filterSheetOpen = ref(false)
const detailSheetOpen = ref(false)
const activeRow = ref<GmsStockRow | null>(null)

const scopeSummary = computed(() => {
  const base = SCOPE_LABELS[scope.value] || scope.value
  if (scope.value === 'cn' && cnBoardSegment.value !== 'ALL') {
    return `${base}·${BOARD_LABELS[cnBoardSegment.value] || cnBoardSegment.value}`
  }
  if (scope.value === 'gms_watchlist' && gmsWatchlistMarket.value !== 'all') {
    return `${base}·${gmsWatchlistMarket.value === 'cn' ? '仅A股' : '仅港股'}`
  }
  return base
})

const currentConfigLabel = computed(() => {
  const cfg = strategyConfigs.value.find((c) => c.id === selectedConfigId.value)
  if (!cfg) return '默认版本'
  const map: Record<string, string> = { default: '标准版', gms_penalty: '减分版' }
  return map[cfg.name] || cfg.name
})

const activeFilterCount = computed(() => {
  let count = 0
  if (scope.value !== 'cn' || cnBoardSegment.value !== 'ALL') count += 1
  if (String(gmsForm.single_stock_code || '').trim()) count += 1
  if (gmsForm.start_date) count += 1
  if (paramOverride.value) count += 1
  return count
})

async function loadParams(): Promise<void> {
  try {
    const pref = await gmsApiService.getGmsScreeningPreferences()
    if (pref.config_id != null) selectedConfigId.value = Number(pref.config_id)
    if (pref.scope) scope.value = pref.scope as typeof scope.value
    if (pref.cn_board_segment) cnBoardSegment.value = pref.cn_board_segment as typeof cnBoardSegment.value
  } catch {
    try {
      const raw = sessionStorage.getItem(PREF_SESSION_KEY)
      if (!raw) return
      const data = JSON.parse(raw) as Record<string, unknown>
      if (data.config_id != null) selectedConfigId.value = Number(data.config_id)
      if (data.scope) scope.value = data.scope as typeof scope.value
    } catch {
      /* ignore */
    }
  }
}

async function saveParams(showToast = true): Promise<void> {
  const prefs = {
    config_id: selectedConfigId.value ?? null,
    scope: scope.value,
    cn_board_segment: cnBoardSegment.value,
    page_size: GMS_PAGE_SIZE,
  }
  try {
    await gmsApiService.putGmsScreeningPreferences(prefs)
    if (showToast) ElMessage.success('GMS 筛选偏好已保存')
  } catch {
    sessionStorage.setItem(PREF_SESSION_KEY, JSON.stringify(prefs))
    if (showToast) ElMessage.success('筛选偏好已保存（本会话）')
  }
}

async function syncParamsFromServer(): Promise<void> {
  if (!selectedConfigId.value) return
  try {
    const data = await gmsApiService.getStrategyConfig(selectedConfigId.value)
    Object.assign(gmsForm, configParamsToFlatForm((data.config_params || {}) as Record<string, unknown>))
  } catch {
    /* ignore */
  }
}

function clearResults(): void {
  tableRows.value = []
  paging.value = null
  searchDateStr.value = ''
  traceHint.value = ''
  errorMsg.value = ''
  gmsPage.value = 1
  showClickRefreshHint.value = true
}

function onConfigChange(): void {
  void syncParamsFromServer()
  void saveParams(false)
  clearResults()
}

function buildSearchParams(): URLSearchParams {
  const q = new URLSearchParams()
  q.set('scope', scope.value)
  if (scope.value === 'cn' && cnBoardSegment.value !== 'ALL') q.set('cn_board_segment', cnBoardSegment.value)
  if (scope.value === 'watchlist' && watchlistUserId.value != null) {
    q.set('watchlist_user_id', String(watchlistUserId.value))
  }
  if (scope.value === 'gms_watchlist') q.set('gms_watchlist_market', gmsWatchlistMarket.value)
  if (selectedConfigId.value) q.set('config_id', String(selectedConfigId.value))
  const singleCode = String(gmsForm.single_stock_code ?? '').trim()
  if (singleCode) q.set('code', singleCode)
  if (gmsForm.start_date) q.set('date', String(gmsForm.start_date))
  if (paramOverride.value) {
    for (const f of overrideFields) {
      const val = gmsForm[f.k]
      if (val != null && val !== '') q.set(f.k, String(val))
    }
  }
  q.set('min_score', '0')
  q.set('use_pagination', 'true')
  q.set('page', String(gmsPage.value))
  q.set('page_size', String(GMS_PAGE_SIZE))
  return q
}

async function fetchGmsOnce(traceOnly: boolean): Promise<GmsStrategyScreeningResult> {
  const base = buildSearchParams()
  base.set('trace_only', traceOnly ? 'true' : 'false')
  return gmsApiService.getGmsStrategyScreening(base)
}

async function refresh(): Promise<void> {
  filterSheetOpen.value = false
  loading.value = true
  errorMsg.value = ''
  traceHint.value = ''
  try {
    let res = await fetchGmsOnce(true)
    if (res.gms_trace_meta?.trace_complete !== true) {
      traceHint.value = '缓存不完整，正在全量计算…'
      res = await fetchGmsOnce(false)
    }
    if (!res.success) {
      errorMsg.value = res.message || '请求失败'
      tableRows.value = []
      paging.value = null
      return
    }
    tableRows.value = Array.isArray(res.data) ? res.data : []
    paging.value = res.paging || null
    if (res.paging?.page != null) gmsPage.value = res.paging.page
    searchDateStr.value = res.search_date || ''
    traceHint.value = res.message || ''
  } catch (e: unknown) {
    errorMsg.value = e instanceof Error ? e.message : String(e)
    tableRows.value = []
    paging.value = null
  } finally {
    loading.value = false
    showClickRefreshHint.value = false
  }
}

function signalStrengthPct(row: GmsStockRow): string {
  return `${(gmsSignalStrength(row, mergeGmsScoreDetail(row)) * 100).toFixed(1)}%`
}

function strengthTone(row: GmsStockRow): string {
  const s = gmsSignalStrength(row, mergeGmsScoreDetail(row))
  return s >= 0.8 ? 'm-tone-rise' : s >= 0.6 ? 'm-tone-warn' : ''
}

function fmtChange(row: GmsStockRow): string {
  const p = row.current_change_percent
  return p == null || typeof p !== 'number' ? '0.00%' : `${p > 0 ? '+' : ''}${p.toFixed(2)}%`
}

function changeTone(row: GmsStockRow): string {
  const p = row.current_change_percent
  return p == null || typeof p !== 'number' ? '' : p > 0 ? 'm-tone-rise' : p < 0 ? 'm-tone-fall' : ''
}

onMounted(async () => {
  await loadParams()
  try {
    strategyConfigs.value = await gmsApiService.listStrategyConfigs(true)
    if (selectedConfigId.value == null) {
      const def = strategyConfigs.value.find((c) => c.is_default)
      if (def) selectedConfigId.value = def.id
    }
    if (selectedConfigId.value) await syncParamsFromServer()
  } catch {
    strategyConfigs.value = []
  }
  try {
    watchlistUsers.value = await gmsApiService.getWatchlistUsers()
  } catch {
    watchlistUsers.value = []
  }
})
</script>

<template>
  <div class="m-gms-pane">
    <div class="m-gms-toolbar">
      <button type="button" class="m-btn" @click="filterSheetOpen = true">
        <span>筛选</span>
        <span v-if="activeFilterCount > 0" class="m-gms-badge">{{ activeFilterCount }}</span>
      </button>
      <button type="button" class="m-btn m-btn--primary" :disabled="loading" @click="gmsPage = 1; refresh()">
        {{ loading ? '计算中…' : '执行查询' }}
      </button>
    </div>

    <div class="m-gms-chips">
      <span class="m-gms-chip">{{ scopeSummary }}</span>
      <span class="m-gms-chip">{{ currentConfigLabel }}</span>
      <span v-if="String(gmsForm.single_stock_code || '').trim()" class="m-gms-chip m-code">
        单股 {{ String(gmsForm.single_stock_code).trim() }}
      </span>
      <span v-if="paramOverride" class="m-gms-chip is-warn">已覆盖参数</span>
    </div>

    <div v-if="showClickRefreshHint" class="m-card m-gms-hint">
      进入本页不会自动计算信号。点击「筛选」设置数据来源与版本后，点击「执行查询」生成结果。
    </div>

    <template v-else>
      <div v-if="!loading && !errorMsg" class="m-gms-meta">
        <span>共 <strong class="m-num">{{ paging?.total ?? tableRows.length }}</strong> 只</span>
        <span v-if="searchDateStr" class="m-muted m-num">筛选日 {{ searchDateStr }}</span>
      </div>
      <p v-if="traceHint" class="m-gms-trace-hint">{{ traceHint }}</p>

      <MobileCardList
        :loading="loading"
        :error="errorMsg"
        :empty="!tableRows.length"
        empty-text="暂无符合条件的股票"
        :page="paging?.page ?? gmsPage"
        :page-size="paging?.page_size ?? GMS_PAGE_SIZE"
        :total="paging?.total ?? tableRows.length"
        @retry="refresh"
        @page-change="(p) => { gmsPage = p; refresh() }"
      >
        <button
          v-for="row in tableRows"
          :key="row.symbol || row.code"
          type="button"
          class="m-card m-strat-card"
          @click="activeRow = row; detailSheetOpen = true"
        >
          <div class="m-strat-card-head">
            <div class="m-strat-card-id">
              <span class="m-strat-card-name">{{ row.name || '—' }}</span>
              <span class="m-strat-card-code m-code">{{ row.symbol || row.code }}</span>
            </div>
            <div class="m-gms-price-box m-num">
              <span class="m-gms-price">
                {{ row.current_price != null ? Number(row.current_price).toFixed(2) : '—' }}
              </span>
              <span class="m-gms-pct" :class="changeTone(row)">{{ fmtChange(row) }}</span>
            </div>
          </div>
          <div class="m-gms-row2">
            <span class="m-num">强度 <strong :class="strengthTone(row)">{{ signalStrengthPct(row) }}</strong></span>
            <span v-if="row.buy_type" class="m-gms-buy">{{ row.buy_type }}</span>
            <span class="m-gms-ratio m-num m-muted">
              F/Z {{ row.fz_ratio != null ? Number(row.fz_ratio).toFixed(2) : '—' }}
            </span>
          </div>
          <div v-if="Array.isArray(row.risk_tags) && row.risk_tags.length" class="m-gms-risks">
            <el-tag
              v-for="t in row.risk_tags"
              :key="t.id"
              :type="t.level === 'danger' ? 'danger' : t.level === 'warn' ? 'warning' : 'info'"
              size="small"
            >
              {{ t.label || t.id }}
            </el-tag>
          </div>
        </button>
      </MobileCardList>
    </template>

    <MobileGmsParamSheet
      v-model="filterSheetOpen"
      v-model:scope="scope"
      v-model:cn-board-segment="cnBoardSegment"
      v-model:gms-watchlist-market="gmsWatchlistMarket"
      v-model:watchlist-user-id="watchlistUserId"
      v-model:selected-config-id="selectedConfigId"
      v-model:param-override="paramOverride"
      :watchlist-users="watchlistUsers"
      :strategy-configs="strategyConfigs"
      :gms-form="gmsForm"
      :override-fields="overrideFields"
      :board-labels="BOARD_LABELS"
      @scope-change="clearResults"
      @config-change="onConfigChange"
      @save-prefs="saveParams(true)"
      @apply-query="gmsPage = 1; refresh()"
    />

    <MobileGmsScoreSheet v-model="detailSheetOpen" :stock="activeRow" />
  </div>
</template>

<style scoped>
.m-gms-pane { display: flex; flex-direction: column; gap: 10px; }
.m-gms-toolbar { display: grid; grid-template-columns: 1fr 1.4fr; gap: 8px; }
.m-gms-badge { display: inline-flex; align-items: center; justify-content: center; min-width: 18px; height: 18px; padding: 0 5px; border-radius: var(--m-radius-pill); background: var(--m-brand); color: #fff; font-size: 11px; font-weight: 700; }
.m-gms-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.m-gms-chip { padding: 3px 9px; border-radius: var(--m-radius-pill); background: var(--m-surface); border: 1px solid var(--m-border); font-size: 12px; color: var(--m-muted); }
.m-gms-chip.is-warn { border-color: var(--m-warn); color: var(--m-warn); }
.m-gms-hint { font-size: 13px; line-height: 1.5; color: var(--m-muted); }
.m-gms-meta { display: flex; justify-content: space-between; font-size: 13px; }
.m-gms-trace-hint { margin: 0; font-size: 12px; color: var(--m-warn); }
.m-gms-price-box { display: flex; align-items: baseline; gap: 6px; flex-shrink: 0; }
.m-gms-price { font-size: 15px; font-weight: 600; }
.m-gms-pct { font-size: 13px; font-weight: 600; }
.m-gms-row2 { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; font-size: 13px; }
.m-gms-buy { padding: 2px 8px; border-radius: var(--m-radius-pill); background: var(--m-brand-soft); color: var(--m-brand); font-size: 12px; font-weight: 600; }
.m-gms-ratio { margin-left: auto; font-size: 12px; }
.m-gms-risks { display: flex; flex-wrap: wrap; gap: 4px; }
</style>
