import { computed, getCurrentInstance, onUnmounted, ref, watch } from 'vue'
import axios from 'axios'
import { API_BASE } from '@/config/api'
import { redirectToAdminLogin } from '@/utils/authRedirect'

export type DataCollectMarketKey =
  | 'ashare'
  | 'ashare_realtime'
  | 'hkshare'
  | 'hkshare_realtime'
  | 'etf'
  | 'calendar'

export type DataCollectIndicatorKey =
  | 'ma'
  | 'mavol'
  | 'kdj'
  | 'rsi'
  | 'boll'
  | 'pvfrs'
  | 'icost'

export interface DataCollectMarketOption {
  key: DataCollectMarketKey
  label: string
}

export interface DataCollectIndicatorOption {
  key: DataCollectIndicatorKey
  label: string
}

export interface CollectTask {
  task_id: string
  status: string
  progress: number
  total_stocks: number
  processed_stocks: number
  success_count: number
  failed_count: number
  collected_count: number
  skipped_count: number
  start_time: string
  end_time?: string
  error_message?: string
  failed_details: string[]
}

export interface CurrentCollectTask {
  task_id: string
  status: string
  start_time: string
}

export interface CalendarItem {
  id: number
  market: string
  holiday_date: string
  description: string | null
  created_at: string
  updated_at: string
}

export interface HolidayForm {
  market: string
  holiday_date: string
  description: string
}

export interface EtfStats {
  total_funds?: number
  active_funds?: number
  historical_records?: number
  latest_date?: string | null
}

export interface EtfTaskStatus {
  is_running: boolean
  message?: string
  result?: { error?: unknown } | Record<string, unknown> | null
}

export const DATA_COLLECT_MARKETS: readonly DataCollectMarketOption[] = [
  { key: 'ashare', label: 'A股历史' },
  { key: 'ashare_realtime', label: 'A股实时' },
  { key: 'hkshare', label: '港股历史' },
  { key: 'hkshare_realtime', label: '港股实时' },
  { key: 'etf', label: 'ETF' },
  { key: 'calendar', label: '采集日历' },
] as const

export const DATA_COLLECT_INDICATORS: readonly DataCollectIndicatorOption[] = [
  { key: 'ma', label: 'MA移动平均线' },
  { key: 'mavol', label: 'MAVOL成交量移动平均线' },
  { key: 'kdj', label: 'KDJ随机指标' },
  { key: 'rsi', label: 'RSI相对强弱指标' },
  { key: 'boll', label: 'BOLL布林带' },
  { key: 'pvfrs', label: 'PVFRS指标' },
  { key: 'icost', label: '无穷成本均线' },
] as const

export const DATA_COLLECT_INDICATOR_KEYS: readonly DataCollectIndicatorKey[] =
  DATA_COLLECT_INDICATORS.map((item) => item.key)

export function parseStockCodes(raw: string): string[] {
  if (!raw) return []
  const seen = new Set<string>()
  const result: string[] = []
  for (const part of raw.split(/[\s,，]+/)) {
    const code = part.trim()
    if (!code || seen.has(code)) continue
    seen.add(code)
    result.push(code)
  }
  return result
}

export interface BuildHistoryCollectPayloadOptions {
  startDate: string
  endDate: string
  collectionType: 'single' | 'multiple' | 'all' | 'specified' | 'sync_realtime'
  singleStockCode?: string
  stockCodesText?: string
  testMode?: boolean
  forceUpdate?: boolean
  market?: string
  indicators?: string[]
}

export function buildHistoryCollectPayload(
  opts: BuildHistoryCollectPayloadOptions
): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    start_date: opts.startDate,
    end_date: opts.endDate,
    test_mode: Boolean(opts.testMode),
  }

  if (opts.market) {
    payload.market = opts.market
  }
  if (opts.forceUpdate !== undefined) {
    payload.force_update = Boolean(opts.forceUpdate)
  }
  if (opts.indicators !== undefined) {
    payload.indicators = [...opts.indicators]
  }

  if (opts.collectionType === 'single') {
    const code = (opts.singleStockCode || '').trim()
    if (code) {
      payload.stock_codes = [code]
    }
  } else if (opts.collectionType === 'multiple' || opts.collectionType === 'specified') {
    payload.stock_codes = parseStockCodes(opts.stockCodesText || '')
  } else if (opts.collectionType === 'all') {
    payload.full_collection_mode = true
  } else if (opts.collectionType === 'sync_realtime') {
    payload.sync_from_realtime = true
  }

  return payload
}

export function getCollectAuthHeader(): Record<string, string> {
  if (typeof localStorage === 'undefined') return {}
  try {
    const token = localStorage.getItem('admin_token') || localStorage.getItem('token') || ''
    return token ? { Authorization: `Bearer ${token}` } : {}
  } catch {
    return {}
  }
}

