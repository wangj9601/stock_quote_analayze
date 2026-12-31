<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { apiService } from '@/services/api'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import MobileCardList from '@/mobile/components/MobileCardList.vue'
import MobileFilterBar, { type MobileFilterQuickItem } from '@/mobile/components/MobileFilterBar.vue'
import MobileStatStrip, { type MobileStatItem } from '@/mobile/components/MobileStatStrip.vue'

interface ToolBreakdownItem {
  tool_name: string
  status: string
  count: number
  avg_duration_ms: number
}

interface AgentStatsResponse {
  days?: number
  enabled: boolean
  configured: boolean
  model: string
  conversations: number
  assistant_messages: number
  prompt_tokens: number
  completion_tokens: number
  avg_latency_ms: number
  feedback_up: number
  feedback_down: number
  tool_breakdown: ToolBreakdownItem[]
}

interface AgentLogItem {
  id: number
  conversation_id: string
  user_id: number
  tool_name: string
  args_json: Record<string, unknown> | null
  status: string
  duration_ms: number | null
  error_message: string | null
  created_at: string
}

const DAY_OPTIONS = [
  { value: 1, label: '1天' },
  { value: 7, label: '7天' },
  { value: 30, label: '30天' },
] as const

const STATUS_QUICK_ITEMS: MobileFilterQuickItem[] = [
  { value: '', label: '全部状态' },
  { value: 'ok', label: 'ok' },
  { value: 'error', label: 'error' },
  { value: 'timeout', label: 'timeout' },
]

const PAGE_SIZE = 20

const days = ref<1 | 7 | 30>(7)
const statsLoading = ref(false)
const statsError = ref('')
const logsLoading = ref(false)
const logsError = ref('')
const refreshing = ref(false)
const statsLoadedOnce = ref(false)

const stats = reactive<AgentStatsResponse>({
  enabled: false,
  configured: false,
  model: '',
  conversations: 0,
  assistant_messages: 0,
  prompt_tokens: 0,
  completion_tokens: 0,
  avg_latency_ms: 0,
  feedback_up: 0,
  feedback_down: 0,
  tool_breakdown: [],
})

const logs = ref<AgentLogItem[]>([])
const page = ref(1)

const filterStatus = ref('')
const filterTool = ref('')
const filterUserId = ref('')
const filterKeyword = ref('')

const filterSheetOpen = ref(false)
const draftFilter = reactive({
  status: '',
  tool: '',
  userId: '',
  keyword: '',
})

const detailSheetOpen = ref(false)
const selectedLog = ref<AgentLogItem | null>(null)
const copying = ref(false)

