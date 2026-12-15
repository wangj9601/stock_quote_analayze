import { apiService } from './api'

const PREFIX = '/smc-liquidity'

export interface LiquiditySweepItem {
  id: number
  code: string
  name: string
  market_type: string
  period: string
  trade_date: string
  direction: string
  direction_label: string
  pool_side: string
  pool_kind: string
  pool_price: number | null
  pool_date: string | null
  wick: number | null
  close: number | null
  penetration_pct: number | null
  price_adjust: string
  detail?: Record<string, unknown>
}

export interface LiquiditySweepRow {
  trade_date: string
  event_type?: string
  direction: string
  direction_label: string
  event_key_label: string
  level: number | null
  close: number | null
  pool_side?: string
  pool_kind?: string
  pool_price?: number | null
  pool_date?: string | null
}

export interface LiquidityPoolItem {
  side: string
  side_label: string
  kind: string
  kind_label: string
  price: number
  date: string
  status: string
  status_label: string
  swept_date: string | null
  broken_date: string | null
  distance_pct: number | null
  member_count: number
}

export interface LiquidityAnswer {
  asked: string
  value: string
  text: string
}

export interface LiquidityTradePlan {
  valid: boolean
  invalid_reason?: string | null
  direction: string
  entry_ref: number | null
  entry_source?: string | null
  stop_loss: number | null
  risk_pct: number | null
  tp1: number | null
  tp1_source?: string | null
  tp2: number | null
  tp2_source?: string | null
  rr_tp1: number | null
  rr_tp2: number | null
  rr_grade: string | null
  rr_grade_label: string | null
  note?: string | null
}

export interface LiquidityRecomputePayload {
  trade_date?: string
  start_date?: string
  end_date?: string
  stock_codes?: string[]
  market_type?: string
  period?: string
}

export const smcLiquidityService = {
  listSweeps(params: Record<string, string | number | undefined>) {
    const q = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v === undefined || v === null || v === '') return
      q.set(k, String(v))
    })
    const qs = q.toString()
    return apiService.get(`${PREFIX}/sweeps${qs ? `?${qs}` : ''}`) as Promise<{
      success: boolean
      data: {
        items: LiquiditySweepItem[]
        total: number
        page: number
        page_size: number
        summary: { total: number; bullish: number; bearish: number }
      }
    }>
  },

  recompute(payload: LiquidityRecomputePayload) {
    return apiService.post(`${PREFIX}/recompute`, payload, {
      timeout: 300000,
    }) as Promise<{
      success: boolean
      data: Record<string, any>
    }>
  },

  pools(params: {
    code?: string
    asof?: string
    market_type: string
    period: string
    page?: number
    page_size?: number
    source?: 'snapshot' | 'live'
  }) {
    const q = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v === undefined || v === null || v === '') return
      q.set(k, String(v))
    })
    return apiService.get(`${PREFIX}/pools?${q.toString()}`) as Promise<{
      success: boolean
      data: {
        ok: boolean
        mode?: 'one' | 'list'
        source?: 'snapshot' | 'live'
        error?: string | null
        code: string
        name: string
        asof: string
        market_type?: string
        period?: string
        last_close: number | null
        price_adjust: string
        open_count: number
        swept_count: number
        broken_count: number
        sweep_count?: number
        sweep_bullish?: number
        sweep_bearish?: number
        pools: LiquidityPoolItem[]
        sweeps?: LiquiditySweepRow[]
        answers: Record<string, LiquidityAnswer>
        trade_plan?: LiquidityTradePlan | null
        page?: number
        page_size?: number
        total?: number
        items?: Array<{
          ok: boolean
          error?: string | null
          code: string
          name: string
          asof?: string
          last_close?: number | null
          price_adjust?: string
          open_count?: number
          swept_count?: number
          broken_count?: number
          pools?: LiquidityPoolItem[]
        }>
        summary?: { symbols: number; open: number; swept: number; broken: number }
      }
    }>
  },

  recomputePoolSnapshots(payload: {
    trade_date?: string
    start_date?: string
    end_date?: string
    stock_codes?: string[]
  }) {
    return apiService.post(`${PREFIX}/pools/recompute`, payload, {
      timeout: 600000,
    }) as Promise<{
      success: boolean
      data: Record<string, any>
    }>
  },
}
