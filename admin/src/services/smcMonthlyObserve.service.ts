import { apiService } from './api'
import { getResolvedApiBaseUrl } from '@/config/environment'
import { handleFetchUnauthorized } from '@/utils/authRedirect'

const PREFIX = '/smc-monthly-observe'

export interface MonthlyZoneItem {
  id: number
  trade_date: string
  closed_month_end: string
  code: string
  name: string
  price_adjust: string
  close: number | null
  daily_low: number | null
  daily_high: number | null
  monthly_trend: string | null
  monthly_trend_label: string
  structure_bias: string | null
  last_event_key: string | null
  last_event_date: string | null
  has_ob: boolean
  ob_relation: 'inside' | 'near' | null
  ob_dist_pct: number | null
  ob_depth_pct: number | null
  ob_low: number | null
  ob_high: number | null
  ob_mid: number | null
  ob_bar_date: string | null
  ob_source_event: string | null
  ob_volume_confirmed: boolean
  ob_height_pct: number | null
  ob_count: number
  has_fvg: boolean
  fvg_relation: 'inside' | 'near' | null
  fvg_dist_pct: number | null
  fvg_depth_pct: number | null
  fvg_low: number | null
  fvg_high: number | null
  fvg_mid: number | null
  fvg_status: string | null
  fvg_end_date: string | null
  fvg_count: number
  match_type: 'resonance' | 'ob' | 'fvg' | string
  best_relation: 'inside' | 'near' | string
  best_dist_pct: number
  zones_overlap: boolean
  updated_at: string | null
  detail?: {
    matched_obs?: Array<Record<string, any>>
    matched_fvgs?: Array<Record<string, any>>
    last_event?: Record<string, any>
    monthly_bar_count?: number
    closed_month_end?: string
    structure_bias_label?: string
    smc_summary?: string
  }
}

export interface MonthlyZoneSummary {
  total: number
  resonance: number
  ob_only: number
  fvg_only: number
  ob_hit: number
  fvg_hit: number
  inside: number
  near: number
  overlap: number
  trash_blocked_count?: number
}

export interface MonthlyZoneListData {
  trade_date: string | null
  closed_month_end: string | null
  near_threshold_pct: number
  total: number
  page: number
  page_size: number
  items: MonthlyZoneItem[]
  summary: MonthlyZoneSummary
}

export interface MonthlyZoneDateStat {
  trade_date: string
  closed_month_end: string
  total: number
  resonance: number
  inside_count: number
}

export interface MonthlyZoneScanStatus {
  running: boolean
  started_at: string | null
  finished_at: string | null
  trade_date: string | null
  closed_month_end: string | null
  scanned: number
  total: number
  hits: number
  resonance: number
  inside: number
  near: number
  elapsed_sec: number
  error: string | null
  message: string
}

export interface MonthlyZoneQueryParams {
  trade_date?: string
  scope?: 'all' | 'watchlist'
  near_threshold_pct?: number
  relation?: string
  match_type?: string
  only_overlap?: boolean
  exclude_st?: boolean
  exclude_trash?: boolean
  code_or_name?: string
  monthly_trend?: string
  sort_by?: string
  sort_order?: 'asc' | 'desc'
  page?: number
  page_size?: number
}

function buildSearchParams(params: MonthlyZoneQueryParams): URLSearchParams {
  const q = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => {
    if (v === undefined || v === null || v === '') return
    if (typeof v === 'boolean') {
      q.set(k, v ? 'true' : 'false')
      return
    }
    q.set(k, String(v))
  })
  return q
}

export const smcMonthlyObserveService = {
  list(params: MonthlyZoneQueryParams) {
    const q = buildSearchParams(params).toString()
    return apiService.get(`${PREFIX}${q ? `?${q}` : ''}`) as Promise<{
      success: boolean
      data: MonthlyZoneListData
    }>
  },

  dates(limit = 30) {
    return apiService.get(`${PREFIX}/dates?limit=${limit}`) as Promise<{
      success: boolean
      data: MonthlyZoneDateStat[]
    }>
  },

  detail(recordId: number) {
    return apiService.get(`${PREFIX}/${recordId}`) as Promise<{
      success: boolean
      data: MonthlyZoneItem
    }>
  },

  scanStatus() {
    return apiService.get(`${PREFIX}/scan-status`) as Promise<{
      success: boolean
      data: MonthlyZoneScanStatus
    }>
  },

  triggerScan(payload: {
    trade_date?: string
    scope?: 'all' | 'watchlist'
    stock_codes?: string[]
    max_near_pct?: number
  }) {
    return apiService.post(`${PREFIX}/scan`, payload) as Promise<{
      success: boolean
      started: boolean
      message: string
      data: MonthlyZoneScanStatus
    }>
  },

  async exportCsv(params: MonthlyZoneQueryParams) {
    const q = buildSearchParams(params).toString()
    const base = getResolvedApiBaseUrl().replace(/\/$/, '')
    const url = `${base}${PREFIX}/export${q ? `?${q}` : ''}`
    const token = localStorage.getItem('admin_token')
    const resp = await fetch(url, {
      method: 'GET',
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
    if (!resp.ok) {
      handleFetchUnauthorized(resp)
      throw new Error(`导出失败 (${resp.status})`)
    }
    const blob = await resp.blob()
    const blobUrl = window.URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = blobUrl
    a.download = `smc_monthly_observe_${params.trade_date || 'latest'}.csv`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    window.URL.revokeObjectURL(blobUrl)
  },
}
