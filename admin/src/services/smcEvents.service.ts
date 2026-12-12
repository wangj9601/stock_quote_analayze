import { apiService } from './api'
import { getResolvedApiBaseUrl } from '@/config/environment'

const PREFIX = '/smc-events'

export interface SmcEventItem {
  id: number
  code: string
  name: string
  market_type: string
  period: string
  trade_date: string
  event_type: 'choch' | 'bos' | string
  direction: 'bullish' | 'bearish' | string
  event_key: string
  event_key_label: string
  level: number | null
  level_date: string | null
  close: number | null
  excess_pct: number | null
  buffer_mult: number | null
  atr: number | null
  trend: string | null
  trend_label: string
  structure_bias: string | null
  structure_bias_label: string
  price_adjust: 'qfq' | 'none' | string
  active_ob_count: number
  open_fvg_count: number
  nearest_ob_direction: string | null
  nearest_ob_low: number | null
  nearest_ob_high: number | null
  nearest_fvg_direction: string | null
  nearest_fvg_low: number | null
  nearest_fvg_high: number | null
  smc_summary: string
  updated_at: string | null
  /** 交易级过滤开启时返回 */
  trade_grade?: string | null
  trade_side?: string | null
  trade_side_label?: string | null
  trade_zone_kind?: string | null
  trade_zone_low?: number | null
  trade_zone_high?: number | null
  trade_zone_label?: string | null
  trade_hint?: string | null
  detail?: {
    last_event?: Record<string, any>
    order_blocks?: Array<Record<string, any>>
    fvgs?: Array<Record<string, any>>
    points?: Array<Record<string, any>>
    trend_meta?: Record<string, any>
    params?: Record<string, any>
    structure_bias_note?: string
    price_action?: {
      answers?: Record<string, { asked?: string; value?: string; text?: string }>
    }
  }
}

export interface SmcEventSummary {
  total: number
  bullish: number
  bearish: number
  by_event_key: Record<string, number>
}

export interface SmcEventListData {
  items: SmcEventItem[]
  total: number
  page: number
  page_size: number
  latest_trade_date: string | null
  effective_start_date: string | null
  effective_end_date: string | null
  summary: SmcEventSummary
}

export interface SmcEventDateStat {
  trade_date: string
  total: number
  bullish: number
  bearish: number
  choch: number
}

export interface SmcEventQueryParams {
  trade_date?: string
  start_date?: string
  end_date?: string
  code_or_name?: string
  event_type?: string
  direction?: string
  event_key?: string
  trend?: string
  price_adjust?: string
  exclude_st?: boolean
  /** 仅交易级：默认 CHOCH+同向价区，排除 structure_shift_unconfirmed */
  trade_grade?: boolean
  min_abs_excess_pct?: number
  /** 交易级是否纳入 BOS+同向OB（等级 C，默认关） */
  include_bos_continuation?: boolean
  market_type?: string
  period?: string
  sort_by?: string
  sort_order?: string
  page?: number
  page_size?: number
}

export interface SmcRecomputePayload {
  trade_date?: string
  start_date?: string
  end_date?: string
  stock_codes?: string[]
  market_type?: string
  market_types?: string[]
  period?: string
  /** 为 true 时忽略日期，按代码对应的全部历史日线逐日补算 */
  full_history?: boolean
}

function buildSearchParams(params: SmcEventQueryParams): URLSearchParams {
  const q = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => {
    if (v === undefined || v === null || v === '') return
    if (typeof v === 'boolean') {
      if (v) q.set(k, 'true')
      return
    }
    q.set(k, String(v))
  })
  return q
}

export const smcEventsService = {
  list(params: SmcEventQueryParams) {
    const q = buildSearchParams(params).toString()
    return apiService.get(`${PREFIX}${q ? `?${q}` : ''}`) as Promise<{
      success: boolean
      data: SmcEventListData
    }>
  },

  detail(eventId: number) {
    return apiService.get(`${PREFIX}/${eventId}`) as Promise<{
      success: boolean
      data: SmcEventItem
    }>
  },

  dates(marketType = 'CN', period = 'daily', limit = 60) {
    return apiService.get(
      `${PREFIX}/dates?market_type=${encodeURIComponent(marketType)}&period=${encodeURIComponent(period)}&limit=${limit}`
    ) as Promise<{
      success: boolean
      data: { items: SmcEventDateStat[] }
    }>
  },

  recompute(payload: SmcRecomputePayload) {
    return apiService.post(`${PREFIX}/recompute`, payload, {
      timeout: 300000,
    }) as Promise<{
      success: boolean
      data: Record<string, any>
    }>
  },

  async exportCsv(params: SmcEventQueryParams) {
    const q = buildSearchParams(params).toString()
    const base = getResolvedApiBaseUrl().replace(/\/$/, '')
    const url = `${base}${PREFIX}/export${q ? `?${q}` : ''}`
    const token = localStorage.getItem('admin_token')
    const resp = await fetch(url, {
      method: 'GET',
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
    if (!resp.ok) {
      throw new Error(`导出失败 (${resp.status})`)
    }
    const blob = await resp.blob()
    const blobUrl = window.URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = blobUrl
    const dateTag = params.trade_date || params.start_date || 'latest'
    a.download = `smc_events_${dateTag}.csv`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    window.URL.revokeObjectURL(blobUrl)
  },
}
