<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { storeToRefs } from 'pinia'
import dayjs from 'dayjs'
import { ElMessage } from 'element-plus'
import { useLogsStore, type LogsTab } from '@/stores/logs'
import type {
  AnyLogEntry,
  AppLogEntry,
  HistoricalCollectLogEntry,
  LogEntry,
  LogFilter,
  OperationLogEntry,
  RealtimeCollectLogEntry,
} from '@/types/logs.types'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import MobileCardList from '@/mobile/components/MobileCardList.vue'
import MobileFilterBar, { type MobileFilterQuickItem } from '@/mobile/components/MobileFilterBar.vue'
import MobileStatStrip, { type MobileStatItem } from '@/mobile/components/MobileStatStrip.vue'

const LOG_CATEGORY_ITEMS: MobileFilterQuickItem[] = [
  { value: 'historical_collect', label: '历史采集' },
  { value: 'realtime_collect', label: '实时行情' },
  { value: 'operation', label: '操作日志' },
  { value: 'app', label: '应用日志' },
]

const STATUS_TEXT_MAP: Record<string, string> = {
  success: '成功',
  error: '失败',
  partial_success: '部分成功',
  pending: '待处理',
  running: '运行中',
}

const COLLECT_SOURCE_MAP: Record<string, string> = {
  akshare: 'akshare',
  tushare: 'tushare',
  other: '其他',
}

const logsStore = useLogsStore()
const {
  loading,
  error,
  filters,
  pagination,
  stats,
  filteredLogs,
  currentTab,
  appLogFiles,
} = storeToRefs(logsStore)

const {
  fetchStats,
  updateFilters,
  updatePagination,
  switchTab,
  loadLogs,
  refresh,
} = logsStore

const filterSheetOpen = ref(false)
const detailSheetOpen = ref(false)
const selectedLog = ref<AnyLogEntry | null>(null)
const copying = ref(false)

const draftFilter = reactive<{
  level: string
  startDate: string
  endDate: string
  keyword: string
  sourceFile: string
}>({
  level: 'all',
  startDate: '',
  endDate: '',
  keyword: '',
  sourceFile: '',
})

function syncDraftFromStore(): void {
  draftFilter.level = filters.value.level || (currentTab.value === 'app' ? 'WARNING,ERROR' : 'all')
  draftFilter.startDate = filters.value.startDate || ''
  draftFilter.endDate = filters.value.endDate || ''
  draftFilter.keyword = filters.value.keyword || ''
  draftFilter.sourceFile = filters.value.sourceFile || ''
}

function isCollectLogEntry(
  log: AnyLogEntry
): log is HistoricalCollectLogEntry | RealtimeCollectLogEntry {
  return 'operation_type' in log && 'operation_desc' in log && 'created_at' in log
}

function isOperationLogEntry(log: AnyLogEntry): log is OperationLogEntry {
  return 'log_type' in log && 'log_message' in log && 'log_time' in log
}

function isAppLogEntry(log: AnyLogEntry): log is AppLogEntry {
  return 'source_file' in log && 'logger' in log && 'message' in log && 'timestamp' in log
}

function isLegacyLogEntry(log: AnyLogEntry): log is LogEntry {
  return 'timestamp' in log && 'level' in log && 'source' in log && 'message' in log
}

function formatDateTime(ts?: string | null): string {
  if (!ts) return '—'
  const d = dayjs(ts)
  return d.isValid() ? d.format('YYYY-MM-DD HH:mm:ss') : ts
}

