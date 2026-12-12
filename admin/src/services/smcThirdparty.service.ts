import { apiService } from './api'

const PREFIX = '/smc-thirdparty'

export interface ThirdpartyStatus {
  available: boolean
  error?: string | null
  source: string
  hint?: string | null
}

export interface ThirdpartyEventItem {
  trade_date: string
  event_type: string
  direction: string
  direction_label: string
  event_key: string
  event_key_label: string
  level: number | null
  close: number | null
}

export interface ThirdpartyZoneItem {
  trade_date: string
  direction: string
  direction_label: string
  high: number | null
  low: number | null
}

export interface ThirdpartyPoolItem {
  formed_date: string
  side: string
  side_label: string
  kind: string
  kind_label: string
  price: number | null
  end_date: string | null
  swept_date: string | null
  status: string
  status_label: string
}

export interface ThirdpartySweepItem {
  trade_date: string
  direction: string
  direction_label: string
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
        summary?: Record<string, number>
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
