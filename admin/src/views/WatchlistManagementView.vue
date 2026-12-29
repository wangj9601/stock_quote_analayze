<template>
  <div class="watchlist-mgmt-page">
    <div class="page-head">
      <div>
        <h2 class="page-title">系统自选股管理</h2>
        <p class="page-sub">
          查看全系统用户自选股分布，支持按股票代码跨用户强制删除，以及按股票或明细记录批量删除。
        </p>
      </div>
      <div class="head-actions">
        <el-button type="danger" @click="openForceDeleteDialog()">按代码强制删除</el-button>
        <el-button @click="refreshAll">刷新</el-button>
      </div>
    </div>

    <!-- 统计概览 -->
    <div class="summary-strip">
      <div class="stat-pill">
        <span class="stat-label">去重股票数</span>
        <span class="stat-val">{{ summary.distinct_stocks }}</span>
      </div>
      <div class="stat-pill">
        <span class="stat-label">自选总记录</span>
        <span class="stat-val">{{ summary.total_records }}</span>
      </div>
      <div class="stat-pill">
        <span class="stat-label">涉及用户数</span>
        <span class="stat-val">{{ summary.distinct_users }}</span>
      </div>
    </div>

    <!-- 筛选栏 -->
    <el-card shadow="never" class="filter-card">
      <el-form :inline="true" size="small" class="filter-form" @submit.prevent="handleSearch">
        <el-form-item label="代码/名称">
          <el-input
            v-model="filters.keyword"
            placeholder="如 600519 或 茅台"
            clearable
            style="width: 180px"
            @keyup.enter="handleSearch"
            @clear="handleSearch"
          />
        </el-form-item>

        <el-form-item label="用户">
          <el-select
            v-model="filters.user_id"
            placeholder="全部用户"
            clearable
            filterable
            style="width: 180px"
            @change="handleSearch"
          >
            <el-option
              v-for="u in userOptions"
              :key="u.user_id"
              :label="`${u.username}（${u.watchlist_count}条）`"
              :value="u.user_id"
            />
          </el-select>
        </el-form-item>

        <el-form-item v-if="activeTab === 'records'" label="分组">
          <el-input
            v-model="filters.group_name"
            placeholder="分组名"
            clearable
            style="width: 140px"
            @keyup.enter="handleSearch"
            @clear="handleSearch"
          />
        </el-form-item>

        <el-form-item>
          <el-button type="primary" @click="handleSearch">查询</el-button>
          <el-button @click="handleReset">重置</el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <!-- 双视图：按股票汇总 / 按用户明细 -->
    <el-card shadow="never">
      <el-tabs v-model="activeTab" @tab-change="onTabChange">
        <el-tab-pane label="按股票汇总（推荐批量/强制删股）" name="stocks">
          <div class="table-toolbar">
            <el-button
              type="danger"
              size="small"
              :disabled="selectedStocks.length === 0"
              :loading="deleting"
              @click="handleBatchForceDeleteStocks"
            >
              批量强制删除选中股票（{{ selectedStocks.length }}）
            </el-button>
            <span class="toolbar-hint">
              {{ filters.user_id ? '当前已限定用户，删除仅作用于该用户' : '当前为全系统视图，删除将从所有用户自选股中强制移除' }}
            </span>
          </div>

          <el-table
            :data="stockItems"
            v-loading="loading"
            stripe
            size="small"
            style="width: 100%"
            @selection-change="onStockSelectionChange"
          >
            <el-table-column type="selection" width="46" />
            <el-table-column prop="stock_code" label="股票代码" width="120">
              <template #default="{ row }">
                <strong class="mono">{{ row.stock_code }}</strong>
              </template>
            </el-table-column>
            <el-table-column prop="stock_name" label="股票名称" width="130" show-overflow-tooltip>
              <template #default="{ row }">{{ row.stock_name || '--' }}</template>
            </el-table-column>
            <el-table-column label="用户数 / 记录数" width="140">
              <template #default="{ row }">
                <el-tag size="small" type="info">{{ row.user_count }} 人</el-tag>
                <span class="muted ml-2">{{ row.record_count }} 条</span>
              </template>
            </el-table-column>
            <el-table-column label="所属用户" min-width="200">
              <template #default="{ row }">
                <div class="tag-wrap">
                  <el-tag
                    v-for="u in row.usernames.slice(0, 6)"
                    :key="u"
                    size="small"
                    effect="plain"
                  >
                    {{ u }}
                  </el-tag>
                  <span v-if="row.usernames.length > 6" class="muted">
                    +{{ row.usernames.length - 6 }}
                  </span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="分组" min-width="140">
              <template #default="{ row }">
                <div class="tag-wrap">
                  <el-tag
                    v-for="g in row.groups.slice(0, 4)"
                    :key="g"
                    size="small"
                    type="info"
                    effect="plain"
                  >
                    {{ g }}
                  </el-tag>
                  <span v-if="row.groups.length > 4" class="muted">
                    +{{ row.groups.length - 4 }}
                  </span>
                </div>
              </template>
            </el-table-column>
            <el-table-column prop="latest_created_at" label="最近加入时间" width="165">
              <template #default="{ row }">
                <span class="mono muted">{{ formatTime(row.latest_created_at) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="160" fixed="right">
              <template #default="{ row }">
                <el-button link type="primary" size="small" @click="inspectStockRecords(row)">
                  查看明细
                </el-button>
                <el-button
                  link
                  type="danger"
                  size="small"
                  :disabled="deleting"
                  @click="handleForceDeleteSingleStock(row)"
                >
                  {{ filters.user_id ? '删除' : '强制全删' }}
                </el-button>
              </template>
            </el-table-column>
          </el-table>

          <div class="pager-bar">
            <el-pagination
              v-model:current-page="page"
              v-model:page-size="pageSize"
              :total="total"
              :page-sizes="[20, 50, 100, 200]"
              layout="total, sizes, prev, pager, next, jumper"
              @size-change="loadData"
              @current-change="loadData"
            />
          </div>
        </el-tab-pane>

        <el-tab-pane label="用户自选明细" name="records">
          <div class="table-toolbar">
            <el-button
              type="danger"
              size="small"
              :disabled="selectedRecords.length === 0"
              :loading="deleting"
              @click="handleBatchDeleteRecords"
            >
              批量删除选中记录（{{ selectedRecords.length }}）
            </el-button>
            <span class="toolbar-hint">
              可勾选多条明细精确删除，或点击行尾「全删该股」跨全部用户强制清除该股票
            </span>
          </div>

          <el-table
            :data="recordItems"
            v-loading="loading"
            stripe
            size="small"
            style="width: 100%"
            @selection-change="onRecordSelectionChange"
          >
            <el-table-column type="selection" width="46" />
            <el-table-column prop="id" label="ID" width="75" />
            <el-table-column prop="username" label="用户" width="130" show-overflow-tooltip />
            <el-table-column prop="stock_code" label="股票代码" width="120">
              <template #default="{ row }">
                <strong class="mono">{{ row.stock_code }}</strong>
              </template>
            </el-table-column>
            <el-table-column prop="stock_name" label="股票名称" width="130" show-overflow-tooltip>
              <template #default="{ row }">{{ row.stock_name || '--' }}</template>
            </el-table-column>
            <el-table-column prop="group_name" label="分组" min-width="130">
              <template #default="{ row }">
                <el-tag size="small" type="info" effect="plain">{{ row.group_name || 'default' }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="created_at" label="加入时间" width="165">
              <template #default="{ row }">
                <span class="mono muted">{{ formatTime(row.created_at) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="150" fixed="right">
              <template #default="{ row }">
                <el-button
                  link
                  type="danger"
                  size="small"
                  :disabled="deleting"
                  @click="handleDeleteSingleRecord(row)"
                >
                  删除
                </el-button>
                <el-button
                  link
                  type="warning"
                  size="small"
                  :disabled="deleting"
                  @click="handleForceDeleteCodeAllUsers(row.stock_code, row.stock_name)"
                >
                  全删该股
                </el-button>
              </template>
            </el-table-column>
          </el-table>

          <div class="pager-bar">
            <el-pagination
              v-model:current-page="page"
              v-model:page-size="pageSize"
              :total="total"
              :page-sizes="[20, 50, 100, 200]"
              layout="total, sizes, prev, pager, next, jumper"
              @size-change="loadData"
              @current-change="loadData"
            />
          </div>
        </el-tab-pane>
      </el-tabs>
    </el-card>

    <!-- 按代码强制删除弹窗 -->
    <el-dialog v-model="forceDialogVisible" title="按股票代码强制删除自选股" width="500px">
      <el-form label-width="90px" size="small">
        <el-form-item label="股票代码" required>
          <el-input
            v-model="forceForm.codesText"
            type="textarea"
            :rows="4"
            placeholder="输入一个或多个股票代码，支持逗号、空格或换行分隔（如 600519、000001、00700）"
          />
        </el-form-item>
        <el-form-item label="作用范围">
          <el-select
            v-model="forceForm.user_id"
            placeholder="全部用户（全系统强制删除）"
            clearable
            filterable
            style="width: 100%"
          >
            <el-option
              v-for="u in userOptions"
              :key="u.user_id"
              :label="`仅用户：${u.username}（${u.watchlist_count}条）`"
              :value="u.user_id"
            />
          </el-select>
        </el-form-item>
      </el-form>
      <el-alert
        type="warning"
        :closable="false"
        show-icon
        title="系统会自动兼容匹配 SH/SZ/BJ/HK 前缀及后缀格式；删除后不可恢复，请核对代码无误后再执行。"
      />
      <template #footer>
        <el-button @click="forceDialogVisible = false">取消</el-button>
        <el-button type="danger" :loading="deleting" @click="submitForceDelete">确认强制删除</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  watchlistAdminService,
  type WatchlistRecordItem,
  type WatchlistStockAggItem,
  type WatchlistSummary,
  type WatchlistUserOption,
} from '@/services/watchlistAdmin.service'

const activeTab = ref<'stocks' | 'records'>('stocks')
const loading = ref(false)
const deleting = ref(false)

const page = ref(1)
const pageSize = ref(50)
const total = ref(0)

const stockItems = ref<WatchlistStockAggItem[]>([])
const recordItems = ref<WatchlistRecordItem[]>([])
const selectedStocks = ref<WatchlistStockAggItem[]>([])
const selectedRecords = ref<WatchlistRecordItem[]>([])
const userOptions = ref<WatchlistUserOption[]>([])

const summary = reactive<WatchlistSummary>({
  total_records: 0,
  distinct_stocks: 0,
  distinct_users: 0,
})

const filters = reactive({
  keyword: '',
  user_id: null as number | null,
  group_name: '',
})

const forceDialogVisible = ref(false)
const forceForm = reactive({
  codesText: '',
  user_id: null as number | null,
})

function formatTime(raw: string | null | undefined): string {
  if (!raw) return '--'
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

async function loadUsers() {
  try {
    const res = await watchlistAdminService.listUsers()
    userOptions.value = res?.data?.items || []
  } catch (e) {
    console.warn('加载自选股用户列表失败', e)
  }
}

async function loadData() {
  loading.value = true
  selectedStocks.value = []
  selectedRecords.value = []
  try {
    const params = {
      keyword: filters.keyword.trim() || undefined,
      user_id: filters.user_id ?? undefined,
      group_name: activeTab.value === 'records' ? filters.group_name.trim() || undefined : undefined,
      page: page.value,
      page_size: pageSize.value,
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
    ElMessage.error(e?.response?.data?.detail || e?.message || '查询自选股失败')
  } finally {
    loading.value = false
  }
}

function handleSearch() {
  page.value = 1
  loadData()
}

function handleReset() {
  filters.keyword = ''
  filters.user_id = null
  filters.group_name = ''
  page.value = 1
  refreshAll()
}

function onTabChange() {
  page.value = 1
  loadData()
}

async function refreshAll() {
  await Promise.all([loadUsers(), loadData()])
}

function onStockSelectionChange(rows: WatchlistStockAggItem[]) {
  selectedStocks.value = rows
}

function onRecordSelectionChange(rows: WatchlistRecordItem[]) {
  selectedRecords.value = rows
}

function inspectStockRecords(row: WatchlistStockAggItem) {
  filters.keyword = row.stock_code
  activeTab.value = 'records'
  page.value = 1
  loadData()
}

function openForceDeleteDialog(prefillCode?: string) {
  forceForm.codesText = prefillCode || ''
  forceForm.user_id = filters.user_id ?? null
  forceDialogVisible.value = true
}

async function executeForceDelete(codes: string[], userId: number | null) {
  deleting.value = true
  try {
    const res = await watchlistAdminService.forceDeleteStocks({
      stock_codes: codes,
      user_id: userId,
    })
    ElMessage.success(res?.message || `已删除 ${res?.data?.deleted_count ?? 0} 条记录`)
    forceDialogVisible.value = false
    await refreshAll()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '强制删除失败')
  } finally {
    deleting.value = false
  }
}

async function submitForceDelete() {
  const codes = parseCodes(forceForm.codesText)
  if (!codes.length) {
    ElMessage.warning('请输入至少一个股票代码')
    return
  }
  const scopeDesc = forceForm.user_id
    ? `用户 #${forceForm.user_id}`
    : '系统全部用户'
  try {
    await ElMessageBox.confirm(
      `确认从【${scopeDesc}】的自选股中强制删除以下 ${codes.length} 只股票？\n${codes.join('、')}`,
      '强制删除确认',
      { type: 'warning', confirmButtonText: '确认删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  await executeForceDelete(codes, forceForm.user_id)
}

async function handleForceDeleteSingleStock(row: WatchlistStockAggItem) {
  const scopeDesc = filters.user_id
    ? `当前筛选用户`
    : `全部 ${row.user_count} 位用户`
  const label = `${row.stock_code}${row.stock_name ? ' ' + row.stock_name : ''}`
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

async function handleBatchForceDeleteStocks() {
  if (!selectedStocks.value.length) return
  const codes = selectedStocks.value.map((r) => r.stock_code)
  const totalRecs = selectedStocks.value.reduce((acc, r) => acc + r.record_count, 0)
  const scopeDesc = filters.user_id ? '当前筛选用户' : '系统全部用户'
  try {
    await ElMessageBox.confirm(
      `确认从【${scopeDesc}】的自选股中批量强制删除已选的 ${codes.length} 只股票（合计约 ${totalRecs} 条记录）？\n${codes.slice(0, 10).join('、')}${codes.length > 10 ? ' 等' : ''}`,
      '批量强制删除确认',
      { type: 'warning', confirmButtonText: '确认删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  await executeForceDelete(codes, filters.user_id ?? null)
}

async function handleForceDeleteCodeAllUsers(code: string, name?: string) {
  const label = `${code}${name ? ' ' + name : ''}`
  try {
    await ElMessageBox.confirm(
      `确认从【系统全部用户】的自选股中强制删除 ${label}？删除后不可恢复。`,
      '全系统强制删除确认',
      { type: 'warning', confirmButtonText: '确认全删', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  await executeForceDelete([code], null)
}

async function handleDeleteSingleRecord(row: WatchlistRecordItem) {
  try {
    await ElMessageBox.confirm(
      `确认删除用户 ${row.username} 的自选股 ${row.stock_code} ${row.stock_name || ''}（分组：${row.group_name}）？`,
      '删除确认',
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
    ElMessage.error(e?.response?.data?.detail || e?.message || '删除失败')
  } finally {
    deleting.value = false
  }
}

async function handleBatchDeleteRecords() {
  if (!selectedRecords.value.length) return
  const ids = selectedRecords.value.map((r) => r.id)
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
  refreshAll()
})
</script>

<style scoped>
.watchlist-mgmt-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.page-title {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
}
.page-sub {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.head-actions {
  display: flex;
  gap: 8px;
}
.summary-strip {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 220px));
  gap: 10px;
}
.stat-pill {
  border: 1px solid var(--el-border-color-light);
  border-radius: 8px;
  padding: 10px 14px;
  background: var(--el-bg-color);
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.stat-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.stat-val {
  font-size: 20px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.filter-form {
  display: flex;
  flex-wrap: wrap;
  row-gap: 4px;
}
.table-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}
.toolbar-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.tag-wrap {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  align-items: center;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-variant-numeric: tabular-nums;
}
.muted {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.ml-2 {
  margin-left: 6px;
}
.pager-bar {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}
</style>
