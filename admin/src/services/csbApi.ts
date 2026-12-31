import { API_BASE } from '@/config/api'
import { handleFetchUnauthorized } from '@/utils/authRedirect'

const PREFIX = '/api/admin/csb'

export interface CSBStrategyConfig {
  id: number
  name: string
  version_label?: string | null
  description?: string | null
  config_params?: Record<string, any>
  is_active: boolean
  is_default: boolean
  precompute_enabled?: boolean
  created_by?: string | null
  created_at?: string | null
  updated_at?: string | null
}

/** 强制刷新区间预计算的进程内进度 */
export interface CsbTraceRefreshStatus {
  phase?: 'idle' | 'running' | 'completed' | 'failed' | string
  config_id?: number
  start_date?: string
  end_date?: string
  purge_first?: boolean
  progress?: number
  message?: string
  purged_rows?: number
  precompute_hits?: number
  precomputed_days?: number
  started_at?: string | null
  finished_at?: string | null
  error?: string | null
  updated_at?: string
}

class CSBApiService {
  private getAuthHeaders(): Record<string, string> {
    const token = localStorage.getItem('admin_token')
    return token ? { Authorization: `Bearer ${token}` } : {}
  }

  private async request<T = any>(url: string, options: RequestInit = {}): Promise<T> {
    const response = await fetch(`${API_BASE}${url}`, {
      ...options,
      headers: {
        'Content-Type': 'application/json',
        ...this.getAuthHeaders(),
        ...(options.headers as Record<string, string>),
      },
    })
    if (!response.ok) {
      handleFetchUnauthorized(response)
      const err = await response.json().catch(() => ({ detail: 'Request failed' }))
      const detail = err.detail
      const msg = typeof detail === 'string'
        ? detail
        : Array.isArray(detail)
          ? detail.map((d: any) => d.msg || d).join('; ')
          : (err.message || 'Request failed')
      throw new Error(msg)
    }
    return response.json()
  }

  async listStrategyConfigs(activeOnly = false): Promise<CSBStrategyConfig[]> {
    const q = activeOnly ? '?active_only=true' : ''
    const res = await this.request<{ success: boolean; data: CSBStrategyConfig[] }>(
      `${PREFIX}/strategy-configs${q}`
    )
    return res.data || []
  }

  async getStrategyConfig(id: number): Promise<CSBStrategyConfig> {
    const res = await this.request<{ success: boolean; data: CSBStrategyConfig }>(
      `${PREFIX}/strategy-configs/${id}`
    )
    return res.data
  }

  async createStrategyConfig(body: Partial<CSBStrategyConfig> & { name: string }) {
    const res = await this.request<{ success: boolean; data: CSBStrategyConfig }>(
      `${PREFIX}/strategy-configs`,
      { method: 'POST', body: JSON.stringify(body) }
    )
    return res.data
  }

  async updateStrategyConfig(id: number, body: Record<string, any>) {
    const res = await this.request<{ success: boolean; data: CSBStrategyConfig }>(
      `${PREFIX}/strategy-configs/${id}`,
      { method: 'PUT', body: JSON.stringify(body) }
    )
    return res.data
  }

  async getDefaultParams(): Promise<Record<string, any>> {
    const res = await this.request<{ success: boolean; data: Record<string, any> }>(
      `${PREFIX}/default-params`
    )
    return res.data || {}
  }

  async getWatchlistUsers(): Promise<Array<{ user_id: number; username: string; watchlist_count: number }>> {
    const res = await this.request<{ success: boolean; data: any[] }>(`${PREFIX}/watchlist-users`)
    return res.data || []
  }

  async screenPreview(params?: { limit?: number; date?: string; config_id?: number }) {
    const q = new URLSearchParams()
    if (params?.limit) q.set('limit', String(params.limit))
    if (params?.date) q.set('date', params.date)
    if (params?.config_id) q.set('config_id', String(params.config_id))
    return this.request(`${PREFIX}/screen-preview?${q.toString()}`, { method: 'POST' })
  }

