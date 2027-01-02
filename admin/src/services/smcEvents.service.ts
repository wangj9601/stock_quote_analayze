import { apiService } from './api'
import { getResolvedApiBaseUrl } from '@/config/environment'
import { handleFetchUnauthorized } from '@/utils/authRedirect'

const PREFIX = '/smc-events'

export interface SmcZonePreview {
  direction: 'bullish' | 'bearish' | string | null
  low: number
  high: number
  status?: string | null
  relevance?: string | null
}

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
  trend_reason?: string | null
  trend_reason_label?: string
  confirmed_structure_chain?: string
  structure_bias: string | null
  structure_bias_label: string
  break_context_bias?: string | null
  break_context_bias_label?: string
  is_internal?: boolean | null
  sample_bars?: number | null
  design_window?: number | null
  price_adjust: 'qfq' | 'none' | string
  active_ob_count: number
  open_fvg_count: number
  nearest_ob_direction: string | null
  nearest_ob_low: number | null
  nearest_ob_high: number | null
  nearest_fvg_direction: string | null
  nearest_fvg_low: number | null
  nearest_fvg_high: number | null
  /** 按距收盘价由近到远排序的活跃 OB 预览（最多 3 个） */
  active_obs?: SmcZonePreview[]
  /** 按距收盘价由近到远排序的未补 FVG 预览（最多 3 个） */
  open_fvgs?: SmcZonePreview[]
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
  sweep_resonance?: boolean
  prior_sweep_date?: string | null
  prior_sweep_pool_kind?: string | null
  prior_sweep_pool_price?: number | null
  prior_sweep_penetration_pct?: number | null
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
      trade_plan?: {
        valid?: boolean
        invalid_reason?: string | null
        direction?: string
        entry_ref?: number | null
        entry_source?: string | null
        stop_loss?: number | null
        risk_pct?: number | null
        tp1?: number | null
        tp1_source?: string | null
        tp2?: number | null
        tp2_source?: string | null
        rr_tp1?: number | null
        rr_tp2?: number | null
        rr_grade?: string | null
        rr_grade_label?: string | null
        note?: string | null
      } | null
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
  /** 仅交易级 S 级（扫单反转共振） */
  only_grade_s?: boolean
  market_type?: string
  period?: string
  sort_by?: string
  sort_order?: string
  page?: number
  page_size?: number
}

export interface SmcContextEventBrief {
  id: number | null
  code: string
  name: string
  market_type: string
  trade_date: string | null
  days_ago: number
  event_type: string
  direction: string
  event_key: string
  event_key_label: string
  smc_summary: string
  trend?: string | null
  trend_label?: string
  trend_reason?: string | null
  trend_reason_label?: string
  level?: number | null
  excess_pct?: number | null
  is_internal?: boolean | null
  major_resonance_eligible?: boolean
}

export interface SmcStockContextEntry {
  industry?: SmcContextEventBrief | null
  industries?: SmcContextEventBrief[]
  industry_board_code?: string | null
  industry_board_codes?: string[]
  concepts?: SmcContextEventBrief[]
  concept_board_codes?: string[]
}

export interface SmcStockContextData {
  trade_date: string
  lookback_days: number
  industry_standard: string
  index_events: SmcContextEventBrief[]
  by_stock: Record<string, SmcStockContextEntry>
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

  context(params: {
    trade_date: string
    stock_codes: string[]
    period?: 'daily' | 'weekly' | 'monthly'
    include_index?: boolean
    include_industry?: boolean
    include_concepts?: boolean
    lookback_days?: number
  }) {
    const q = new URLSearchParams()
    q.set('trade_date', params.trade_date)
    q.set('stock_codes', params.stock_codes.join(','))
    if (params.period) q.set('period', params.period)
    if (params.include_index !== undefined) q.set('include_index', String(params.include_index))
    if (params.include_industry !== undefined) q.set('include_industry', String(params.include_industry))
    if (params.include_concepts !== undefined) q.set('include_concepts', String(params.include_concepts))
    if (params.lookback_days !== undefined) q.set('lookback_days', String(params.lookback_days))
    return apiService.get(`${PREFIX}/context?${q.toString()}`) as Promise<{
      success: boolean
      data: SmcStockContextData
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
      handleFetchUnauthorized(resp)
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
