<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import MobileCardList from '@/mobile/components/MobileCardList.vue'
import MobileFilterBar, { type MobileFilterQuickItem } from '@/mobile/components/MobileFilterBar.vue'
import MobileStatStrip, { type MobileStatItem } from '@/mobile/components/MobileStatStrip.vue'
import MobileWatchlistStockSheet from '@/mobile/views/strategy/MobileWatchlistStockSheet.vue'
import MobileWatchlistVersionSheet from '@/mobile/views/strategy/MobileWatchlistVersionSheet.vue'
import '@/mobile/views/strategy/strategy-mobile.css'
import {
  gmsApiService,
  type GMSPenaltyRuleType,
  type GMSScoringMechanism,
  type GMSStrategyVersion,
  type GMSStrategyVersionStock,
} from '@/services/gmsApi'

const MARKET_QUICK: MobileFilterQuickItem[] = [
  { value: '', label: '全部' },
  { value: 'A', label: 'A股' },
  { value: 'HK', label: '港股' },
]

const PAGE_SIZE = 20

const versionsLoading = ref(false)
const versionsError = ref('')
const versions = ref<GMSStrategyVersion[]>([])
const scoringMechanisms = ref<GMSScoringMechanism[]>([])
const penaltyRuleTypes = ref<GMSPenaltyRuleType[]>([])
const selectedVersionId = ref<number | undefined>(undefined)

const loading = ref(false)
const stocksError = ref('')
const stocks = ref<GMSStrategyVersionStock[]>([])
const total = ref(0)
const page = ref(1)

const filters = reactive({ market: '', keyword: '', status: '' })
const filterSheetOpen = ref(false)
const stockSheetOpen = ref(false)
const editingStock = ref<GMSStrategyVersionStock | null>(null)
const versionSheetOpen = ref(false)
const batchMode = ref(false)
const selectedIds = ref<number[]>([])
const batchDeleting = ref(false)

const currentVersion = computed(() => versions.value.find((v) => v.id === selectedVersionId.value))
const activeFilterCount = computed(() => {
  let n = 0
  if (filters.market) n += 1
  if (filters.keyword.trim()) n += 1
  if (filters.status) n += 1
  return n
})

const statItems = computed<MobileStatItem[]>(() => {
  const activeCount = stocks.value.filter((s) => s.status === 'active').length
  const verifiedCount = stocks.value.filter((s) => Boolean(s.is_verified)).length
  const pageHint = total.value > stocks.value.length ? '当前页统计' : undefined
  return [
    { key: 'total', label: '观察股总数', value: total.value, tone: 'brand', clickable: false },
    { key: 'active', label: '启用中', value: activeCount, hint: pageHint, tone: 'fall', clickable: false },
    { key: 'verified', label: '已审核', value: verifiedCount, hint: pageHint, tone: 'neutral', clickable: false },
    {
      key: 'verStatus',
      label: '版本状态',
      value: currentVersion.value ? (currentVersion.value.is_active ? '在用' : '停用') : '—',
      hint: currentVersion.value?.scoring_mechanism_label || undefined,
      tone: currentVersion.value?.is_active ? 'fall' : 'warn',
      clickable: false,
    },
  ]
})

async function loadMeta(): Promise<void> {
  try {
    const [mechs, rules] = await Promise.all([
      gmsApiService.getScoringMechanisms(),
      gmsApiService.getPenaltyRuleTypes(),
    ])
    scoringMechanisms.value = mechs
    penaltyRuleTypes.value = rules
  } catch {
    scoringMechanisms.value = [
      { id: 'tiered_dual_max', label: '标准版·双模块阶梯', supports_penalties: false },
      { id: 'tiered_dual_penalty', label: '增强版·阶梯+减分', supports_penalties: true },
    ]
    penaltyRuleTypes.value = [{ id: 'close_below_ma60', label: '收盘低于 MA60', default_points: 10 }]
  }
}

async function loadVersions(): Promise<void> {
  versionsLoading.value = true
  versionsError.value = ''
  try {
    const res = await gmsApiService.getStrategyVersions({ page: 1, page_size: 200 })
    versions.value = res.data || []
    if (!selectedVersionId.value && versions.value.length) {
      const v1 = versions.value.find((v) => v.version_no === 1)
      selectedVersionId.value = v1 ? v1.id : versions.value[0].id
    }
  } catch (e: unknown) {
    versionsError.value = e instanceof Error ? e.message : '加载版本列表失败'
    versions.value = []
  } finally {
    versionsLoading.value = false
  }
}

async function loadStocks(nextPage = page.value): Promise<void> {
  if (!selectedVersionId.value) {
    stocks.value = []
    total.value = 0
    return
  }
  page.value = nextPage
  loading.value = true
  stocksError.value = ''
  try {
    const res = await gmsApiService.getStrategyVersionStocks({
      version_id: selectedVersionId.value,
      market: filters.market || undefined,
      keyword: filters.keyword.trim() || undefined,
      status: filters.status || undefined,
      page: page.value,
      page_size: PAGE_SIZE,
    })
    stocks.value = res.data || []
    total.value = res.total || 0
    selectedIds.value = []
  } catch (e: unknown) {
    stocksError.value = e instanceof Error ? e.message : '加载观察股失败'
    stocks.value = []
  } finally {
    loading.value = false
  }
}