  async runPrecompute(params?: {
    date?: string
    config_id?: number
    limit?: number
    market?: 'CN' | 'HK' | string
  }) {
    const q = new URLSearchParams()
    if (params?.date) q.set('date', params.date)
    if (params?.config_id) q.set('config_id', String(params.config_id))
    if (params?.limit) q.set('limit', String(params.limit))
    if (params?.market) q.set('market', params.market)
    const qs = q.toString()
    return this.request(`${PREFIX}/precompute/run${qs ? `?${qs}` : ''}`, { method: 'POST' })
  }

  async getTraceStats(configId: number) {
    const res = await this.request<{ success: boolean; data: { config_id: number; total_rows: number } }>(
      `${PREFIX}/trace/stats?config_id=${configId}`
    )
    return res.data
  }

  async purgeTrace(configId: number) {
    return this.request<{ success: boolean; config_id: number; deleted_rows: number; message: string }>(
      `${PREFIX}/trace/purge`,
      { method: 'POST', body: JSON.stringify({ config_id: configId }) }
    )
  }

  async refreshTraceRange(body: {
    config_id: number
    start_date: string
    end_date: string
    purge_first?: boolean
  }) {
    return this.request<{
      success: boolean
      message: string
      config_id: number
      start_date: string
      end_date: string
      purge_first: boolean
      already_running?: boolean
      status?: CsbTraceRefreshStatus
    }>(`${PREFIX}/trace/refresh-range`, {
      method: 'POST',
      body: JSON.stringify(body),
    })
  }

  async getTraceRefreshRangeStatus(configId?: number) {
    const q = configId != null ? `?config_id=${configId}` : ''
    const res = await this.request<{ success: boolean; data: CsbTraceRefreshStatus }>(
      `${PREFIX}/trace/refresh-range/status${q}`
    )
    return res.data
  }

  async listBacktestPresets() {
    const res = await this.request<{ success: boolean; data: Array<{ id: string; label: string; description?: string }> }>(
      `${PREFIX}/backtest-presets`
    )
    return res.data || []
  }

  async createBacktest(body: Record<string, any>) {
    return this.request<{ success: boolean; task_id: string; data: any }>(
      `${PREFIX}/backtests`,
      { method: 'POST', body: JSON.stringify(body) }
    )
  }

  async listBacktests(limit = 50, status?: string) {
    const q = new URLSearchParams({ limit: String(limit) })
    if (status) q.set('status', status)
    const res = await this.request<{ success: boolean; data: any[] }>(
      `${PREFIX}/backtests?${q.toString()}`
    )
    return res.data || []
  }

  async getBacktest(taskId: string) {
    const res = await this.request<{ success: boolean; data: any }>(`${PREFIX}/backtests/${taskId}`)
    return res.data
  }

  async getBacktestLogs(taskId: string) {
    const res = await this.request<{ success: boolean; data: { logs: any[] } }>(
      `${PREFIX}/backtests/${taskId}/logs`
    )
    return res.data?.logs || []
  }

  async cancelBacktest(taskId: string) {
    return this.request(`${PREFIX}/backtests/${taskId}/cancel`, { method: 'POST' })
  }

  async pauseBacktest(taskId: string) {
    return this.request(`${PREFIX}/backtests/${taskId}/pause`, { method: 'POST' })
  }

  async resumeBacktest(taskId: string) {
    return this.request(`${PREFIX}/backtests/${taskId}/resume`, { method: 'POST' })
  }

  async rerunBacktest(taskId: string) {
    return this.request(`${PREFIX}/backtests/${taskId}/rerun`, { method: 'POST' })
  }

  async deleteBacktest(taskId: string) {
    return this.request(`${PREFIX}/backtests/${taskId}/delete`, { method: 'POST' })
  }

  async batchDeleteBacktests(taskIds: string[]) {
    return this.request(`${PREFIX}/backtests/batch-delete`, {
      method: 'POST',
      body: JSON.stringify({ task_ids: taskIds }),
    })
  }

  backtestExportUrl(taskId: string) {
    return `${API_BASE}${PREFIX}/backtests/${taskId}/export`
  }

