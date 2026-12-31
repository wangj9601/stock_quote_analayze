import { API_BASE } from '@/config/api'
import { handleFetchUnauthorized } from '@/utils/authRedirect'

const PREFIX = '/api/admin/smc-strategy'

export interface SMCStrategyConfig {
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

class SMCStrategyApiService {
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
      const msg =
        typeof detail === 'string'
          ? detail
          : Array.isArray(detail)
            ? detail.map((d: any) => d.msg || d).join('; ')
            : err.message || 'Request failed'
      throw new Error(msg)
    }
    return response.json()
  }

  async getDefaultParams(): Promise<Record<string, any>> {
    const res = await this.request<{ success: boolean; data: Record<string, any> }>(
      `${PREFIX}/default-params`
    )
    return res.data || {}
  }

  async listStrategyConfigs(activeOnly = false): Promise<SMCStrategyConfig[]> {
    const q = activeOnly ? '?active_only=true' : ''
    const res = await this.request<{ success: boolean; data: SMCStrategyConfig[] }>(
      `${PREFIX}/strategy-configs${q}`
    )
    return res.data || []
  }

  async createStrategyConfig(body: Partial<SMCStrategyConfig> & { name: string }) {
    const res = await this.request<{ success: boolean; data: SMCStrategyConfig }>(
      `${PREFIX}/strategy-configs`,
      { method: 'POST', body: JSON.stringify(body) }
    )
    return res.data
  }

  async updateStrategyConfig(id: number, body: Record<string, any>) {
    const res = await this.request<{ success: boolean; data: SMCStrategyConfig }>(
      `${PREFIX}/strategy-configs/${id}`,
      { method: 'PUT', body: JSON.stringify(body) }
    )
    return res.data
  }

  async deleteStrategyConfig(id: number) {
    return this.request(`${PREFIX}/strategy-configs/${id}`, { method: 'DELETE' })
  }

  async listSignals(params?: {
    date?: string
    trade_date?: string
    config_id?: number
    signal_type?: string
    entry_only?: boolean
    min_score?: number
    page?: number
    page_size?: number
  }) {
    const q = new URLSearchParams()
    const td = params?.trade_date || params?.date
    if (td) q.set('trade_date', td)
    if (params?.config_id != null) q.set('config_id', String(params.config_id))
    if (params?.signal_type) q.set('signal_type', params.signal_type)
    if (params?.entry_only) q.set('entry_only', 'true')
    if (params?.min_score != null) q.set('min_score', String(params.min_score))
    if (params?.page) q.set('page', String(params.page))
    if (params?.page_size) q.set('page_size', String(params.page_size))
    const res = await this.request<{ success: boolean; data: any }>(
      `${PREFIX}/signals?${q.toString()}`
    )
    return res.data
  }

  async runPrecompute(params?: { date?: string; config_id?: number; market?: string; limit?: number }) {
    const q = new URLSearchParams()
    if (params?.date) q.set('date', params.date)
    if (params?.config_id != null) q.set('config_id', String(params.config_id))
    if (params?.market) q.set('market', params.market)
    if (params?.limit != null) q.set('limit', String(params.limit))
    const qs = q.toString()
    return this.request(`${PREFIX}/precompute/run${qs ? `?${qs}` : ''}`, { method: 'POST' })
  }

  async getSystemStatus(): Promise<Record<string, number | string>> {
    const rows = await this.listBacktests(200)
    let runningBacktests = 0
    let pendingBacktests = 0
    let failedBacktests = 0
    let totalReports = 0
    for (const r of rows) {
      const st = String(r?.status || '').toLowerCase()
      if (st === 'running') runningBacktests += 1
      else if (st === 'pending' || st === 'queued') pendingBacktests += 1
      else if (st === 'failed') failedBacktests += 1
      else if (st === 'completed') totalReports += 1
    }
    return { runningBacktests, pendingBacktests, failedBacktests, totalReports }
  }

  async getTraceStats(configId: number) {
    const res = await this.request<{ success: boolean; data: any }>(
      `${PREFIX}/trace/stats?config_id=${configId}`
    )
    return res.data
  }

  async purgeTrace(configId: number) {
    return this.request(`${PREFIX}/trace/purge`, {
      method: 'POST',
      body: JSON.stringify({ config_id: configId }),
    })
  }

  async refreshTraceRange(body: {
    config_id: number
    start_date: string
    end_date: string
    purge_first?: boolean
  }) {
    return this.request(`${PREFIX}/trace/refresh-range`, {
      method: 'POST',
      body: JSON.stringify(body),
    })
  }

  async getTraceRefreshRangeStatus(configId: number) {
    const res = await this.request<{ success: boolean; data: any }>(
      `${PREFIX}/trace/refresh-range/status?config_id=${configId}`
    )
    return res.data
  }

  async createBacktest(body: Record<string, any>) {
    return this.request<{ success: boolean; task_id: string; data: any }>(`${PREFIX}/backtests`, {
      method: 'POST',
      body: JSON.stringify(body),
    })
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

  async listBacktestTrades(taskId: string, limit = 200) {
    const res = await this.request<{ success: boolean; data: any[]; total: number }>(
      `${PREFIX}/backtests/${taskId}/trades?limit=${limit}`
    )
    return res
  }

  async cancelBacktest(taskId: string) {
    return this.request(`${PREFIX}/backtests/${taskId}/cancel`, { method: 'POST' })
  }

  async deleteBacktest(taskId: string) {
    return this.request(`${PREFIX}/backtests/${taskId}/delete`, { method: 'POST' })
  }

  backtestExportUrl(taskId: string) {
    return `${API_BASE}${PREFIX}/backtests/${taskId}/export`
  }

  async downloadBacktestCsv(taskId: string): Promise<void> {
    const response = await fetch(this.backtestExportUrl(taskId), {
      method: 'GET',
      headers: this.getAuthHeaders(),
    })
    if (!response.ok) {
      handleFetchUnauthorized(response)
      const err = await response.json().catch(() => ({ detail: `导出失败 (${response.status})` }))
      throw new Error(typeof err.detail === 'string' ? err.detail : err.message || '导出失败')
    }
    const blob = await response.blob()
    const url = window.URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `smc_backtest_${taskId}.csv`
    document.body.appendChild(a)
    a.click()
    a.remove()
    window.URL.revokeObjectURL(url)
  }
}

export const smcStrategyApiService = new SMCStrategyApiService()
