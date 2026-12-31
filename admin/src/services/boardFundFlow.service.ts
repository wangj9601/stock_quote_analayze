/**
 * 板块资金流向：业务接口 `/api/board_fund_flow/*`（非 /api/admin 前缀）。
 * 与 screeningPublicApi 一样走同源绝对路径，避免 apiService baseURL=/api/admin 拼接错误。
 */
import { handleFetchUnauthorized } from '@/utils/authRedirect'

export type BoardFundFlowRankPeriod = 'day' | 'week' | 'month'

export interface BoardFundFlowTodayItem {
  board_kind: string
  board_code: string
  board_name: string | null
  trade_date: string
  change_percent: number | null
  inflow_amount: number | null
  outflow_amount: number | null
  main_net_inflow: number | null
  source: string | null
  days_count?: number | null
}

export interface BoardFundFlowTodayData {
  trade_date: string | null
  items: BoardFundFlowTodayItem[]
  count: number
}

export interface BoardFundFlowTodayResponse {
  success: boolean
  data?: BoardFundFlowTodayData
  message?: string
}

export interface BoardFundFlowTodayParams {
  board_kind: 'industry' | 'concept'
  board_code_source?: string
  trade_date?: string
}

export interface BoardFundFlowRankData {
  period: BoardFundFlowRankPeriod
  period_label: string
  board_kind: string
  board_code_source: string
  trade_days: number
  start_date: string | null
  end_date: string | null
  items: BoardFundFlowTodayItem[]
  count: number
}

export interface BoardFundFlowRankResponse {
  success: boolean
  data?: BoardFundFlowRankData
  message?: string
}

export interface BoardFundFlowRankParams {
  board_kind: 'industry' | 'concept'
  period?: BoardFundFlowRankPeriod
  board_code_source?: string
  trade_date?: string
}

export interface BoardConstituentFundFlowItem {
  code: string
  name: string
  net_amount: number | null
  inflow_amount: number | null
  outflow_amount: number | null
  turnover_amount: number | null
  change_percent: number | null
  days_count: number
}

export interface BoardConstituentFundFlowData {
  period: BoardFundFlowRankPeriod
  period_label: string
  board_kind: string
  board_code: string
  board_code_source: string
  board_name: string | null
  cons_board_code: string | null
  mapped_em_board_code: string | null
  trade_days: number
  start_date: string | null
  end_date: string | null
  member_count: number
  items: BoardConstituentFundFlowItem[]
  count: number
  source: string
  message?: string
}

export interface BoardConstituentFundFlowResponse {
  success: boolean
  data?: BoardConstituentFundFlowData
  message?: string
}

export interface BoardConstituentFundFlowParams {
  board_kind: 'industry' | 'concept'
  board_code: string
  period?: BoardFundFlowRankPeriod
  board_code_source?: string
  trade_date?: string
}

export interface BoardFundFlowTrendEntity {
  board_code: string
  board_name: string | null
  window_net: number | null
  main_net_inflow: Array<number | null>
}

export interface BoardFundFlowTrendSeriesData {
  period: BoardFundFlowRankPeriod
  period_label: string
  board_kind: string
  board_code_source: string
  trend_days: number
  start_date: string | null
  end_date: string | null
  dates: string[]
  aggregate: {
    main_net_inflow: Array<number | null>
    inflow_amount: Array<number | null>
    outflow_amount: Array<number | null>
  }
  top_entities: BoardFundFlowTrendEntity[]
}

export interface BoardFundFlowTrendSeriesResponse {
  success: boolean
  data?: BoardFundFlowTrendSeriesData
  message?: string
}

export interface BoardFundFlowTrendSeriesParams {
  board_kind: 'industry' | 'concept'
  period?: BoardFundFlowRankPeriod
  board_code_source?: string
  trade_date?: string
  top_n?: number
}

export const BOARD_FUND_FLOW_RANK_PERIODS: {
  value: BoardFundFlowRankPeriod
  label: string
}[] = [
  { value: 'day', label: '日' },
  { value: 'week', label: '周' },
  { value: 'month', label: '月' },
]

function authHeaders(): HeadersInit {
  const token = localStorage.getItem('admin_token')
  const h: Record<string, string> = {}
  if (token) h.Authorization = `Bearer ${token}`
  return h
}

