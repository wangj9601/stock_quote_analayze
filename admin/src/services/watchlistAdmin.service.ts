import { apiService } from './api'

const PREFIX = '/watchlist'

export interface WatchlistSummary {
  total_records: number
  distinct_stocks: number
  distinct_users: number
}

export interface WatchlistUserOption {
  user_id: number
  username: string
  watchlist_count: number
}

export interface WatchlistStockAggItem {
  stock_code: string
  raw_codes: string[]
  stock_name: string
  record_count: number
  user_count: number
  usernames: string[]
  groups: string[]
  latest_created_at: string | null
}

export interface WatchlistRecordItem {
  id: number
  user_id: number
  username: string
  stock_code: string
  stock_name: string
  group_name: string
  created_at: string | null
}

export interface WatchlistQueryParams {
  keyword?: string
  user_id?: number | null
  group_name?: string
  page?: number
  page_size?: number
}

function buildSearchParams(params: WatchlistQueryParams): string {
  const q = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => {
    if (v === undefined || v === null || v === '') return
    q.set(k, String(v))
  })
  const s = q.toString()
  return s ? `?${s}` : ''
}

export const watchlistAdminService = {
  listUsers() {
    return apiService.get(`${PREFIX}/users`) as Promise<{
      success: boolean
      data: { items: WatchlistUserOption[] }
    }>
  },

  listStocks(params: WatchlistQueryParams) {
    return apiService.get(`${PREFIX}/stocks${buildSearchParams(params)}`) as Promise<{
      success: boolean
      data: {
        items: WatchlistStockAggItem[]
        total: number
        page: number
        page_size: number
        summary: WatchlistSummary
      }
    }>
  },

  listRecords(params: WatchlistQueryParams) {
    return apiService.get(`${PREFIX}/records${buildSearchParams(params)}`) as Promise<{
      success: boolean
      data: {
        items: WatchlistRecordItem[]
        total: number
        page: number
        page_size: number
        summary: WatchlistSummary
      }
    }>
  },

  forceDeleteStocks(payload: { stock_codes: string[]; user_id?: number | null }) {
    return apiService.post(`${PREFIX}/force-delete-stocks`, payload) as Promise<{
      success: boolean
      message?: string
      data: {
        deleted_count: number
        affected_users: number
        stock_codes: string[]
        user_id: number | null
      }
    }>
  },

  batchDeleteRecords(ids: number[]) {
    return apiService.post(`${PREFIX}/batch-delete-records`, { ids }) as Promise<{
      success: boolean
      message?: string
      data: { deleted_count: number }
    }>
  },

  deleteRecord(id: number) {
    return apiService.delete(`${PREFIX}/records/${id}`) as Promise<{
      success: boolean
      message?: string
      data: { deleted_id: number }
    }>
  },
}