export function withCollectAuth(config: Record<string, any> = {}): Record<string, any> {
  return {
    ...config,
    headers: {
      ...getCollectAuthHeader(),
      ...(config.headers || {}),
    },
  }
}

export function handleCollectUnauthorized(err: unknown): boolean {
  const status = (err as any)?.response?.status
  if (status === 401) {
    redirectToAdminLogin()
    return true
  }
  return false
}

export function extractCollectErrorMessage(err: unknown, fallback = '操作失败'): string {
  handleCollectUnauthorized(err)
  const e = err as any
  if (e?.response) {
    const detail = e.response.data?.detail ?? e.response.data?.message
    if (typeof detail === 'string' && detail.trim()) return detail
    if (detail !== undefined && detail !== null) return JSON.stringify(detail)
    return `服务器错误 (${e.response.status})`
  }
  if (e?.request) {
    return '无法连接到服务器，请检查网络连接'
  }
  if (typeof e?.message === 'string' && e.message.trim()) {
    return e.message
  }
  return fallback
}

export function getTaskStatusText(status: string): string {
  const statusMap: Record<string, string> = {
    running: '运行中',
    completed: '已完成',
    failed: '失败',
    cancelled: '已取消',
  }
  return statusMap[status] || status
}

export function getTaskStatusType(
  status: string
): 'primary' | 'success' | 'warning' | 'info' | 'danger' {
  const typeMap: Record<string, 'primary' | 'success' | 'warning' | 'info' | 'danger'> = {
    running: 'primary',
    completed: 'success',
    failed: 'danger',
    cancelled: 'warning',
  }
  return typeMap[status] || 'info'
}

export function formatCollectTime(timeStr?: string): string {
  if (!timeStr) return ''
  const date = new Date(timeStr)
  return Number.isNaN(date.getTime()) ? timeStr : date.toLocaleString('zh-CN')
}

export interface UseDataCollectTasksOptions {
  pollIntervalMs?: number
  autoWatch?: boolean
}

export function useDataCollectTasks(options: UseDataCollectTasksOptions = {}) {
  const pollIntervalMs = options.pollIntervalMs ?? 12000
  const autoWatch = options.autoWatch ?? true

  const tasks = ref<CollectTask[]>([])
  const currentTask = ref<CurrentCollectTask | null>(null)
  const currentTaskIsRunning = computed(() => currentTask.value?.status === 'running')
  const tasksLoading = ref(false)
  const tasksError = ref('')

  let pollingTimer: ReturnType<typeof setInterval> | null = null

  const stopPolling = () => {
    if (pollingTimer !== null) {
      clearInterval(pollingTimer)
      pollingTimer = null
    }
  }

  const loadTasks = async (): Promise<CollectTask[]> => {
    tasksLoading.value = true
    tasksError.value = ''
    try {
      const response = await axios.get(
        `${API_BASE}/api/data-collection/tasks`,
        withCollectAuth()
      )
      const data = response.data
      if (Array.isArray(data)) {
        tasks.value = data
      } else if (data && Array.isArray(data.tasks)) {
        tasks.value = data.tasks
      } else if (data && Array.isArray(data.data)) {
        tasks.value = data.data
      } else {
        tasks.value = []
      }
      return tasks.value
    } catch (err) {
      tasksError.value = extractCollectErrorMessage(err, '加载任务列表失败')
      tasks.value = []
      return []
    } finally {
      tasksLoading.value = false
    }
  }

  const loadCurrentTask = async (): Promise<CurrentCollectTask | null> => {
    try {
      const response = await axios.get(
        `${API_BASE}/api/data-collection/current-task`,
        withCollectAuth()
      )
      currentTask.value = response.data?.current_task ?? null
      return currentTask.value
    } catch (err) {
      handleCollectUnauthorized(err)
      return currentTask.value
    }
  }

  const refreshAll = async (): Promise<void> => {
    await Promise.all([loadTasks(), loadCurrentTask()])
  }

  const cancelTask = async (taskId: string): Promise<void> => {
    try {
      await axios.delete(
        `${API_BASE}/api/data-collection/tasks/${taskId}`,
        withCollectAuth()
      )
      await refreshAll()
    } catch (err) {
      handleCollectUnauthorized(err)
      throw err
    }
  }

  const startPolling = () => {
    stopPolling()
    pollingTimer = setInterval(() => {
      void refreshAll()
    }, pollIntervalMs)
  }

  if (autoWatch) {
    watch(
      currentTaskIsRunning,
      (running) => {
        stopPolling()
        if (running) {
          startPolling()
        }
      },
      { immediate: true }
    )
  }

  if (getCurrentInstance()) {
    onUnmounted(() => {
      stopPolling()
    })
  }

  return {
    tasks,
    currentTask,
    currentTaskIsRunning,
    tasksLoading,
    tasksError,
    loadTasks,
    loadCurrentTask,
    refreshAll,
    cancelTask,
    startPolling,
    stopPolling,
  }
}