function formatBytes(n?: number): string {
  if (!n) return '0 B'
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / (1024 * 1024)).toFixed(1)} MB`
}

function formatSuccessRate(rate?: number): number {
  if (rate === undefined || rate === null) return 0
  return Math.round(rate * 100)
}

function getStatusText(status?: string): string {
  if (!status) return '—'
  return STATUS_TEXT_MAP[status] || status
}

function getStatusTagType(
  status?: string
): 'primary' | 'success' | 'warning' | 'info' | 'danger' {
  if (status === 'success') return 'success'
  if (status === 'error') return 'danger'
  if (status === 'partial_success') return 'warning'
  return 'info'
}

function getLevelTagType(
  level?: string
): 'primary' | 'success' | 'warning' | 'info' | 'danger' {
  if (level === 'ERROR') return 'danger'
  if (level === 'WARNING') return 'warning'
  return 'info'
}

function getCollectSourceText(source?: string): string {
  if (!source) return '其他'
  return COLLECT_SOURCE_MAP[source] || source || '其他'
}

const statItems = computed<MobileStatItem[]>(() => {
  const s = stats.value
  if (currentTab.value === 'app') {
    const warnCount = s?.warning ?? 0
    const errCount = s?.error ?? 0
    return [
      { key: 'total', label: '匹配条数', value: s?.total ?? 0, tone: 'brand', clickable: false },
      {
        key: 'warning',
        label: '警告',
        value: warnCount,
        tone: warnCount > 0 ? 'warn' : 'neutral',
        clickable: false,
      },
      {
        key: 'error',
        label: '错误',
        value: errCount,
        tone: errCount > 0 ? 'rise' : 'neutral',
        clickable: false,
      },
      {
        key: 'bytes',
        label: '已扫描字节',
        value: formatBytes(s?.bytesRead),
        tone: 'neutral',
        clickable: false,
      },
    ]
  }

  const errCount = s?.error ?? 0
  return [
    { key: 'total', label: '总日志数', value: s?.total ?? 0, tone: 'brand', clickable: false },
    { key: 'success', label: '成功日志', value: s?.success ?? 0, tone: 'fall', clickable: false },
    {
      key: 'error',
      label: '错误日志',
      value: errCount,
      tone: errCount > 0 ? 'rise' : 'neutral',
      clickable: false,
    },
    {
      key: 'rate',
      label: '成功率',
      value: `${formatSuccessRate(s?.successRate)}%`,
      tone: 'neutral',
      clickable: false,
    },
  ]
})

const activeFilterCount = computed(() => {
  let count = 0
  const f = filters.value
  if (currentTab.value === 'app') {
    if (f.level && f.level !== 'WARNING,ERROR') count += 1
    if (f.sourceFile) count += 1
    if (f.keyword?.trim()) count += 1
  } else {
    if (f.level && f.level !== 'all') count += 1
    if (f.startDate) count += 1
    if (f.endDate) count += 1
    if (f.keyword?.trim()) count += 1
  }
  return count
})

interface NormalizedCardView {
  key: string
  timestamp: string
  badgeText: string
  badgeType: 'primary' | 'success' | 'warning' | 'info' | 'danger'
  sourceLabel: string
  metaText: string
  message: string
  hasExtraError: boolean
}

function normalizeCard(entry: AnyLogEntry, index: number): NormalizedCardView {
  if (
    (currentTab.value === 'historical_collect' || currentTab.value === 'realtime_collect') &&
    isCollectLogEntry(entry)
  ) {
    return {
      key: `collect-${entry.id}-${index}`,
      timestamp: formatDateTime(entry.created_at),
      badgeText: getStatusText(entry.status),
      badgeType: getStatusTagType(entry.status),
      sourceLabel: `${entry.operation_type} · ${getCollectSourceText(entry.collect_source)}`,
      metaText: `影响 ${entry.affected_rows} 行`,
      message: entry.operation_desc || entry.error_message || '—',
      hasExtraError: Boolean(entry.error_message),
    }
  }

  if (currentTab.value === 'operation' && isOperationLogEntry(entry)) {
    return {
      key: `op-${entry.id}-${index}`,
      timestamp: formatDateTime(entry.log_time),
      badgeText: getStatusText(entry.log_status),
      badgeType: getStatusTagType(entry.log_status),
      sourceLabel: entry.log_type,
      metaText: `影响 ${entry.affected_count} 条`,
      message: entry.log_message || entry.error_info || '—',
      hasExtraError: Boolean(entry.error_info),
    }
  }

  if (currentTab.value === 'app' && isAppLogEntry(entry)) {
    return {
      key: `app-${entry.id}-${index}`,
      timestamp: formatDateTime(entry.timestamp),
      badgeText: entry.level,
      badgeType: getLevelTagType(entry.level),
      sourceLabel: entry.source_file,
      metaText: entry.logger || '—',
      message: entry.message || '—',
      hasExtraError: false,
    }
  }

  if (isLegacyLogEntry(entry)) {
    return {
      key: `log-${entry.id}-${index}`,
      timestamp: formatDateTime(entry.timestamp),
      badgeText: entry.level,
      badgeType: getLevelTagType(entry.level),
      sourceLabel: entry.source || '—',
      metaText: entry.collect_source || '',
      message: entry.message || '—',
      hasExtraError: Boolean(entry.details),
    }
  }

  return {
    key: `raw-${index}`,
    timestamp: '—',
    badgeText: '日志',
    badgeType: 'info',
    sourceLabel: currentTab.value,
    metaText: '',
    message: JSON.stringify(entry),
    hasExtraError: false,
  }
}

interface NormalizedCardItem {
  entry: AnyLogEntry
  view: NormalizedCardView
}

const normalizedLogs = computed<NormalizedCardItem[]>(() =>
  filteredLogs.value.map((entry, idx) => ({
    entry,
    view: normalizeCard(entry, idx),
  }))
)

interface DetailField {
  label: string
  value: string
  code?: boolean
}

const selectedDetailFields = computed<DetailField[]>(() => {
  const row = selectedLog.value
  if (!row) return []

  if (
    (currentTab.value === 'historical_collect' || currentTab.value === 'realtime_collect') &&
    isCollectLogEntry(row)
  ) {
    return [
      { label: 'ID', value: String(row.id), code: true },
      { label: '操作类型', value: row.operation_type || '—' },
      { label: '采集来源', value: getCollectSourceText(row.collect_source) },
      { label: '状态', value: getStatusText(row.status) },
      { label: '影响行数', value: String(row.affected_rows), code: true },
      { label: '创建时间', value: formatDateTime(row.created_at), code: true },
    ]
  }

  if (currentTab.value === 'operation' && isOperationLogEntry(row)) {
    return [
      { label: 'ID', value: String(row.id), code: true },
      { label: '日志类型', value: row.log_type || '—' },
      { label: '状态', value: getStatusText(row.log_status) },
      { label: '影响数量', value: String(row.affected_count), code: true },
      { label: '日志时间', value: formatDateTime(row.log_time), code: true },
    ]
  }

  if (currentTab.value === 'app' && isAppLogEntry(row)) {
    const fields: DetailField[] = [
      { label: '时间', value: formatDateTime(row.timestamp), code: true },
      { label: '级别', value: row.level || '—' },
      { label: '来源文件', value: row.source_file || '—', code: true },
      { label: 'Logger', value: row.logger || '—', code: true },
    ]
    if (row.location) {
      fields.push({ label: '位置', value: row.location, code: true })
    }
    return fields
  }

  if (isLegacyLogEntry(row)) {
    const fields: DetailField[] = [
      { label: 'ID', value: String(row.id), code: true },
      { label: '时间', value: formatDateTime(row.timestamp), code: true },
      { label: '级别', value: row.level },
      { label: '来源', value: row.source || '—' },
    ]
    if (row.user_id !== undefined) {
      fields.push({ label: '用户ID', value: String(row.user_id), code: true })
    }
    if (row.ip_address) {
      fields.push({ label: 'IP地址', value: row.ip_address, code: true })
    }
    return fields
  }

  return []
})

const selectedPrimaryText = computed(() => {
  const row = selectedLog.value
  if (!row) return ''
  if (
    (currentTab.value === 'historical_collect' || currentTab.value === 'realtime_collect') &&
    isCollectLogEntry(row)
  ) {
    return row.operation_desc || ''
  }
  if (currentTab.value === 'operation' && isOperationLogEntry(row)) {
    return row.log_message || ''
  }
  if (currentTab.value === 'app' && isAppLogEntry(row)) {
    return row.message || ''
  }
  if (isLegacyLogEntry(row)) {
    return row.message || ''
  }
  return JSON.stringify(row, null, 2)
})

const selectedRawTrace = computed(() => {
  const row = selectedLog.value
  if (!row) return ''
  if (
    (currentTab.value === 'historical_collect' || currentTab.value === 'realtime_collect') &&
    isCollectLogEntry(row)
  ) {
    return row.error_message || ''
  }
  if (currentTab.value === 'operation' && isOperationLogEntry(row)) {
    return row.error_info || ''
  }
  if (isLegacyLogEntry(row)) {
    return row.details || ''
  }
  return ''
})

function handleCategoryChange(nextTab: string): void {
  switchTab(nextTab as LogsTab)
  syncDraftFromStore()
}

function openFilterSheet(): void {
  syncDraftFromStore()
  filterSheetOpen.value = true
}

function applyFilterSheet(): void {
  const next: Partial<LogFilter> = {
    level: draftFilter.level || (currentTab.value === 'app' ? 'WARNING,ERROR' : 'all'),
    startDate: draftFilter.startDate || null,
    endDate: draftFilter.endDate || null,
    keyword: draftFilter.keyword.trim(),
    sourceFile: currentTab.value === 'app' ? draftFilter.sourceFile || null : null,
  }
  filterSheetOpen.value = false
  updateFilters(next)
}

function resetFilterSheet(): void {
  if (currentTab.value === 'app') {
    const yesterday = dayjs().subtract(1, 'day').format('YYYY-MM-DD')
    const today = dayjs().format('YYYY-MM-DD')
    draftFilter.level = 'WARNING,ERROR'
    draftFilter.startDate = yesterday
    draftFilter.endDate = today
    draftFilter.keyword = ''
    draftFilter.sourceFile = ''
    filterSheetOpen.value = false
    updateFilters({
      type: 'app',
      level: 'WARNING,ERROR',
      startDate: yesterday,
      endDate: today,
      collect_source: null,
      keyword: '',
      sourceFile: null,
    })
  } else {
    draftFilter.level = 'all'
    draftFilter.startDate = ''
    draftFilter.endDate = ''
    draftFilter.keyword = ''
    draftFilter.sourceFile = ''
    filterSheetOpen.value = false
    updateFilters({
      type: 'all',
      level: 'all',
      startDate: null,
      endDate: null,
      collect_source: null,
      keyword: '',
      sourceFile: null,
    })
  }
}

function openLogDetail(entry: AnyLogEntry): void {
  selectedLog.value = entry
  detailSheetOpen.value = true
}

function handlePageChange(nextPage: number): void {
  updatePagination(nextPage, pagination.value.pageSize)
}

function buildCopyPayload(): string {
  const lines = selectedDetailFields.value.map((f) => `${f.label}: ${f.value}`)
  if (selectedPrimaryText.value) {
    lines.push('', '消息 / 描述:', selectedPrimaryText.value)
  }
  if (selectedRawTrace.value) {
    lines.push('', '错误详情 / 堆栈:', selectedRawTrace.value)
  }
  return lines.join('\n')
}

async function copyTextToClipboard(text: string): Promise<boolean> {
  if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      // Fallback to textarea below
    }
  }

  if (typeof document === 'undefined') return false
  const textarea = document.createElement('textarea')
  textarea.value = text
  textarea.setAttribute('readonly', 'true')
  textarea.style.position = 'fixed'
  textarea.style.top = '-9999px'
  textarea.style.left = '-9999px'
  document.body.appendChild(textarea)
  textarea.select()
  textarea.setSelectionRange(0, textarea.value.length)
  let ok = false
  try {
    ok = document.execCommand('copy')
  } catch {
    ok = false
  } finally {
    document.body.removeChild(textarea)
  }
  return ok
}

async function handleCopyDetail(): Promise<void> {
  const payload = buildCopyPayload()
  if (!payload) return
  copying.value = true
  try {
    const ok = await copyTextToClipboard(payload)
    if (ok) {
      ElMessage.success('日志详情已复制到剪贴板')
    } else {
      ElMessage.error('复制失败，请长按文本手动复制')
    }
  } finally {
    copying.value = false
  }
}

onMounted(() => {
  syncDraftFromStore()
  loadLogs()
  fetchStats()
})
</script>

<template>
  <div class="m-page m-logs-page">
    <MobileStatStrip
      :items="statItems"
      :loading="loading && !stats"
      :columns="4"
    />

    <div class="m-logs-toolbar">
      <div class="m-logs-filter-wrap">
        <MobileFilterBar
          :quick-items="LOG_CATEGORY_ITEMS"
          :model-value="currentTab"
          :filter-count="activeFilterCount"
          @update:model-value="handleCategoryChange"
          @open-filter="openFilterSheet"
        />
      </div>
      <button
        type="button"
        class="m-btn m-logs-refresh-btn"
        :disabled="loading"
        aria-label="刷新日志"
        @click="refresh"
      >
        {{ loading ? '刷新中' : '刷新' }}
      </button>
    </div>

    <div v-if="error && filteredLogs.length > 0" class="m-card m-logs-err-banner" role="alert">
      <span class="m-logs-err-msg">{{ error }}</span>
      <button type="button" class="m-btn" @click="refresh">重试</button>
    </div>

    <MobileCardList
      :loading="loading"
      :error="filteredLogs.length ? '' : error || ''"
      :empty="!filteredLogs.length"
      empty-text="当前条件下暂无日志记录"
      :page="pagination.current"
      :page-size="pagination.pageSize"
      :total="pagination.total"
      @retry="refresh"
      @page-change="handlePageChange"
    >
      <button
        v-for="item in normalizedLogs"
        :key="item.view.key"
        type="button"
        class="m-card m-log-card"
        @click="openLogDetail(item.entry)"
      >
        <div class="m-log-card-head">
          <span class="m-log-time m-num">{{ item.view.timestamp }}</span>
          <el-tag size="small" :type="item.view.badgeType">
            {{ item.view.badgeText }}
          </el-tag>
        </div>

        <div class="m-log-card-source">
          <span class="m-log-source-text m-code">{{ item.view.sourceLabel }}</span>
          <span v-if="item.view.metaText" class="m-log-meta m-num">
            {{ item.view.metaText }}
          </span>
        </div>

        <p class="m-log-msg">{{ item.view.message }}</p>

        <div v-if="item.view.hasExtraError" class="m-log-err-hint">
          含错误详情 · 点击查看与复制
        </div>
      </button>
    </MobileCardList>

    <!-- 筛选条件抽屉 -->
    <MobileBottomSheet v-model="filterSheetOpen" title="筛选系统日志">
      <div class="m-logs-form">
        <label class="m-logs-field">
          <span>日志级别 / 状态</span>
          <select v-model="draftFilter.level" class="m-logs-input" aria-label="日志级别">
            <option v-if="currentTab === 'app'" value="WARNING,ERROR">警告 + 错误</option>
            <option value="all">全部</option>
            <option value="INFO">信息 (INFO)</option>
            <option value="WARNING">警告 (WARNING)</option>
            <option value="ERROR">错误 (ERROR)</option>
            <option value="DEBUG">调试 (DEBUG)</option>
          </select>
        </label>

        <label v-if="currentTab === 'app'" class="m-logs-field">
          <span>来源文件</span>
          <select v-model="draftFilter.sourceFile" class="m-logs-input" aria-label="来源文件">
            <option value="">全部白名单文件</option>
            <option v-for="file in appLogFiles" :key="file.name" :value="file.name">
              {{ file.name }}
            </option>
          </select>
        </label>

        <div class="m-logs-date-row">
          <label class="m-logs-field">
            <span>开始日期</span>
            <input
              v-model="draftFilter.startDate"
              type="date"
              class="m-logs-input"
              aria-label="开始日期"
            />
          </label>
          <label class="m-logs-field">
            <span>结束日期</span>
            <input
              v-model="draftFilter.endDate"
              type="date"
              class="m-logs-input"
              aria-label="结束日期"
            />
          </label>
        </div>

        <label class="m-logs-field">
          <span>关键词搜索</span>
          <input
            v-model="draftFilter.keyword"
            type="search"
            class="m-logs-input"
            placeholder="输入关键词搜索日志内容"
            aria-label="关键词搜索"
            @keyup.enter="applyFilterSheet"
          />
        </label>
      </div>

      <template #footer>
        <div class="m-logs-sheet-footer">
          <button type="button" class="m-btn" @click="resetFilterSheet">重置</button>
          <button type="button" class="m-btn m-btn--primary" @click="applyFilterSheet">
            应用筛选
          </button>
        </div>
      </template>
    </MobileBottomSheet>

    <!-- 日志详情抽屉 -->
    <MobileBottomSheet v-model="detailSheetOpen" title="日志详情" full-height>
      <div v-if="selectedLog" class="m-logs-detail">
        <dl class="m-logs-kv">
          <template v-for="field in selectedDetailFields" :key="field.label">
            <dt>{{ field.label }}</dt>
            <dd :class="{ 'm-code': field.code }">{{ field.value }}</dd>
          </template>
        </dl>

        <div v-if="selectedPrimaryText" class="m-logs-block">
          <h4 class="m-logs-block-title">消息 / 操作描述</h4>
          <pre class="m-logs-pre">{{ selectedPrimaryText }}</pre>
        </div>

        <div v-if="selectedRawTrace" class="m-logs-block">
          <h4 class="m-logs-block-title is-error">错误详情 / 堆栈</h4>
          <pre class="m-logs-pre is-error">{{ selectedRawTrace }}</pre>
        </div>
      </div>

      <template #footer>
        <div class="m-logs-sheet-footer">
          <button type="button" class="m-btn" @click="detailSheetOpen = false">关闭</button>
          <button
            type="button"
            class="m-btn m-btn--primary"
            :disabled="copying"
            @click="handleCopyDetail"
          >
            {{ copying ? '复制中…' : '一键复制' }}
          </button>
        </div>
      </template>
    </MobileBottomSheet>
  </div>
</template>

<style scoped>
.m-logs-page {
  gap: 10px;
}

.m-logs-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  max-width: 100%;
}

.m-logs-filter-wrap {
  flex: 1 1 auto;
  min-width: 0;
}

.m-logs-refresh-btn {
  flex-shrink: 0;
  min-width: 56px;
  min-height: 44px;
  padding: 0 12px;
}

.m-logs-err-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  border-color: var(--m-rise);
  background: var(--m-rise-soft);
}

.m-logs-err-msg {
  font-size: 13px;
  color: var(--m-rise);
  word-break: break-word;
}

.m-log-card {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 6px;
  width: 100%;
  min-height: 44px;
  text-align: left;
  cursor: pointer;
  color: var(--m-ink);
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.m-log-card:active {
  background: var(--m-surface-2);
}

.m-log-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-log-time {
  font-size: 12px;
  color: var(--m-muted);
}

.m-log-card-source {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
}

.m-log-source-text {
  font-weight: 600;
  color: var(--m-brand);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-log-meta {
  flex-shrink: 0;
  color: var(--m-muted);
}

.m-log-msg {
  margin: 0;
  font-size: 13px;
  line-height: 1.45;
  color: var(--m-ink);
  word-break: break-word;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.m-log-err-hint {
  font-size: 11px;
  font-weight: 500;
  color: var(--m-rise);
}

.m-logs-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.m-logs-date-row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.m-logs-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13px;
  font-weight: 500;
  color: var(--m-muted);
}

.m-logs-input {
  width: 100%;
  min-height: 44px;
  padding: 0 12px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface);
  color: var(--m-ink);
  font-size: 16px;
}

.m-logs-sheet-footer {
  display: flex;
  gap: 10px;
}

.m-logs-sheet-footer .m-btn {
  flex: 1 1 0;
  min-height: 44px;
}

.m-logs-detail {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.m-logs-kv {
  display: grid;
  grid-template-columns: 78px 1fr;
  gap: 6px 10px;
  margin: 0;
  padding: 10px 12px;
  border-radius: var(--m-radius-md);
  border: 1px solid var(--m-divider);
  background: var(--m-surface-2);
  font-size: 13px;
}

.m-logs-kv dt {
  color: var(--m-muted);
}

.m-logs-kv dd {
  margin: 0;
  word-break: break-all;
}

.m-logs-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.m-logs-block-title {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--m-ink);
}

.m-logs-block-title.is-error {
  color: var(--m-rise);
}

.m-logs-pre {
  margin: 0;
  padding: 10px 12px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
  color: var(--m-ink);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 260px;
  overflow: auto;
}

.m-logs-pre.is-error {
  border-color: var(--m-rise);
  background: var(--m-rise-soft);
}
</style>
