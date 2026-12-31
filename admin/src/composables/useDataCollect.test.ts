import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import axios from 'axios'
import {
  DATA_COLLECT_INDICATOR_KEYS,
  DATA_COLLECT_INDICATORS,
  DATA_COLLECT_MARKETS,
  buildHistoryCollectPayload,
  getCollectAuthHeader,
  parseStockCodes,
  useDataCollectTasks,
  withCollectAuth,
} from './useDataCollect'

const redirectMock = vi.hoisted(() => vi.fn())
vi.mock('@/utils/authRedirect', () => ({
  redirectToAdminLogin: redirectMock,
}))

describe('useDataCollect constants & pure helpers', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('exposes all 6 markets and exact 7 indicator definitions', () => {
    expect(DATA_COLLECT_MARKETS.map((m) => [m.key, m.label])).toEqual([
      ['ashare', 'A股历史'],
      ['ashare_realtime', 'A股实时'],
      ['hkshare', '港股历史'],
      ['hkshare_realtime', '港股实时'],
      ['etf', 'ETF'],
      ['calendar', '采集日历'],
    ])

    expect(DATA_COLLECT_INDICATORS).toEqual([
      { key: 'ma', label: 'MA移动平均线' },
      { key: 'mavol', label: 'MAVOL成交量移动平均线' },
      { key: 'kdj', label: 'KDJ随机指标' },
      { key: 'rsi', label: 'RSI相对强弱指标' },
      { key: 'boll', label: 'BOLL布林带' },
      { key: 'pvfrs', label: 'PVFRS指标' },
      { key: 'icost', label: '无穷成本均线' },
    ])
    expect(DATA_COLLECT_INDICATOR_KEYS).toEqual([
      'ma',
      'mavol',
      'kdj',
      'rsi',
      'boll',
      'pvfrs',
      'icost',
    ])
  })

  it('parseStockCodes splits by comma, Chinese comma, whitespace, and newlines, deduplicating in order', () => {
    expect(parseStockCodes('')).toEqual([])
    expect(parseStockCodes('  \n\t , ， ')).toEqual([])
    expect(parseStockCodes('000001, 000002，000858\n000001\r\n 600519   000002')).toEqual([
      '000001',
      '000002',
      '000858',
      '600519',
    ])
  })

  it('buildHistoryCollectPayload builds single, multiple, all, specified, and sync_realtime payloads', () => {
    const single = buildHistoryCollectPayload({
      startDate: '2026-01-01',
      endDate: '2026-01-10',
      collectionType: 'single',
      singleStockCode: ' 000001 ',
      testMode: true,
      indicators: ['ma', 'pvfrs'],
    })
    expect(single).toEqual({
      start_date: '2026-01-01',
      end_date: '2026-01-10',
      test_mode: true,
      indicators: ['ma', 'pvfrs'],
      stock_codes: ['000001'],
    })

    const multiple = buildHistoryCollectPayload({
      startDate: '2026-01-01',
      endDate: '2026-01-10',
      collectionType: 'multiple',
      stockCodesText: '000001\n000002，000858,000001',
      indicators: [],
    })
    expect(multiple).toEqual({
      start_date: '2026-01-01',
      end_date: '2026-01-10',
      test_mode: false,
      indicators: [],
      stock_codes: ['000001', '000002', '000858'],
    })

    const all = buildHistoryCollectPayload({
      startDate: '2026-01-01',
      endDate: '2026-01-10',
      collectionType: 'all',
      testMode: false,
    })
    expect(all).toEqual({
      start_date: '2026-01-01',
      end_date: '2026-01-10',
      test_mode: false,
      full_collection_mode: true,
    })

    const hkSync = buildHistoryCollectPayload({
      startDate: '2026-02-01',
      endDate: '2026-02-05',
      collectionType: 'sync_realtime',
      market: 'HK',
      forceUpdate: true,
    })
    expect(hkSync).toEqual({
      start_date: '2026-02-01',
      end_date: '2026-02-05',
      test_mode: false,
      market: 'HK',
      force_update: true,
      sync_from_realtime: true,
    })
  })

  it('getCollectAuthHeader and withCollectAuth handle missing or present localStorage tokens safely', () => {
    expect(getCollectAuthHeader()).toEqual({})

    const storage = new Map<string, string>([
      ['token', 'fallback-token'],
      ['admin_token', 'admin-jwt-123'],
    ])
    vi.stubGlobal('localStorage', {
      getItem: (k: string) => storage.get(k) ?? null,
    })

    expect(getCollectAuthHeader()).toEqual({ Authorization: 'Bearer admin-jwt-123' })
    expect(
      withCollectAuth({ params: { market: 'CN' }, headers: { 'X-Custom': 'yes' } })
    ).toEqual({
      params: { market: 'CN' },
      headers: {
        Authorization: 'Bearer admin-jwt-123',
        'X-Custom': 'yes',
      },
    })

    storage.delete('admin_token')
    expect(getCollectAuthHeader()).toEqual({ Authorization: 'Bearer fallback-token' })
  })
})

describe('useDataCollectTasks', () => {
  beforeEach(() => {
    redirectMock.mockClear()
    vi.restoreAllMocks()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('loads tasks across supported response shapes and tracks currentTaskIsRunning', async () => {
    const getSpy = vi.spyOn(axios, 'get').mockImplementation(async (url: string) => {
      if (url.endsWith('/api/data-collection/tasks')) {
        return {
          data: {
            tasks: [
              {
                task_id: 't-1',
                status: 'running',
                progress: 45,
                total_stocks: 100,
                processed_stocks: 45,
                success_count: 44,
                failed_count: 1,
                collected_count: 1200,
                skipped_count: 0,
                start_time: '2026-04-10T09:00:00Z',
                failed_details: [],
              },
            ],
          },
        }
      }
      if (url.endsWith('/api/data-collection/current-task')) {
        return {
          data: {
            current_task: {
              task_id: 't-1',
              status: 'running',
              start_time: '2026-04-10T09:00:00Z',
            },
          },
        }
      }
      throw new Error(`Unexpected url ${url}`)
    })

    const state = useDataCollectTasks({ autoWatch: false })
    await state.refreshAll()

    expect(getSpy).toHaveBeenCalledTimes(2)
    expect(state.tasks.value).toHaveLength(1)
    expect(state.tasks.value[0].task_id).toBe('t-1')
    expect(state.currentTaskIsRunning.value).toBe(true)

    const delSpy = vi.spyOn(axios, 'delete').mockResolvedValueOnce({ data: { success: true } })
    await state.cancelTask('t-1')
    expect(delSpy).toHaveBeenCalledWith('/api/data-collection/tasks/t-1', expect.any(Object))
  })

  it('redirects to admin login on 401 responses', async () => {
    vi.spyOn(axios, 'get').mockRejectedValue({
      isAxiosError: true,
      response: { status: 401, data: { detail: 'Unauthorized' } },
    })

    const state = useDataCollectTasks({ autoWatch: false })
    await state.loadTasks()
    expect(redirectMock).toHaveBeenCalledTimes(1)
    expect(state.tasks.value).toEqual([])

    await state.loadCurrentTask()
    expect(redirectMock).toHaveBeenCalledTimes(2)
  })
})