export async function getBoardFundFlowToday(
  params: BoardFundFlowTodayParams
): Promise<BoardFundFlowTodayResponse> {
  const q = new URLSearchParams()
  q.set('board_kind', params.board_kind)
  q.set('board_code_source', params.board_code_source || 'tonghuashun')
  if (params.trade_date) q.set('trade_date', params.trade_date)

  const url = `/api/board_fund_flow/today?${q.toString()}`
  const res = await fetch(url, { headers: authHeaders() })
  const text = await res.text()
  let body: BoardFundFlowTodayResponse = { success: false }
  try {
    body = text ? (JSON.parse(text) as BoardFundFlowTodayResponse) : body
  } catch {
    body = { success: false, message: text?.slice(0, 200) || `HTTP ${res.status}` }
  }
  if (!res.ok) {
    handleFetchUnauthorized(res)
    return {
      success: false,
      message: body.message || `请求失败(${res.status})`,
    }
  }
  return body
}

export async function getBoardFundFlowRank(
  params: BoardFundFlowRankParams
): Promise<BoardFundFlowRankResponse> {
  const q = new URLSearchParams()
  q.set('board_kind', params.board_kind)
  q.set('period', params.period || 'day')
  q.set('board_code_source', params.board_code_source || 'tonghuashun')
  if (params.trade_date) q.set('trade_date', params.trade_date)

  const url = `/api/board_fund_flow/rank?${q.toString()}`
  const res = await fetch(url, { headers: authHeaders() })
  const text = await res.text()
  let body: BoardFundFlowRankResponse = { success: false }
  try {
    body = text ? (JSON.parse(text) as BoardFundFlowRankResponse) : body
  } catch {
    body = { success: false, message: text?.slice(0, 200) || `HTTP ${res.status}` }
  }
  if (!res.ok) {
    handleFetchUnauthorized(res)
    return {
      success: false,
      message: body.message || `请求失败(${res.status})`,
    }
  }
  return body
}

export async function getBoardConstituentFundFlow(
  params: BoardConstituentFundFlowParams
): Promise<BoardConstituentFundFlowResponse> {
  const q = new URLSearchParams()
  q.set('board_kind', params.board_kind)
  q.set('board_code', params.board_code)
  q.set('period', params.period || 'day')
  q.set('board_code_source', params.board_code_source || 'tonghuashun')
  if (params.trade_date) q.set('trade_date', params.trade_date)

  const url = `/api/board_fund_flow/constituents?${q.toString()}`
  const res = await fetch(url, { headers: authHeaders() })
  const text = await res.text()
  let body: BoardConstituentFundFlowResponse = { success: false }
  try {
    body = text ? (JSON.parse(text) as BoardConstituentFundFlowResponse) : body
  } catch {
    body = { success: false, message: text?.slice(0, 200) || `HTTP ${res.status}` }
  }
  if (!res.ok) {
    handleFetchUnauthorized(res)
    return {
      success: false,
      message: body.message || `请求失败(${res.status})`,
    }
  }
  return body
}

export async function getBoardFundFlowTrendSeries(
  params: BoardFundFlowTrendSeriesParams
): Promise<BoardFundFlowTrendSeriesResponse> {
  const q = new URLSearchParams()
  q.set('board_kind', params.board_kind)
  q.set('period', params.period || 'day')
  q.set('board_code_source', params.board_code_source || 'tonghuashun')
  if (params.trade_date) q.set('trade_date', params.trade_date)
  if (params.top_n != null) q.set('top_n', String(params.top_n))

  const url = `/api/board_fund_flow/trend_series?${q.toString()}`
  const res = await fetch(url, { headers: authHeaders() })
  const text = await res.text()
  let body: BoardFundFlowTrendSeriesResponse = { success: false }
  try {
    body = text ? (JSON.parse(text) as BoardFundFlowTrendSeriesResponse) : body
  } catch {
    body = { success: false, message: text?.slice(0, 200) || `HTTP ${res.status}` }
  }
  if (!res.ok) {
    handleFetchUnauthorized(res)
    return {
      success: false,
      message: body.message || `请求失败(${res.status})`,
    }
  }
  return body
}

const boardFundFlowService = {
  getToday: getBoardFundFlowToday,
  getRank: getBoardFundFlowRank,
  getConstituents: getBoardConstituentFundFlow,
  getTrendSeries: getBoardFundFlowTrendSeries,
  periods: BOARD_FUND_FLOW_RANK_PERIODS,
}

export default boardFundFlowService