  backtestExportPdfUrl(taskId: string) {
    return `${API_BASE}${PREFIX}/backtests/${taskId}/export-pdf`
  }

  async downloadBacktestPdf(taskId: string): Promise<Blob> {
    const response = await fetch(this.backtestExportPdfUrl(taskId), {
      headers: this.getAuthHeaders(),
    })
    if (!response.ok) {
      handleFetchUnauthorized(response)
      const err = await response.json().catch(() => ({ detail: '导出PDF失败' }))
      const detail = err.detail
      const msg =
        typeof detail === 'string'
          ? detail
          : Array.isArray(detail)
            ? detail.map((d: any) => d.msg || d).join('; ')
            : err.message || '导出PDF失败'
      throw new Error(msg)
    }
    return response.blob()
  }

  async getReports(params?: { limit?: number; offset?: number }) {
    const q = new URLSearchParams()
    if (params?.limit) q.set('limit', String(params.limit))
    if (params?.offset) q.set('offset', String(params.offset))
    const res = await this.request<{ success: boolean; data: { reports: any[] } }>(
      `${PREFIX}/reports?${q.toString()}`
    )
    return res.data?.reports || []
  }

  async getReport(reportId: string) {
    const res = await this.request<{ success: boolean; data: any }>(`${PREFIX}/reports/${reportId}`)
    return res.data
  }

  async deleteReport(reportId: string) {
    return this.request(`${PREFIX}/reports/${reportId}/delete`, { method: 'POST' })
  }

  reportDownloadUrl(reportId: string) {
    return `${API_BASE}${PREFIX}/reports/${reportId}/download`
  }

  reportDownloadXlsxUrl(reportId: string) {
    return `${API_BASE}${PREFIX}/reports/${reportId}/download-xlsx`
  }

  backtestExportXlsxUrl(taskId: string) {
    return `${API_BASE}${PREFIX}/backtests/${taskId}/export-xlsx`
  }

  async getSystemStatus(): Promise<{
    runningBacktests: number
    totalReports: number
    pendingBacktests?: number
    failedBacktests?: number
    systemHealth?: string
  }> {
    const res = await this.request<{ success: boolean; data: any }>(`${PREFIX}/system/status`)
    return res.data
  }

  /**
   * 预计算入场信号。响应为顶层 JSON，不包 success/data。
   * 省略 trade_date / config_id 时由后端解析最新交易日与默认版本。无 market 参数。
   */
  async listSignals(params: {
    trade_date?: string
    config_id?: number
    code?: string
    limit?: number
    offset?: number
    apply_selection_min_score?: boolean
    min_score?: number
  }): Promise<{
    items: any[]
    total: number
    trade_date: string
    config_id: number
    last_written_at: string | null
    has_any_trace: boolean
    applied_min_score?: number | null
    selection_min_score?: number | null
  }> {
    const q = new URLSearchParams()
    if (params.trade_date) q.set('trade_date', params.trade_date)
    if (params.config_id != null) q.set('config_id', String(params.config_id))
    if (params.code) q.set('code', params.code)
    q.set('limit', String(params.limit ?? 50))
    q.set('offset', String(params.offset ?? 0))
    if (params.apply_selection_min_score) q.set('apply_selection_min_score', 'true')
    if (params.min_score != null && Number.isFinite(params.min_score)) {
      q.set('min_score', String(params.min_score))
    }
    const qs = q.toString()
    return this.request(`${PREFIX}/signals?${qs}`)
  }

  async getAuditLogs(params?: { limit?: number; offset?: number; log_type?: string }) {
    const q = new URLSearchParams()
    if (params?.limit) q.set('limit', String(params.limit))
    if (params?.offset) q.set('offset', String(params.offset))
    if (params?.log_type) q.set('log_type', params.log_type)
    const res = await this.request<{ success: boolean; data: { items: any[] } }>(
      `${PREFIX}/audit-logs?${q.toString()}`
    )
    return res.data?.items || []
  }
}

export const csbApiService = new CSBApiService()
