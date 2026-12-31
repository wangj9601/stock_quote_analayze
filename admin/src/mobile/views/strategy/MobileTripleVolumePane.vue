<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import MobileCardList from '@/mobile/components/MobileCardList.vue'
import MobileFilterBar, { type MobileFilterQuickItem } from '@/mobile/components/MobileFilterBar.vue'
import './strategy-mobile.css'
import {
  adminRunEval,
  adminRunScan,
  listTripleVolumeObserve,
  type ObserveRow,
} from '@/services/triple_volume_observe.service'
import { stockDetailUrl } from '@/utils/publicStockLinks'

const STATUS_QUICK: MobileFilterQuickItem[] = [
  { value: '', label: '全部状态' },
  { value: '待观察', label: '待观察' },
  { value: '观察中', label: '观察中' },
  { value: '交易触发', label: '交易触发' },
]

const PAGE_SIZE = 20

const loading = ref(false)
const scanning = ref(false)
const evaluating = ref(false)
const errorMsg = ref('')
const rows = ref<ObserveRow[]>([])
const total = ref(0)
const page = ref(1)

const filters = reactive<{ market: string; board: string; status: string }>({
  market: '',
  board: '',
  status: '',
})

const filterSheetOpen = ref(false)
const detailSheetOpen = ref(false)
const activeRow = ref<ObserveRow | null>(null)

const activeFilterCount = computed(() => {
  let n = 0
  if (filters.market) n += 1
  if (filters.board && filters.market !== 'HK') n += 1
  if (filters.status) n += 1
  return n
})

function statusTagType(status: string): 'info' | 'warning' | 'success' {
  if (status === '交易触发') return 'success'
  if (status === '观察中') return 'warning'
  return 'info'
}

const formatTime = (v?: string | null) => (v ? String(v).replace('T', ' ').slice(0, 19) : '—')

function errDetail(e: unknown): string {
  if (e && typeof e === 'object' && 'response' in e) {
    const detail = (e as { response?: { data?: { detail?: string } } }).response?.data?.detail
    if (detail) return detail
  }
  return e instanceof Error ? e.message : String(e || '请求失败')
}

async function load(nextPage = page.value): Promise<void> {
  page.value = nextPage
  loading.value = true
  errorMsg.value = ''
  try {
    const board = filters.market === 'HK' ? undefined : filters.board || undefined
    const market = board && !filters.market ? 'CN' : filters.market || undefined
    const res = await listTripleVolumeObserve({
      market,
      board,
      status: filters.status || undefined,
      page: page.value,
      page_size: PAGE_SIZE,
    })
    rows.value = res.items || []
    total.value = res.total || 0
  } catch (e: unknown) {
    errorMsg.value = errDetail(e)
    rows.value = []
  } finally {
    loading.value = false
  }
}

async function runScan(): Promise<void> {
  scanning.value = true
  try {
    const data = await adminRunScan()
    ElMessage.success(`扫描完成：${JSON.stringify(data).slice(0, 160)}`)
    await load(1)
  } catch (e: unknown) {
    ElMessage.error(`扫描失败：${errDetail(e)}`)
  } finally {
    scanning.value = false
  }
}

async function runEval(): Promise<void> {
  evaluating.value = true
  try {
    const data = await adminRunEval()
    ElMessage.success(`复核完成：${JSON.stringify(data).slice(0, 160)}`)
    await load(1)
  } catch (e: unknown) {
    ElMessage.error(`复核失败：${errDetail(e)}`)
  } finally {
    evaluating.value = false
  }
}

function resetFilters(): void {
  filters.market = ''
  filters.board = ''
  filters.status = ''
  filterSheetOpen.value = false
  void load(1)
}

onMounted(() => {
  void load(1)
})
</script>