function formatCompact(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`
  if (n >= 10_000) return `${(n / 1_000).toFixed(1)}K`
  return n.toLocaleString()
}

function formatDuration(ms?: number | null): string {
  if (ms === null || ms === undefined) return '—'
  if (ms < 1000) return `${ms}ms`
  return `${(ms / 1000).toFixed(2)}s`
}

function getStatusTagType(status?: string): 'success' | 'danger' | 'warning' | 'info' {
  if (status === 'ok') return 'success'
  if (status === 'timeout') return 'warning'
  if (status === 'error') return 'danger'
  return 'info'
}

const statItems = computed<MobileStatItem[]>(() => {
  const totalToolCalls = stats.tool_breakdown.reduce((sum, item) => sum + (item.count || 0), 0)
  const okToolCalls = stats.tool_breakdown
    .filter((item) => item.status === 'ok')
    .reduce((sum, item) => sum + (item.count || 0), 0)
  const errToolCalls = Math.max(0, totalToolCalls - okToolCalls)
  const successRateText =
    totalToolCalls > 0 ? `${((okToolCalls / totalToolCalls) * 100).toFixed(1)}%` : '—'
  const totalTokens = (stats.prompt_tokens || 0) + (stats.completion_tokens || 0)
  const ready = stats.enabled && stats.configured

  return [
    {
      key: 'calls',
      label: '会话 / 回复',
      value: `${stats.conversations} / ${stats.assistant_messages}`,
      hint: `${stats.model || '—'} · ${ready ? '已启用' : '未就绪'}`,
      tone: ready ? 'brand' : 'warn',
      clickable: false,
    },
    {
      key: 'tools',
      label: '工具调用 / 成功率',
      value: `${totalToolCalls} · ${successRateText}`,
      hint: `异常 ${errToolCalls} 次`,
      tone: errToolCalls > 0 ? 'warn' : 'fall',
      clickable: false,
    },
    {
      key: 'latency',
      label: '平均耗时',
      value: `${(Number(stats.avg_latency_ms || 0) / 1000).toFixed(2)}s`,
      hint: `反馈 +${stats.feedback_up} / -${stats.feedback_down}`,
      tone: 'neutral',
      clickable: false,
    },
    {
      key: 'tokens',
      label: 'Token 消耗',
      value: formatCompact(totalTokens),
      hint: `入 ${formatCompact(stats.prompt_tokens || 0)} / 出 ${formatCompact(stats.completion_tokens || 0)}`,
      tone: 'brand',
      clickable: false,
    },
  ]
})

const activeFilterCount = computed(() => {
  let count = 0
  if (filterStatus.value) count += 1
  if (filterTool.value.trim()) count += 1
  if (filterUserId.value.trim()) count += 1
  if (filterKeyword.value.trim()) count += 1
  return count
})

const visibleLogs = computed(() => {
  const uidQuery = filterUserId.value.trim()
  const kw = filterKeyword.value.trim().toLowerCase()
  return logs.value.filter((item) => {
    if (uidQuery && String(item.user_id) !== uidQuery) {
      return false
    }
    if (kw) {
      const hay = [
        item.tool_name,
        item.conversation_id,
        item.error_message || '',
        JSON.stringify(item.args_json || {}),
      ]
        .join(' ')
        .toLowerCase()
      if (!hay.includes(kw)) return false
    }
    return true
  })
})

const pagedLogs = computed(() => {
  const start = (page.value - 1) * PAGE_SIZE
  return visibleLogs.value.slice(start, start + PAGE_SIZE)
})

const knownToolNames = computed(() => {
  const set = new Set<string>()
  stats.tool_breakdown.forEach((b) => {
    if (b.tool_name) set.add(b.tool_name)
  })
  logs.value.forEach((l) => {
    if (l.tool_name) set.add(l.tool_name)
  })
  return Array.from(set).sort()
})

function summarizeArgsOrError(item: AgentLogItem): string {
  if (item.error_message) return item.error_message
  const text = JSON.stringify(item.args_json || {})
  return text === '{}' ? '无调用参数' : text
}

async function loadStats(): Promise<void> {
  statsLoading.value = true
  statsError.value = ''
  try {
    const res = await apiService.get<Record<string, any>>('/agent/stats', {
      params: { days: days.value },
    })
    const data = res && typeof res === 'object' && 'data' in res && res.data ? res.data : res
    Object.assign(stats, data)
    statsLoadedOnce.value = true
  } catch (err: any) {
    statsError.value = err?.response?.data?.detail || err?.message || '加载 Agent 统计失败'
  } finally {
    statsLoading.value = false
  }
}

async function loadLogs(): Promise<void> {
  logsLoading.value = true
  logsError.value = ''
  try {
    const params: Record<string, unknown> = { limit: 100 }
    if (filterTool.value.trim()) params.tool_name = filterTool.value.trim()
    if (filterStatus.value) params.status = filterStatus.value
    const res = await apiService.get<AgentLogItem[] | { data?: AgentLogItem[] }>('/agent/logs', {
      params,
    })
    logs.value = Array.isArray(res) ? res : Array.isArray(res?.data) ? res.data : []
    page.value = 1
  } catch (err: any) {
    logsError.value = err?.response?.data?.detail || err?.message || '加载工具审计日志失败'
  } finally {
    logsLoading.value = false
  }
}

async function loadAll(): Promise<void> {
  refreshing.value = true
  try {
    await Promise.allSettled([loadStats(), loadLogs()])
  } finally {
    refreshing.value = false
  }
}

function selectDays(nextDays: 1 | 7 | 30): void {
  if (days.value === nextDays) return
  days.value = nextDays
  void loadAll()
}

function handleQuickStatusChange(nextStatus: string): void {
  filterStatus.value = nextStatus
  void loadLogs()
}

function openFilterSheet(): void {
  draftFilter.status = filterStatus.value
  draftFilter.tool = filterTool.value
  draftFilter.userId = filterUserId.value
  draftFilter.keyword = filterKeyword.value
  filterSheetOpen.value = true
}

function applyFilterSheet(): void {
  filterStatus.value = draftFilter.status
  filterTool.value = draftFilter.tool.trim()
  filterUserId.value = draftFilter.userId.trim()
  filterKeyword.value = draftFilter.keyword.trim()
  filterSheetOpen.value = false
  page.value = 1
  void loadLogs()
}

function resetFilterSheet(): void {
  draftFilter.status = ''
  draftFilter.tool = ''
  draftFilter.userId = ''
  draftFilter.keyword = ''
  filterStatus.value = ''
  filterTool.value = ''
  filterUserId.value = ''
  filterKeyword.value = ''
  filterSheetOpen.value = false
  page.value = 1
  void loadLogs()
}

function openLogDetail(item: AgentLogItem): void {
  selectedLog.value = item
  detailSheetOpen.value = true
}

function buildCopyPayload(item: AgentLogItem): string {
  const lines = [
    `ID: ${item.id}`,
    `时间: ${item.created_at}`,
    `用户ID: ${item.user_id}`,
    `会话ID: ${item.conversation_id}`,
    `工具名称: ${item.tool_name}`,
    `状态: ${item.status}`,
    `耗时: ${formatDuration(item.duration_ms)}`,
    '',
    '调用参数 (args_json):',
    JSON.stringify(item.args_json || {}, null, 2),
  ]
  if (item.error_message) {
    lines.push('', '错误信息:', item.error_message)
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
  if (!selectedLog.value) return
  copying.value = true
  try {
    const ok = await copyTextToClipboard(buildCopyPayload(selectedLog.value))
    if (ok) {
      ElMessage.success('审计详情已复制到剪贴板')
    } else {
      ElMessage.error('复制失败，请长按文本手动复制')
    }
  } finally {
    copying.value = false
  }
}

onMounted(() => {
  void loadAll()
})
</script>

<template>
  <div class="m-page m-am-page">
    <!-- 顶部周期切换与刷新栏 -->
    <div class="m-card m-am-topbar">
      <div class="m-am-days" role="group" aria-label="统计天数">
        <button
          v-for="opt in DAY_OPTIONS"
          :key="opt.value"
          type="button"
          class="m-am-day-btn"
          :class="{ 'is-active': days === opt.value }"
          :aria-pressed="days === opt.value"
          @click="selectDays(opt.value)"
        >
          {{ opt.label }}
        </button>
      </div>

      <button
        type="button"
        class="m-btn m-btn--primary"
        :disabled="refreshing"
        @click="loadAll"
      >
        {{ refreshing ? '刷新中…' : '刷新' }}
      </button>
    </div>

    <!-- 2x2 统计摘要 -->
    <div v-if="statsError" class="m-card m-am-err-banner" role="alert">
      <span class="m-am-err-msg">{{ statsError }}</span>
      <button type="button" class="m-btn" @click="loadStats">重试</button>
    </div>
    <MobileStatStrip
      v-else
      :items="statItems"
      :loading="statsLoading && !statsLoadedOnce"
      :columns="2"
    />

    <!-- 工具调用分布 -->
    <section v-if="!statsError && stats.tool_breakdown.length > 0" class="m-card m-am-breakdown">
      <div class="m-card-head">
        <h3 class="m-section-title">工具调用分布（近 {{ days }} 天）</h3>
      </div>
      <div class="m-am-breakdown-list">
        <div
          v-for="(item, idx) in stats.tool_breakdown"
          :key="`${item.tool_name}-${item.status}-${idx}`"
          class="m-am-breakdown-row"
        >
          <span class="m-am-tool-name m-code">{{ item.tool_name }}</span>
          <div class="m-am-tool-meta">
            <el-tag size="small" :type="getStatusTagType(item.status)">{{ item.status }}</el-tag>
            <span class="m-num">{{ item.count }} 次</span>
            <span class="m-muted m-num">{{ item.avg_duration_ms }}ms</span>
          </div>
        </div>
      </div>
    </section>

    <!-- 审计日志筛选栏 -->
    <MobileFilterBar
      :quick-items="STATUS_QUICK_ITEMS"
      :model-value="filterStatus"
      :filter-count="activeFilterCount"
      @update:model-value="handleQuickStatusChange"
      @open-filter="openFilterSheet"
    />

    <!-- 审计日志卡片列表 -->
    <MobileCardList
      :loading="logsLoading"
      :error="logsError"
      :empty="!visibleLogs.length"
      empty-text="暂无工具审计日志"
      :page="page"
      :page-size="PAGE_SIZE"
      :total="visibleLogs.length"
      @retry="loadLogs"
      @page-change="(p) => (page = p)"
    >
      <button
        v-for="item in pagedLogs"
        :key="item.id"
        type="button"
        class="m-card m-am-card"
        @click="openLogDetail(item)"
      >
        <div class="m-am-card-head">
          <span class="m-am-time m-num">{{ item.created_at }}</span>
          <div class="m-am-badges">
            <span class="m-am-duration m-num">{{ formatDuration(item.duration_ms) }}</span>
            <el-tag size="small" :type="getStatusTagType(item.status)">{{ item.status }}</el-tag>
          </div>
        </div>

        <div class="m-am-card-sub">
          <span class="m-am-tool m-code">{{ item.tool_name }}</span>
          <span class="m-am-user m-num">用户 #{{ item.user_id }}</span>
        </div>

        <p class="m-am-preview" :class="{ 'is-error': Boolean(item.error_message) }">
          {{ summarizeArgsOrError(item) }}
        </p>
      </button>
    </MobileCardList>

    <!-- 筛选抽屉 -->
    <MobileBottomSheet v-model="filterSheetOpen" title="筛选 AI 审计日志">
      <div class="m-am-form">
        <label class="m-am-field">
          <span>调用状态</span>
          <select v-model="draftFilter.status" class="m-am-input" aria-label="调用状态">
            <option value="">全部状态</option>
            <option value="ok">ok</option>
            <option value="error">error</option>
            <option value="timeout">timeout</option>
          </select>
        </label>

        <label class="m-am-field">
          <span>工具名称（精确筛选）</span>
          <input
            v-model="draftFilter.tool"
            type="search"
            list="m-am-tool-list"
            class="m-am-input"
            placeholder="输入或选择工具名"
            aria-label="工具名称"
          />
          <datalist id="m-am-tool-list">
            <option v-for="name in knownToolNames" :key="name" :value="name" />
          </datalist>
        </label>

        <label class="m-am-field">
          <span>用户 ID</span>
          <input
            v-model="draftFilter.userId"
            type="search"
            inputmode="numeric"
            class="m-am-input"
            placeholder="按用户 ID 过滤（本地过滤）"
            aria-label="用户 ID"
          />
        </label>

        <label class="m-am-field">
          <span>关键词（工具 / 会话ID / 参数 / 错误）</span>
          <input
            v-model="draftFilter.keyword"
            type="search"
            class="m-am-input"
            placeholder="输入关键词过滤"
            aria-label="关键词"
            @keyup.enter="applyFilterSheet"
          />
        </label>
      </div>

      <template #footer>
        <div class="m-am-sheet-footer">
          <button type="button" class="m-btn" @click="resetFilterSheet">重置</button>
          <button type="button" class="m-btn m-btn--primary" @click="applyFilterSheet">
            应用筛选
          </button>
        </div>
      </template>
    </MobileBottomSheet>

    <!-- 详情抽屉 -->
    <MobileBottomSheet v-model="detailSheetOpen" title="调用审计详情" full-height>
      <div v-if="selectedLog" class="m-am-detail">
        <dl class="m-am-kv">
          <dt>ID</dt>
          <dd class="m-num">{{ selectedLog.id }}</dd>
          <dt>时间</dt>
          <dd class="m-num">{{ selectedLog.created_at }}</dd>
          <dt>用户 ID</dt>
          <dd class="m-num">{{ selectedLog.user_id }}</dd>
          <dt>会话 ID</dt>
          <dd class="m-code">{{ selectedLog.conversation_id }}</dd>
          <dt>工具名称</dt>
          <dd class="m-code">{{ selectedLog.tool_name }}</dd>
          <dt>状态</dt>
          <dd>
            <el-tag size="small" :type="getStatusTagType(selectedLog.status)">
              {{ selectedLog.status }}
            </el-tag>
          </dd>
          <dt>耗时</dt>
          <dd class="m-num">{{ formatDuration(selectedLog.duration_ms) }}</dd>
        </dl>

        <div class="m-am-block">
          <h4 class="m-am-block-title">调用参数 (args_json)</h4>
          <pre class="m-am-pre">{{ JSON.stringify(selectedLog.args_json || {}, null, 2) }}</pre>
        </div>

        <div v-if="selectedLog.error_message" class="m-am-block">
          <h4 class="m-am-block-title is-error">错误信息</h4>
          <pre class="m-am-pre is-error">{{ selectedLog.error_message }}</pre>
        </div>
      </div>

      <template #footer>
        <div class="m-am-sheet-footer">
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
.m-am-page {
  gap: 10px;
}

.m-am-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-am-days {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.m-am-day-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 52px;
  min-height: 44px;
  padding: 0 12px;
  border-radius: var(--m-radius-pill);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
  color: var(--m-muted);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.m-am-day-btn.is-active {
  border-color: var(--m-brand);
  background: var(--m-brand);
  color: #ffffff;
}

.m-am-err-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  border-color: var(--m-rise);
  background: var(--m-rise-soft);
}

.m-am-err-msg {
  font-size: 13px;
  color: var(--m-rise);
  word-break: break-word;
}

.m-am-breakdown {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.m-am-breakdown-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.m-am-breakdown-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-divider);
  background: var(--m-surface-2);
}

.m-am-tool-name {
  flex: 1 1 auto;
  min-width: 0;
  font-size: 12px;
  font-weight: 600;
  color: var(--m-ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-am-tool-meta {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}

.m-am-card {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 6px;
  width: 100%;
  min-height: 44px;
  text-align: left;
  cursor: pointer;
  color: var(--m-ink);
}

.m-am-card:active {
  background: var(--m-surface-2);
}

.m-am-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-am-time {
  font-size: 12px;
  color: var(--m-muted);
}

.m-am-badges {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.m-am-duration {
  font-size: 12px;
  font-weight: 600;
  color: var(--m-ink);
}

.m-am-card-sub {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 13px;
}

.m-am-tool {
  font-weight: 600;
  color: var(--m-brand);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-am-user {
  flex-shrink: 0;
  font-size: 12px;
  color: var(--m-muted);
}

.m-am-preview {
  margin: 0;
  font-size: 12px;
  line-height: 1.45;
  color: var(--m-muted);
  word-break: break-all;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.m-am-preview.is-error {
  color: var(--m-rise);
}

.m-am-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.m-am-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13px;
  font-weight: 500;
  color: var(--m-muted);
}

.m-am-input {
  width: 100%;
  min-height: 44px;
  padding: 0 12px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface);
  color: var(--m-ink);
  font-size: 16px;
}

.m-am-sheet-footer {
  display: flex;
  gap: 10px;
}

.m-am-sheet-footer .m-btn {
  flex: 1 1 0;
  min-height: 44px;
}

.m-am-detail {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.m-am-kv {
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

.m-am-kv dt {
  color: var(--m-muted);
}

.m-am-kv dd {
  margin: 0;
  word-break: break-all;
}

.m-am-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.m-am-block-title {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--m-ink);
}

.m-am-block-title.is-error {
  color: var(--m-rise);
}

.m-am-pre {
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

.m-am-pre.is-error {
  border-color: var(--m-rise);
  background: var(--m-rise-soft);
}
</style>
