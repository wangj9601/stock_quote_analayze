<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  watchlistAdminService,
  type WatchlistRecordItem,
  type WatchlistStockAggItem,
  type WatchlistSummary,
  type WatchlistUserOption,
} from '@/services/watchlistAdmin.service'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import MobileCardList from '@/mobile/components/MobileCardList.vue'
import MobileFilterBar, { type MobileFilterQuickItem } from '@/mobile/components/MobileFilterBar.vue'
import MobileStatStrip, { type MobileStatItem } from '@/mobile/components/MobileStatStrip.vue'

type WatchlistTab = 'stocks' | 'records'

const PAGE_SIZE = 20

const activeTab = ref<WatchlistTab>('stocks')
const loading = ref(false)
const deleting = ref(false)
const error = ref('')

const page = ref(1)
const total = ref(0)

const stockItems = ref<WatchlistStockAggItem[]>([])
const recordItems = ref<WatchlistRecordItem[]>([])
const selectedRecordIds = ref<number[]>([])
const userOptions = ref<WatchlistUserOption[]>([])

const summary = reactive<WatchlistSummary>({
  total_records: 0,
  distinct_stocks: 0,
  distinct_users: 0,
})

const filters = reactive<{
  keyword: string
  user_id: number | null
  group_name: string
}>({
  keyword: '',
  user_id: null,
  group_name: '',
})

const filterSheetOpen = ref(false)
const draftFilter = reactive<{
  keyword: string
  user_id: number | null
  group_name: string
}>({
  keyword: '',
  user_id: null,
  group_name: '',
})

const forceSheetOpen = ref(false)
const forceForm = reactive<{
  codesText: string
  user_id: number | null
}>({
  codesText: '',
  user_id: null,
})

const statItems = computed<MobileStatItem[]>(() => [
  {
    key: 'total_records',
    label: '自选总记录',
    value: summary.total_records,
    tone: 'brand',
    clickable: false,
  },
  {
    key: 'distinct_stocks',
    label: '去重股票数',
    value: summary.distinct_stocks,
    tone: 'neutral',
    clickable: false,
  },
  {
    key: 'distinct_users',
    label: '涉及用户数',
    value: summary.distinct_users,
    tone: 'fall',
    clickable: false,
  },
])

const quickFilterItems = computed<MobileFilterQuickItem[]>(() => {
  const items: MobileFilterQuickItem[] = [{ value: '', label: '全部用户' }]
  for (const u of userOptions.value.slice(0, 6)) {
    items.push({
      value: String(u.user_id),
      label: `${u.username} (${u.watchlist_count})`,
    })
  }
  return items
})

const quickUserValue = computed(() =>
  filters.user_id != null ? String(filters.user_id) : ''
)

const activeFilterCount = computed(() => {
  let count = 0
  if (filters.keyword.trim()) count += 1
  if (filters.user_id != null) count += 1
  if (activeTab.value === 'records' && filters.group_name.trim()) count += 1
  return count
})

function formatTime(raw: string | null | undefined): string {
  if (!raw) return '—'
  return raw.replace('T', ' ').slice(0, 19)
}

function parseCodes(raw: string): string[] {
  return Array.from(
    new Set(
      raw
        .replace(/[，；;]/g, ',')
        .split(/[\s,]+/)
        .map((s) => s.trim())
        .filter(Boolean)
    )
  )
}

async function loadUsers(): Promise<void> {
  try {
    const res = await watchlistAdminService.listUsers()
    userOptions.value = res?.data?.items || []
  } catch {
    userOptions.value = []
  }
}