<template>
  <div class="m-tvo-pane">
    <div class="m-tvo-actions">
      <button type="button" class="m-btn" :disabled="scanning" @click="runScan">
        {{ scanning ? '扫描中…' : '爆量扫描' }}
      </button>
      <button type="button" class="m-btn" :disabled="evaluating" @click="runEval">
        {{ evaluating ? '复核中…' : '策略复核' }}
      </button>
      <button type="button" class="m-btn m-btn--primary" :disabled="loading" @click="load()">
        刷新
      </button>
    </div>

    <MobileFilterBar
      :quick-items="STATUS_QUICK"
      :model-value="filters.status"
      :filter-count="activeFilterCount"
      @update:model-value="(v) => { filters.status = v; load(1) }"
      @open-filter="filterSheetOpen = true"
    />

    <div v-if="!loading && !errorMsg" class="m-tvo-count">
      共 <strong class="m-num">{{ total }}</strong> 条观察股记录
    </div>

    <MobileCardList
      :loading="loading"
      :error="errorMsg"
      :empty="!rows.length"
      empty-text="暂无 3 倍量观察股记录"
      :page="page"
      :page-size="PAGE_SIZE"
      :total="total"
      @retry="load()"
      @page-change="(p) => load(p)"
    >
      <button
        v-for="row in rows"
        :key="row.id"
        type="button"
        class="m-card m-strat-card"
        @click="activeRow = row; detailSheetOpen = true"
      >
        <div class="m-strat-card-head">
          <div class="m-strat-card-id">
            <span class="m-strat-card-name">{{ row.name || '—' }}</span>
            <span class="m-strat-card-code m-code">{{ row.code }}</span>
            <span class="m-tvo-market">{{ row.market }}</span>
          </div>
          <el-tag size="small" :type="statusTagType(row.status)">{{ row.status }}</el-tag>
        </div>
        <div class="m-tvo-meta m-num">
          <span>观察日：{{ row.observe_trade_date }}</span>
          <span>量比：<strong>{{ row.volume_ratio_actual != null ? Number(row.volume_ratio_actual).toFixed(2) : '—' }}</strong></span>
        </div>
        <div class="m-tvo-sub m-num m-muted">复核时间：{{ formatTime(row.vsb_evaluated_at) }}</div>
      </button>
    </MobileCardList>

    <MobileBottomSheet v-model="filterSheetOpen" title="筛选 3 倍量观察股">
      <div class="m-strat-form">
        <label class="m-strat-field">
          <span>市场</span>
          <select v-model="filters.market" class="m-strat-input">
            <option value="">全部市场</option>
            <option value="CN">A股 (CN)</option>
            <option value="HK">港股 (HK)</option>
          </select>
        </label>
        <label class="m-strat-field">
          <span>板块（仅 A 股）</span>
          <select v-model="filters.board" class="m-strat-input" :disabled="filters.market === 'HK'">
            <option value="">全部板块</option>
            <option value="MAIN">沪深主板</option>
            <option value="CYB">创业板</option>
            <option value="SZ_SME">中小板</option>
            <option value="KCB">科创板</option>
          </select>
        </label>
        <label class="m-strat-field">
          <span>观察状态</span>
          <select v-model="filters.status" class="m-strat-input">
            <option value="">全部状态</option>
            <option value="待观察">待观察</option>
            <option value="观察中">观察中</option>
            <option value="交易触发">交易触发</option>
          </select>
        </label>
      </div>
      <template #footer>
        <div class="m-strat-sheet-footer">
          <button type="button" class="m-btn" @click="resetFilters">重置</button>
          <button type="button" class="m-btn m-btn--primary" @click="filterSheetOpen = false; load(1)">查询</button>
        </div>
      </template>
    </MobileBottomSheet>

    <MobileBottomSheet
      v-model="detailSheetOpen"
      :title="activeRow ? `${activeRow.name || ''} ${activeRow.code}` : '观察股详情'"
    >
      <dl v-if="activeRow" class="m-strat-dl">
        <dt>市场</dt><dd>{{ activeRow.market }}</dd>
        <dt>状态</dt><dd>{{ activeRow.status }}</dd>
        <dt>观察交易日</dt><dd class="m-num">{{ activeRow.observe_trade_date }}</dd>
        <dt>前交易日</dt><dd class="m-num">{{ activeRow.prev_trade_date || '—' }}</dd>
        <dt>前日成交量</dt><dd class="m-num">{{ activeRow.prev_volume ?? '—' }}</dd>
        <dt>当日成交量</dt><dd class="m-num">{{ activeRow.curr_volume ?? '—' }}</dd>
        <dt>实际量比</dt>
        <dd class="m-num">{{ activeRow.volume_ratio_actual != null ? Number(activeRow.volume_ratio_actual).toFixed(2) : '—' }}</dd>
        <dt>复核时间</dt><dd class="m-num">{{ formatTime(activeRow.vsb_evaluated_at) }}</dd>
        <dt>更新时间</dt><dd class="m-num">{{ formatTime(activeRow.updated_at) }}</dd>
      </dl>
      <template #footer>
        <a
          v-if="activeRow"
          class="m-btn m-btn--primary m-strat-link"
          :href="stockDetailUrl(activeRow.code, activeRow.name || '')"
          target="_blank"
          rel="noopener"
        >
          查看个股详情
        </a>
      </template>
    </MobileBottomSheet>
  </div>
</template>

<style scoped>
.m-tvo-pane { display: flex; flex-direction: column; gap: 10px; }
.m-tvo-actions { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.m-tvo-count { font-size: 13px; color: var(--m-muted); }
.m-tvo-market { padding: 1px 6px; border-radius: var(--m-radius-sm); background: var(--m-surface-2); color: var(--m-muted); font-size: 11px; font-weight: 600; }
.m-tvo-meta { display: flex; justify-content: space-between; font-size: 13px; color: var(--m-ink); }
.m-tvo-sub { font-size: 12px; }
</style>
