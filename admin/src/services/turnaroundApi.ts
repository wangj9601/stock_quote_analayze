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

export interface RiskSnapshotSummaryResp {
  success: boolean
  total_stocks: number
  non_standard_audit_count: number
  high_pledge_count: number
  high_other_rece_count: number
  severe_cash_debt_count: number
  high_goodwill_count: number
  neg_net_assets_count: number
  latest_annual_report_date?: string | null
  pledge_latest_date?: string | null
  opinion_breakdown: Array<{ opinion: string; count: number }>
}

export interface RiskSnapshotItem {
  code: string
  name: string
  industry: string
  board_segment: string
  annual_report_date?: string | null
  audit_opinion?: string | null
  is_non_standard_audit?: boolean | null
  audit_ann_date?: string | null
  latest_report_date?: string | null
  revenue_yi?: number | null
  deducted_net_profit_yi?: number | null
  net_assets_yi?: number | null
  debt_to_asset_ratio?: number | null
  ib_debt_ratio?: number | null
  cash_to_short_debt?: number | null
  goodwill_to_net_assets_ratio?: number | null
  other_rece_ratio?: number | null
  pledge_ratio?: number | null
  pledge_trade_date?: string | null
}

export interface RiskSnapshotListResp {
  success: boolean
  total: number
  page: number
  page_size: number
  items: RiskSnapshotItem[]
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
  getRiskSnapshotSummary() {
    return apiService.get<RiskSnapshotSummaryResp>(`${PREFIX}/risk-snapshot-summary`)
  },
  listRiskSnapshots(params: {
    only_non_standard_audit?: boolean
    audit_opinion?: string
    risk_filter?: string
    board_segments?: string
    keyword?: string
    page?: number
    page_size?: number
  }) {
    return apiService.get<RiskSnapshotListResp>(`${PREFIX}/risk-snapshots`, { params })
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