async function loadData(): Promise<void> {
  loading.value = true
  error.value = ''
  selectedRecordIds.value = []
  try {
    const params = {
      keyword: filters.keyword.trim() || undefined,
      user_id: filters.user_id ?? undefined,
      group_name:
        activeTab.value === 'records' ? filters.group_name.trim() || undefined : undefined,
      page: page.value,
      page_size: PAGE_SIZE,
    }
    if (activeTab.value === 'stocks') {
      const res = await watchlistAdminService.listStocks(params)
      const d = res?.data
      stockItems.value = d?.items || []
      total.value = d?.total || 0
      if (d?.summary) Object.assign(summary, d.summary)
    } else {
      const res = await watchlistAdminService.listRecords(params)
      const d = res?.data
      recordItems.value = d?.items || []
      total.value = d?.total || 0
      if (d?.summary) Object.assign(summary, d.summary)
    }
  } catch (e: any) {
    error.value = e?.response?.data?.detail || e?.message || '查询系统自选股失败'
    stockItems.value = []
    recordItems.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

async function refreshAll(): Promise<void> {
  await Promise.all([loadUsers(), loadData()])
}

function switchTab(tab: WatchlistTab): void {
  if (activeTab.value === tab) return
  activeTab.value = tab
  page.value = 1
  void loadData()
}

function handleQuickUserChange(val: string): void {
  filters.user_id = val ? Number(val) : null
  page.value = 1
  void loadData()
}

function openFilterSheet(): void {
  draftFilter.keyword = filters.keyword
  draftFilter.user_id = filters.user_id
  draftFilter.group_name = filters.group_name
  filterSheetOpen.value = true
}

function applyFilter(): void {
  filters.keyword = draftFilter.keyword
  filters.user_id = draftFilter.user_id
  filters.group_name = draftFilter.group_name
  filterSheetOpen.value = false
  page.value = 1
  void loadData()
}

function resetFilter(): void {
  draftFilter.keyword = ''
  draftFilter.user_id = null
  draftFilter.group_name = ''
  filters.keyword = ''
  filters.user_id = null
  filters.group_name = ''
  filterSheetOpen.value = false
  page.value = 1
  void refreshAll()
}

function handlePageChange(nextPage: number): void {
  page.value = nextPage
  void loadData()
}

function inspectStockRecords(row: WatchlistStockAggItem): void {
  filters.keyword = row.stock_code
  activeTab.value = 'records'
  page.value = 1
  void loadData()
}

function openForceDeleteSheet(prefillCode?: string): void {
  forceForm.codesText = prefillCode || ''
  forceForm.user_id = filters.user_id ?? null
  forceSheetOpen.value = true
}

async function executeForceDelete(codes: string[], userId: number | null): Promise<void> {
  deleting.value = true
  try {
    const res = await watchlistAdminService.forceDeleteStocks({
      stock_codes: codes,
      user_id: userId,
    })
    ElMessage.success(res?.message || `已删除 ${res?.data?.deleted_count ?? 0} 条记录`)
    forceSheetOpen.value = false
    await refreshAll()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '强制删除失败')
  } finally {
    deleting.value = false
  }
}

async function submitForceDelete(): Promise<void> {
  const codes = parseCodes(forceForm.codesText)
  if (!codes.length) {
    ElMessage.warning('请输入至少一个股票代码')
    return
  }
  const userName = forceForm.user_id
    ? userOptions.value.find((u) => u.user_id === forceForm.user_id)?.username ||
      `用户 #${forceForm.user_id}`
    : '系统全部用户'
  try {
    await ElMessageBox.confirm(
      `确认从【${userName}】的自选股中强制删除以下 ${codes.length} 只股票？\n${codes.join('、')}`,
      '强制删除确认',
      { type: 'warning', confirmButtonText: '确认删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  await executeForceDelete(codes, forceForm.user_id)
}

async function handleForceDeleteStock(row: WatchlistStockAggItem): Promise<void> {
  const scopeDesc = filters.user_id ? '当前筛选用户' : `全部 ${row.user_count} 位用户`
  const label = `${row.stock_code}${row.stock_name ? ` ${row.stock_name}` : ''}`
  try {
    await ElMessageBox.confirm(
      `确认从【${scopeDesc}】的自选股中强制删除 ${label}（共 ${row.record_count} 条记录）？删除后不可恢复。`,
      '强制删除确认',
      { type: 'warning', confirmButtonText: '确认删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  await executeForceDelete([row.stock_code], filters.user_id ?? null)
}

async function handleDeleteSingleRecord(row: WatchlistRecordItem): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确认删除用户 ${row.username} 的自选股 ${row.stock_code} ${row.stock_name || ''}（分组：${row.group_name || 'default'}）？`,
      '删除记录确认',
      { type: 'warning', confirmButtonText: '确认删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  deleting.value = true
  try {
    await watchlistAdminService.deleteRecord(row.id)
    ElMessage.success('已删除该自选股记录')
    await refreshAll()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '删除记录失败')
  } finally {
    deleting.value = false
  }
}

async function handleForceDeleteCodeAllUsers(row: WatchlistRecordItem): Promise<void> {
  const label = `${row.stock_code}${row.stock_name ? ` ${row.stock_name}` : ''}`
  try {
    await ElMessageBox.confirm(
      `确认从【系统全部用户】的自选股中强制删除 ${label}？删除后不可恢复。`,
      '全用户强删确认',
      { type: 'warning', confirmButtonText: '确认全删', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  await executeForceDelete([row.stock_code], null)
}

function toggleRecordSelection(id: number): void {
  if (selectedRecordIds.value.includes(id)) {
    selectedRecordIds.value = selectedRecordIds.value.filter((x) => x !== id)
  } else {
    selectedRecordIds.value = [...selectedRecordIds.value, id]
  }
}

async function handleBatchDeleteRecords(): Promise<void> {
  if (!selectedRecordIds.value.length) return
  const ids = [...selectedRecordIds.value]
  try {
    await ElMessageBox.confirm(
      `确认批量删除已选中的 ${ids.length} 条自选股记录？删除后不可恢复。`,
      '批量删除确认',
      { type: 'warning', confirmButtonText: '确认删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  deleting.value = true
  try {
    const res = await watchlistAdminService.batchDeleteRecords(ids)
    ElMessage.success(res?.message || `已批量删除 ${res?.data?.deleted_count ?? ids.length} 条记录`)
    await refreshAll()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '批量删除失败')
  } finally {
    deleting.value = false
  }
}

onMounted(() => {
  void refreshAll()
})
</script>

<template>
  <div class="m-page m-watchlist-page">
    <div class="m-wl-stat-wrap">
      <MobileStatStrip :items="statItems" :columns="2" />
    </div>

    <div class="m-wl-top-actions">
      <button
        type="button"
        class="m-btn m-btn--danger m-grow-btn"
        :disabled="deleting"
        @click="openForceDeleteSheet()"
      >
        按代码强制删除
      </button>
      <button type="button" class="m-btn" :disabled="loading" @click="refreshAll">
        刷新
      </button>
    </div>

    <div class="m-wl-tabs" role="tablist" aria-label="自选股管理视图切换">
      <button
        type="button"
        role="tab"
        class="m-wl-tab"
        :class="{ 'is-active': activeTab === 'stocks' }"
        :aria-selected="activeTab === 'stocks'"
        @click="switchTab('stocks')"
      >
        按股票汇总
      </button>
      <button
        type="button"
        role="tab"
        class="m-wl-tab"
        :class="{ 'is-active': activeTab === 'records' }"
        :aria-selected="activeTab === 'records'"
        @click="switchTab('records')"
      >
        用户自选明细
      </button>
    </div>

    <MobileFilterBar
      :quick-items="quickFilterItems"
      :model-value="quickUserValue"
      :filter-count="activeFilterCount"
      @update:model-value="handleQuickUserChange"
      @open-filter="openFilterSheet"
    />

    <div v-if="activeTab === 'records' && selectedRecordIds.length > 0" class="m-batch-bar">
      <span class="m-batch-tip">
        已选 <strong class="m-num">{{ selectedRecordIds.length }}</strong> 条记录
      </span>
      <button
        type="button"
        class="m-btn m-btn--danger"
        :disabled="deleting"
        @click="handleBatchDeleteRecords"
      >
        批量删除
      </button>
    </div>

    <!-- 按股票汇总 -->
    <MobileCardList
      v-if="activeTab === 'stocks'"
      :loading="loading"
      :error="error"
      :empty="stockItems.length === 0"
      empty-text="暂无匹配的股票汇总数据"
      :page="page"
      :page-size="PAGE_SIZE"
      :total="total"
      @retry="loadData"
      @page-change="handlePageChange"
    >
      <article v-for="row in stockItems" :key="row.stock_code" class="m-card m-wl-card">
        <div class="m-wl-head">
          <div class="m-wl-stock">
            <span class="m-wl-code m-code">{{ row.stock_code }}</span>
            <span class="m-wl-name">{{ row.stock_name || '—' }}</span>
          </div>
          <div class="m-wl-counts">
            <el-tag size="small" type="info" class="m-num">{{ row.user_count }} 人</el-tag>
            <el-tag size="small" effect="plain" class="m-num">{{ row.record_count }} 条</el-tag>
          </div>
        </div>

        <div v-if="row.groups?.length" class="m-wl-tags">
          <span class="m-wl-tags-label">分组：</span>
          <el-tag
            v-for="g in row.groups.slice(0, 4)"
            :key="g"
            size="small"
            type="info"
            effect="plain"
          >
            {{ g }}
          </el-tag>
          <span v-if="row.groups.length > 4" class="m-muted m-num">+{{ row.groups.length - 4 }}</span>
        </div>

        <div v-if="row.usernames?.length" class="m-wl-users">
          持有人：{{ row.usernames.slice(0, 5).join('、') }}
          <span v-if="row.usernames.length > 5" class="m-num">等 {{ row.usernames.length }} 人</span>
        </div>

        <div class="m-wl-meta">
          <span>最近加入 <span class="m-num">{{ formatTime(row.latest_created_at) }}</span></span>
        </div>

        <div class="m-wl-actions">
          <button
            type="button"
            class="m-action-btn is-brand"
            @click="inspectStockRecords(row)"
          >
            查看持有人
          </button>
          <button
            type="button"
            class="m-action-btn is-danger"
            :disabled="deleting"
            @click="handleForceDeleteStock(row)"
          >
            强制删股
          </button>
        </div>
      </article>
    </MobileCardList>

    <!-- 用户自选明细 -->
    <MobileCardList
      v-else
      :loading="loading"
      :error="error"
      :empty="recordItems.length === 0"
      empty-text="暂无匹配的用户自选记录"
      :page="page"
      :page-size="PAGE_SIZE"
      :total="total"
      @retry="loadData"
      @page-change="handlePageChange"
    >
      <article v-for="row in recordItems" :key="row.id" class="m-card m-wl-card">
        <div class="m-wl-head">
          <div class="m-wl-rec-left">
            <button
              type="button"
              class="m-check-btn"
              :class="{ 'is-checked': selectedRecordIds.includes(row.id) }"
              :aria-pressed="selectedRecordIds.includes(row.id)"
              aria-label="选择该条记录"
              @click="toggleRecordSelection(row.id)"
            >
              {{ selectedRecordIds.includes(row.id) ? '✓' : '' }}
            </button>
            <div class="m-wl-stock">
              <span class="m-wl-code m-code">{{ row.stock_code }}</span>
              <span class="m-wl-name">{{ row.stock_name || '—' }}</span>
            </div>
          </div>
          <el-tag size="small" type="info" effect="plain">
            {{ row.group_name || 'default' }}
          </el-tag>
        </div>

        <div class="m-wl-rec-meta">
          <span>用户：<strong>{{ row.username }}</strong></span>
          <span class="m-num">{{ formatTime(row.created_at) }}</span>
        </div>

        <div class="m-wl-actions">
          <button
            type="button"
            class="m-action-btn is-danger"
            :disabled="deleting"
            @click="handleDeleteSingleRecord(row)"
          >
            删除记录
          </button>
          <button
            type="button"
            class="m-action-btn is-warn"
            :disabled="deleting"
            @click="handleForceDeleteCodeAllUsers(row)"
          >
            全用户强删该股
          </button>
        </div>
      </article>
    </MobileCardList>

    <!-- 筛选抽屉 -->
    <MobileBottomSheet v-model="filterSheetOpen" title="筛选自选股">
      <div class="m-sheet-form">
        <label class="m-field">
          <span class="m-field-label">股票代码 / 名称</span>
          <input
            v-model="draftFilter.keyword"
            type="text"
            class="m-input"
            placeholder="如 600519 或 茅台"
          />
        </label>

        <label class="m-field">
          <span class="m-field-label">用户</span>
          <select v-model="draftFilter.user_id" class="m-input">
            <option :value="null">全部用户</option>
            <option v-for="u in userOptions" :key="u.user_id" :value="u.user_id">
              {{ u.username }}（{{ u.watchlist_count }}条）
            </option>
          </select>
        </label>

        <label v-if="activeTab === 'records'" class="m-field">
          <span class="m-field-label">分组名称</span>
          <input
            v-model="draftFilter.group_name"
            type="text"
            class="m-input"
            placeholder="输入分组名"
          />
        </label>
      </div>
      <template #footer>
        <div class="m-sheet-footer-row">
          <button type="button" class="m-btn" @click="resetFilter">重置</button>
          <button type="button" class="m-btn m-btn--primary" @click="applyFilter">查询</button>
        </div>
      </template>
    </MobileBottomSheet>

    <!-- 按代码强制删除抽屉 -->
    <MobileBottomSheet v-model="forceSheetOpen" title="按代码强制删除自选股">
      <div class="m-sheet-form">
        <label class="m-field">
          <span class="m-field-label">股票代码 *</span>
          <textarea
            v-model="forceForm.codesText"
            rows="4"
            class="m-input m-textarea"
            placeholder="支持逗号、空格或换行分隔多个代码（如 600519、000001、00700）"
          />
        </label>

        <label class="m-field">
          <span class="m-field-label">作用范围</span>
          <select v-model="forceForm.user_id" class="m-input">
            <option :value="null">全部用户（全系统强制删除）</option>
            <option v-for="u in userOptions" :key="u.user_id" :value="u.user_id">
              仅用户：{{ u.username }}（{{ u.watchlist_count }}条）
            </option>
          </select>
        </label>

        <div class="m-warn-box">
          系统会自动兼容匹配 SH/SZ/BJ/HK 前缀及后缀格式；删除后不可恢复，请核对代码无误后再执行。
        </div>
      </div>
      <template #footer>
        <div class="m-sheet-footer-row">
          <button type="button" class="m-btn" @click="forceSheetOpen = false">取消</button>
          <button
            type="button"
            class="m-btn m-btn--danger"
            :disabled="deleting"
            @click="submitForceDelete"
          >
            {{ deleting ? '删除中...' : '确认强制删除' }}
          </button>
        </div>
      </template>
    </MobileBottomSheet>
  </div>
</template>

<style scoped>
.m-watchlist-page {
  gap: 10px;
}

.m-wl-stat-wrap :deep(.m-stat-strip) {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.m-wl-stat-wrap :deep(.m-stat-value) {
  font-size: 16px;
}

.m-wl-top-actions {
  display: flex;
  gap: 8px;
}

.m-grow-btn {
  flex: 1 1 auto;
}

.m-wl-tabs {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 4px;
  padding: 4px;
  border-radius: var(--m-radius-md);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
}

.m-wl-tab {
  min-height: 44px;
  padding: 0 12px;
  border: none;
  border-radius: var(--m-radius-sm);
  background: transparent;
  color: var(--m-muted);
  font-size: 14px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
}

.m-wl-tab.is-active {
  background: var(--m-surface);
  color: var(--m-brand);
  font-weight: 600;
  box-shadow: var(--m-shadow-sm);
}

.m-batch-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 12px;
  border-radius: var(--m-radius-md);
  border: 1px solid var(--m-rise);
  background: var(--m-rise-soft);
}

.m-batch-tip {
  font-size: 13px;
  color: var(--m-ink);
}

.m-wl-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.m-wl-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-wl-rec-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.m-check-btn {
  width: 44px;
  height: 44px;
  flex-shrink: 0;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
  color: #ffffff;
  font-size: 16px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}

.m-check-btn.is-checked {
  border-color: var(--m-brand);
  background: var(--m-brand);
}

.m-wl-stock {
  display: flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;
}

.m-wl-code {
  font-size: 15px;
  font-weight: 700;
  color: var(--m-ink);
}

.m-wl-name {
  font-size: 14px;
  color: var(--m-ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-wl-counts {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.m-wl-tags {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
}

.m-wl-tags-label {
  font-size: 12px;
  color: var(--m-muted);
}

.m-wl-users,
.m-wl-meta,
.m-wl-rec-meta {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12px;
  color: var(--m-muted);
}

.m-wl-actions {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  padding-top: 6px;
  border-top: 1px solid var(--m-divider);
}

.m-action-btn {
  min-height: 44px;
  min-width: 44px;
  padding: 0 10px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
  color: var(--m-ink);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}

.m-action-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.m-action-btn.is-brand {
  border-color: var(--m-brand);
  background: var(--m-brand-soft);
  color: var(--m-brand);
}

.m-action-btn.is-warn {
  border-color: var(--m-warn);
  background: var(--m-warn-soft);
  color: var(--m-warn);
}

.m-action-btn.is-danger {
  border-color: var(--m-rise);
  background: var(--m-rise-soft);
  color: var(--m-rise);
}

.m-sheet-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.m-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.m-field-label {
  font-size: 13px;
  font-weight: 500;
  color: var(--m-muted);
}

.m-input {
  width: 100%;
  min-height: 44px;
  padding: 8px 12px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface);
  color: var(--m-ink);
  font-size: 16px;
  box-sizing: border-box;
}

.m-textarea {
  min-height: 96px;
  resize: vertical;
}

.m-warn-box {
  padding: 10px 12px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-warn);
  background: var(--m-warn-soft);
  color: var(--m-ink);
  font-size: 12px;
  line-height: 1.5;
}

.m-sheet-footer-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}
</style>
