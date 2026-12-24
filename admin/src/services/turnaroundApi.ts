/**
 * 困境反转策略管理端 API（垃圾股排雷查询 / 分类统计 / 触发预计算）
 */
import { apiService } from './api'

const PREFIX = '/turnaround'

export interface VetoCategoryStat {
  category: string
  count: number
}

export interface VetoSummaryResp {
  success: boolean
  trade_date: string | null
  available_dates: string[]
  total: number
  categories: VetoCategoryStat[]
}

export interface VetoStockItem {
  trade_date: string
  code: string
  name: string
  industry: string
  board_segment: string
  primary_category: string
  primary_reason: string
  categories: string[]
  veto_reasons: string[]
  fundamental_summary: {
    fina_summary?: {
      end_date?: string
      q_sales_yoy?: number | null
      q_profit_yoy?: number | null
      roe?: number | null
    } | null
    risk_notes?: string[]
  }
  updated_at?: string | null
}

export interface VetoListResp {
  success: boolean
  trade_date: string | null
  total: number
  page: number
  page_size: number
  items: VetoStockItem[]
}

export const turnaroundApi = {
  getStatus() {
    return apiService.get<any>(`${PREFIX}/status`)
  },
  getVetoSummary(trade_date?: string) {
    return apiService.get<VetoSummaryResp>(`${PREFIX}/veto-summary`, {
      params: trade_date ? { trade_date } : undefined
    })
  },
  listVetoStocks(params: {
    trade_date?: string
    keyword?: string
    category?: string
    board_segments?: string
    page?: number
    page_size?: number
  }) {
    return apiService.get<VetoListResp>(`${PREFIX}/veto-stocks`, { params })
  },
  triggerPrecompute(body?: {
    asof_date?: string
    boards?: string[]
    min_score?: number
    max_results?: number
  }) {
    return apiService.post<{ success: boolean; running: boolean; message: string }>(
      `${PREFIX}/precompute`,
      body || { boards: ['MAIN', 'SZ_SME', 'CYB', 'KCB'], min_score: 40, max_results: 1000 }
    )
  }
}

export default turnaroundApi