function handleCardTap(row: GMSStrategyVersionStock): void {
  if (batchMode.value) {
    const idx = selectedIds.value.indexOf(row.id)
    if (idx >= 0) selectedIds.value.splice(idx, 1)
    else selectedIds.value.push(row.id)
    return
  }
  editingStock.value = row
  stockSheetOpen.value = true
}

async function toggleStatus(row: GMSStrategyVersionStock, active: boolean): Promise<void> {
  const next = active ? 'active' : 'inactive'
  const prev = row.status
  try {
    await gmsApiService.updateStrategyVersionStock(row.id, { status: next })
    row.status = next
    ElMessage.success(`${row.stock_code} 已${active ? '启用' : '停用'}`)
  } catch (e: unknown) {
    row.status = prev
    ElMessage.error(`更新失败: ${e instanceof Error ? e.message : '未知错误'}`)
  }
}

async function toggleVerified(row: GMSStrategyVersionStock, verified: boolean): Promise<void> {
  const prev = row.is_verified
  try {
    await gmsApiService.updateStrategyVersionStock(row.id, { is_verified: verified })
    row.is_verified = verified
    ElMessage.success(`${row.stock_code} 审核状态已更新`)
  } catch (e: unknown) {
    row.is_verified = prev
    ElMessage.error(`更新失败: ${e instanceof Error ? e.message : '未知错误'}`)
  }
}

async function handleBatchDelete(): Promise<void> {
  if (!selectedIds.value.length) return
  try {
    await ElMessageBox.confirm(`确认批量删除已选中的 ${selectedIds.value.length} 条观察股吗？`, '批量删除确认', { type: 'warning' })
  } catch {
    return
  }
  batchDeleting.value = true
  try {
    const data = await gmsApiService.batchDeleteStrategyVersionStocks({ ids: selectedIds.value })
    ElMessage.success(`已删除 ${data.deleted} 条`)
    batchMode.value = false
    selectedIds.value = []
    await loadStocks(1)
  } catch (e: unknown) {
    ElMessage.error(e instanceof Error ? e.message : '批量删除失败')
  } finally {
    batchDeleting.value = false
  }
}

function resetFilters(): void {
  filters.market = ''
  filters.keyword = ''
  filters.status = ''
  filterSheetOpen.value = false
  void loadStocks(1)
}

async function reloadAll(): Promise<void> {
  await loadVersions()
  await loadStocks(1)
}

onMounted(async () => {
  await loadMeta()
  await reloadAll()
})
</script>

