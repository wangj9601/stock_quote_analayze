import { apiService } from './api'

const PREFIX = '/smc-thirdparty'

export interface ThirdpartyStatus {
  available: boolean
  error?: string | null
  source: string
  hint?: string | null
}

export interface ThirdpartyEventItem {
  index?: number
  trade_date: string
  event_type: string
  direction: string
  direction_label: string
  event_key: string
  event_key_label: string
  level: number | null
  close: number | null
  excess_pct?: number | null
  active_ob_count?: number
  nearest_ob_low?: number | null
  nearest_ob_high?: number | null
  nearest_ob_direction?: string | null
  open_fvg_count?: number
  nearest_fvg_low?: number | null
  nearest_fvg_high?: number | null
  nearest_fvg_direction?: string | null
}

export interface ThirdpartyZoneItem {
  index?: number
  trade_date: string
  direction: string
  direction_label: string
  high: number | null
  low: number | null
  status?: string
  status_label?: string
  mitigated_index?: number | null
  mitigated_date?: string | null
}

export interface ThirdpartyPoolItem {
  trade_date?: string
  formed_date: string
  side: string
  side_label: string
  direction?: string
  direction_label?: string
  kind: string
  kind_label: string
  event_key_label?: string
  price: number | null
  level?: number | null
  end_date: string | null
  swept_date: string | null
  status: string
  status_label: string
}

export interface ThirdpartySweepItem {
  trade_date: string
  event_type?: string
  direction: string
  direction_label: string
  event_key_label?: string
  level?: number | null
  pool_side: string
  pool_kind: string
  pool_price: number | null
  pool_date: string | null
  close: number | null
}

export interface ThirdpartyQueryParams {
  code: string
  market_type: string
  period: string
  asof?: string
  lookback?: number
  swing_length?: number
  range_percent?: number
}

function buildQuery(params: ThirdpartyQueryParams): string {
  const q = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => {
    if (v === undefined || v === null || v === '') return
    q.set(k, String(v))
  })
  return q.toString()
}

export const smcThirdpartyService = {
  status() {
    return apiService.get(`${PREFIX}/status`) as Promise<{
      success: boolean
      data: ThirdpartyStatus
    }>
  },

  events(params: ThirdpartyQueryParams) {
    const qs = buildQuery(params)
    return apiService.get(`${PREFIX}/events?${qs}`, { timeout: 120000 }) as Promise<{
      success: boolean
      data: {
        ok: boolean
        error?: string
        hint?: string
        code?: string
        name?: string
        asof?: string
        market_type?: string
        period?: string
        price_adjust?: string
        bar_count?: number
        last_close?: number | null
        swing_length?: number
        swing_count?: number
        events?: ThirdpartyEventItem[]
        fvgs?: ThirdpartyZoneItem[]
        order_blocks?: ThirdpartyZoneItem[]
        ob_error?: string | null
        summary?: {
          events?: number
          bullish?: number
          bearish?: number
          choch?: number
          bos?: number
          fvgs?: number
          order_blocks?: number
          by_event_key?: Record<string, number>
        }
        caveat?: string
        source?: string
      }
    }>
  },

  liquidity(params: ThirdpartyQueryParams) {
    const qs = buildQuery(params)
    return apiService.get(`${PREFIX}/liquidity?${qs}`, { timeout: 120000 }) as Promise<{
      success: boolean
      data: {
        ok: boolean
        error?: string
        hint?: string
        code?: string
        name?: string
        asof?: string
        market_type?: string
        period?: string
        price_adjust?: string
        bar_count?: number
        last_close?: number | null
        swing_length?: number
        range_percent?: number
        pools?: ThirdpartyPoolItem[]
        sweeps?: ThirdpartySweepItem[]
        summary?: Record<string, number>
        caveat?: string
        source?: string
      }
    }>
  },
}