<template>
  <div class="m-page m-gw-page">
    <div v-if="versionsError" class="m-card m-gw-err" role="alert">
      <span class="m-tone-rise">{{ versionsError }}</span>
      <button type="button" class="m-btn" @click="reloadAll">重试</button>
    </div>

    <section class="m-card m-gw-ver-bar">
      <select
        v-model="selectedVersionId"
        class="m-strat-input m-gw-ver-select"
        aria-label="选择 GMS 策略版本"
        :disabled="versionsLoading || !versions.length"
        @change="batchMode = false; selectedIds = []; loadStocks(1)"
      >
        <option v-if="!versions.length" :value="undefined">暂无策略版本</option>
        <option v-for="v in versions" :key="v.id" :value="v.id">
          {{ `${v.strategy_code}-V${v.version_no} ${v.version_name}` }} ({{ v.is_active ? '在用' : '停用' }})
        </option>
      </select>
      <button type="button" class="m-btn" @click="versionSheetOpen = true">+ 版本</button>
    </section>

    <MobileStatStrip :items="statItems" :loading="loading && !stocks.length" :columns="2" />

    <div class="m-gw-actions">
      <button type="button" class="m-btn m-btn--primary" :disabled="!selectedVersionId" @click="editingStock = null; stockSheetOpen = true">
        + 新增观察股
      </button>
      <button type="button" class="m-btn" :disabled="!stocks.length" @click="batchMode = !batchMode; selectedIds = []">
        {{ batchMode ? '取消多选' : '批量管理' }}
      </button>
      <button
        v-if="batchMode"
        type="button"
        class="m-btn m-btn--danger"
        :disabled="!selectedIds.length || batchDeleting"
        @click="handleBatchDelete"
      >
        删除({{ selectedIds.length }})
      </button>
      <button v-else type="button" class="m-btn" :disabled="loading" @click="loadStocks()">刷新</button>
    </div>

    <MobileFilterBar
      :quick-items="MARKET_QUICK"
      :model-value="filters.market"
      :filter-count="activeFilterCount"
      @update:model-value="(v) => { filters.market = v; loadStocks(1) }"
      @open-filter="filterSheetOpen = true"
    />

    <MobileCardList
      :loading="loading"
      :error="stocksError"
      :empty="!stocks.length"
      empty-text="当前版本暂无观察股"
      :page="page"
      :page-size="PAGE_SIZE"
      :total="total"
      @retry="loadStocks()"
      @page-change="(p) => loadStocks(p)"
    >
      <article
        v-for="row in stocks"
        :key="row.id"
        class="m-card m-strat-card"
        :class="{ 'is-selected': batchMode && selectedIds.includes(row.id) }"
        @click="handleCardTap(row)"
      >
        <div class="m-strat-card-head">
          <div class="m-strat-card-id">
            <span v-if="batchMode" class="m-gw-check-badge">{{ selectedIds.includes(row.id) ? '✓' : '' }}</span>
            <span class="m-strat-card-name">{{ row.stock_name || '—' }}</span>
            <span class="m-strat-card-code m-code">{{ row.stock_code }}</span>
            <span class="m-gw-mkt">{{ row.market }}</span>
          </div>
          <span class="m-gw-price m-num">
            {{ row.current_price != null ? `${row.market === 'HK' ? '$' : '¥'}${Number(row.current_price).toFixed(2)}` : '—' }}
          </span>
        </div>
        <div class="m-gw-meta">
          <span class="m-muted">{{ row.industry || '行业未知' }}</span>
          <span v-if="row.remark" class="m-gw-remark">{{ row.remark }}</span>
        </div>
        <div class="m-gw-switches" @click.stop>
          <div class="m-gw-switch-cell">
            <span class="m-muted">启用</span>
            <el-switch :model-value="row.status === 'active'" @change="(v: any) => toggleStatus(row, Boolean(v))" />
          </div>
          <div class="m-gw-switch-cell">
            <span class="m-muted">审核</span>
            <el-switch :model-value="Boolean(row.is_verified)" @change="(v: any) => toggleVerified(row, Boolean(v))" />
          </div>
        </div>
      </article>
    </MobileCardList>

    <MobileBottomSheet v-model="filterSheetOpen" title="筛选观察股">
      <div class="m-strat-form">
        <label class="m-strat-field">
          <span>市场</span>
          <select v-model="filters.market" class="m-strat-input">
            <option value="">全部市场</option>
            <option value="A">A股 (A)</option>
            <option value="HK">港股 (HK)</option>
          </select>
        </label>
        <label class="m-strat-field">
          <span>代码 / 名称</span>
          <input v-model="filters.keyword" class="m-strat-input" placeholder="输入股票代码或名称" @keyup.enter="filterSheetOpen = false; loadStocks(1)" />
        </label>
        <label class="m-strat-field">
          <span>状态</span>
          <select v-model="filters.status" class="m-strat-input">
            <option value="">全部状态</option>
            <option value="active">启用 (active)</option>
            <option value="inactive">停用 (inactive)</option>
          </select>
        </label>
      </div>
      <template #footer>
        <div class="m-strat-sheet-footer">
          <button type="button" class="m-btn" @click="resetFilters">重置</button>
          <button type="button" class="m-btn m-btn--primary" @click="filterSheetOpen = false; loadStocks(1)">查询</button>
        </div>
      </template>
    </MobileBottomSheet>

    <MobileWatchlistStockSheet
      v-model="stockSheetOpen"
      :version-id="selectedVersionId"
      :stock="editingStock"
      @saved="loadStocks()"
      @deleted="loadStocks(1)"
    />

    <MobileWatchlistVersionSheet
      v-model="versionSheetOpen"
      :scoring-mechanisms="scoringMechanisms"
      :penalty-rule-types="penaltyRuleTypes"
      @created="reloadAll"
    />
  </div>
</template>

<style scoped>
.m-gw-page { gap: 10px; }
.m-gw-err { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.m-gw-ver-bar { display: flex; align-items: center; gap: 8px; }
.m-gw-ver-select { flex: 1 1 auto; min-width: 0; }
.m-gw-actions { display: grid; grid-template-columns: 1.4fr 1fr 1fr; gap: 8px; }
.m-strat-card.is-selected { border-color: var(--m-brand); background: var(--m-brand-soft); }
.m-gw-check-badge { display: inline-flex; align-items: center; justify-content: center; width: 22px; height: 22px; border-radius: 4px; border: 1px solid var(--m-brand); background: var(--m-surface); color: var(--m-brand); font-size: 13px; font-weight: 700; }
.m-gw-mkt { padding: 1px 6px; border-radius: var(--m-radius-sm); background: var(--m-surface-2); color: var(--m-muted); font-size: 11px; font-weight: 600; }
.m-gw-price { font-size: 15px; font-weight: 600; flex-shrink: 0; }
.m-gw-meta { display: flex; justify-content: space-between; gap: 8px; font-size: 12px; }
.m-gw-remark { color: var(--m-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 55%; }
.m-gw-switches { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding-top: 6px; border-top: 1px solid var(--m-divider); }
.m-gw-switch-cell { display: inline-flex; align-items: center; gap: 8px; min-width: 44px; min-height: 44px; font-size: 13px; }
</style>
