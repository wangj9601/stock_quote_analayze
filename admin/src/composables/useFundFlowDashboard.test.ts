import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  TREND_DAYS_BY_PERIOD,
  desktopNetClass,
  formatFlowRange,
  formatPct,
  formatYi,
  formatYiSigned,
  netClass,
  sortBoardByNetInflowAsc,
  sortBoardByNetInflowDesc,
  sortStockByNetAsc,
  sortStockByNetDesc,
  useFundFlowDashboard,
  yuanToYi,
} from './useFundFlowDashboard'
import boardFundFlowService from '@/services/boardFundFlow.service'
import stockFundFlowRankService from '@/services/stockFundFlowRank.service'

describe('useFundFlowDashboard pure helpers', () => {
  it('defines TREND_DAYS_BY_PERIOD for day/week/month', () => {
    expect(TREND_DAYS_BY_PERIOD).toEqual({
      day: 20,
      week: 40,
      month: 60,
    })
  })

  it('formats yuan to yi with 2 decimals and sign via formatYi', () => {
    expect(formatYi(123456789)).toBe('+1.23')
    expect(formatYi(-250000000)).toBe('-2.50')
    expect(formatYi(0)).toBe('0.00')
    expect(formatYi(-100)).toBe('0.00')
    expect(formatYi(null)).toBe('--')
    expect(formatYi(undefined)).toBe('--')
    expect(formatYi(Number.NaN)).toBe('--')
    expect(formatYi(Number.POSITIVE_INFINITY)).toBe('--')
  })

  it('converts yuanToYi and formats signed yi strings', () => {
    expect(yuanToYi(150000000)).toBe(1.5)
    expect(yuanToYi(-45600000)).toBe(-0.46)
    expect(yuanToYi(null)).toBeNull()
    expect(yuanToYi(Number.NaN)).toBeNull()

    expect(formatYiSigned(1.234)).toBe('+1.23 亿')
    expect(formatYiSigned(-0.5)).toBe('-0.50 亿')
    expect(formatYiSigned(0)).toBe('0.00 亿')
    expect(formatYiSigned(null)).toBe('--')
  })

  it('formats signed percentages via formatPct', () => {
    expect(formatPct(1.234)).toBe('+1.23%')
    expect(formatPct(-0.5)).toBe('-0.50%')
    expect(formatPct(0)).toBe('0.00%')
    expect(formatPct(-0.001)).toBe('0.00%')
    expect(formatPct(1.234, false)).toBe('+1.23')
    expect(formatPct(-0.5, false)).toBe('-0.50')
    expect(formatPct(null)).toBe('--')
    expect(formatPct(undefined)).toBe('--')
    expect(formatPct(Number.NaN)).toBe('--')
  })

  it('returns semantic direction classes for mobile and desktop', () => {
    expect(netClass(10)).toBe('is-rise')
    expect(netClass(-0.01)).toBe('is-fall')
    expect(netClass(0)).toBe('')
    expect(netClass(null)).toBe('')
    expect(netClass(undefined)).toBe('')
    expect(netClass(Number.NaN)).toBe('')

    expect(desktopNetClass(10)).toBe('net-pos')
    expect(desktopNetClass(-0.01)).toBe('net-neg')
    expect(desktopNetClass(0)).toBe('')
    expect(desktopNetClass(null)).toBe('')
  })

  it('formats date ranges and sorts board/stock fund flow lists cleanly', () => {
    expect(formatFlowRange('2026-04-01', '2026-04-05')).toBe('2026-04-01 ~ 2026-04-05')
    expect(formatFlowRange('2026-04-05', '2026-04-05')).toBe('2026-04-05')
    expect(formatFlowRange(null, '2026-04-05')).toBe('2026-04-05')
    expect(formatFlowRange(null, null)).toBe('')

    const boards = [
      {
        board_kind: 'industry',
        board_code: 'B1',
        board_name: '板块1',
        trade_date: '2026-04-05',
        change_percent: 1.2,
        inflow_amount: 10e8,
        outflow_amount: 8e8,
        main_net_inflow: 2e8,
        source: 'ths',
      },
      {
        board_kind: 'industry',
        board_code: 'B2',
        board_name: '板块2',
        trade_date: '2026-04-05',
        change_percent: -1.1,
        inflow_amount: 5e8,
        outflow_amount: 8e8,
        main_net_inflow: -3e8,
        source: 'ths',
      },
      {
        board_kind: 'industry',
        board_code: 'B3',
        board_name: '板块3',
        trade_date: '2026-04-05',
        change_percent: null,
        inflow_amount: null,
        outflow_amount: null,
        main_net_inflow: null,
        source: 'ths',
      },
    ]
    expect(sortBoardByNetInflowAsc(boards).map((x) => x.board_code)).toEqual(['B2', 'B1'])
    expect(sortBoardByNetInflowDesc(boards).map((x) => x.board_code)).toEqual(['B1', 'B3', 'B2'])

    const stocks = [
      { code: '000001', name: '平安银行', net_amount: 1e8, inflow_amount: 2e8, outflow_amount: 1e8, turnover_amount: 3e8 },
      { code: '600519', name: '贵州茅台', net_amount: 5e8, inflow_amount: 8e8, outflow_amount: 3e8, turnover_amount: 11e8 },
      { code: '000002', name: '万科A', net_amount: -2e8, inflow_amount: 1e8, outflow_amount: 3e8, turnover_amount: 4e8 },
    ]
    expect(sortStockByNetAsc(stocks).map((x) => x.code)).toEqual(['000002', '000001', '600519'])
    expect(sortStockByNetDesc(stocks).map((x) => x.code)).toEqual(['600519', '000001', '000002'])
  })
})

describe('useFundFlowDashboard composable actions', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('loads board fund flow rank, handles empty and error states', async () => {
    const spy = vi.spyOn(boardFundFlowService, 'getRank').mockResolvedValueOnce({
      success: true,
      data: {
        period: 'day',
        period_label: '日',
        board_kind: 'industry',
        board_code_source: 'tonghuashun',
        trade_days: 1,
        start_date: '2026-04-05',
        end_date: '2026-04-05',
        count: 2,
        items: [
          {
            board_kind: 'industry',
            board_code: '881101',
            board_name: '半导体',
            trade_date: '2026-04-05',
            change_percent: 2.35,
            inflow_amount: 30e8,
            outflow_amount: 20e8,
            main_net_inflow: 10e8,
            source: 'ths',
          },
          {
            board_kind: 'industry',
            board_code: '881102',
            board_name: '白酒',
            trade_date: '2026-04-05',
            change_percent: -1.1,
            inflow_amount: 10e8,
            outflow_amount: 15e8,
            main_net_inflow: -5e8,
            source: 'ths',
          },
        ],
      },
    })

    const state = useFundFlowDashboard()
    const ok = await state.loadBoardKind('industry')
    expect(ok).toBe(true)
    expect(spy).toHaveBeenCalledWith({ board_kind: 'industry', period: 'day' })
    expect(state.industryCount.value).toBe(2)
    expect(state.industryRows.value.map((r) => r.board_code)).toEqual(['881102', '881101'])
    expect(state.industryTableRows.value.map((r) => r.board_code)).toEqual(['881101', '881102'])
    expect(state.boardFlowRangeText.value).toBe('2026-04-05')
    expect(state.industryEmpty.value).toBe(false)
    expect(state.industryError.value).toBe('')

    spy.mockResolvedValueOnce({
      success: false,
      message: '后端异常',
    })
    const okErr = await state.loadBoardKind('concept')
    expect(okErr).toBe(false)
    expect(state.conceptError.value).toBe('后端异常')
  })

  it('loads board constituents and stock fund flow rank', async () => {
    vi.spyOn(boardFundFlowService, 'getConstituents').mockResolvedValueOnce({
      success: true,
      data: {
        period: 'day',
        period_label: '日',
        board_kind: 'industry',
        board_code: '881101',
        board_code_source: 'tonghuashun',
        board_name: '半导体',
        cons_board_code: '881101',
        mapped_em_board_code: null,
        trade_days: 1,
        start_date: '2026-04-05',
        end_date: '2026-04-05',
        member_count: 2,
        count: 2,
        source: 'ths',
        items: [
          {
            code: '688981',
            name: '中芯国际',
            net_amount: 5e8,
            inflow_amount: 12e8,
            outflow_amount: 7e8,
            turnover_amount: 19e8,
            change_percent: 3.1,
            days_count: 1,
          },
          {
            code: '603501',
            name: '韦尔股份',
            net_amount: 8e8,
            inflow_amount: 15e8,
            outflow_amount: 7e8,
            turnover_amount: 22e8,
            change_percent: 4.5,
            days_count: 1,
          },
        ],
      },
    })

    vi.spyOn(stockFundFlowRankService, 'getRank').mockResolvedValueOnce({
      success: true,
      data: {
        period: 'week',
        period_label: '周',
        trade_days: 5,
        start_date: '2026-03-30',
        end_date: '2026-04-05',
        count: 1,
        items: [
          {
            code: '600519',
            name: '贵州茅台',
            net_amount: 12e8,
            inflow_amount: 20e8,
            outflow_amount: 8e8,
            turnover_amount: 28e8,
            days_count: 5,
          },
        ],
      },
    })

    const state = useFundFlowDashboard()
    const consOk = await state.openBoardConstituents('industry', '881101', '半导体')
    expect(consOk).toBe(true)
    expect(state.constituentsVisible.value).toBe(true)
    expect(state.constituentsTitle.value).toBe('半导体 · 成分股资金流向')
    expect(state.constituentsRows.value.map((r) => r.code)).toEqual(['603501', '688981'])

    state.stockFlowPeriod.value = 'week'
    const stockOk = await state.loadStockFlowRank()
    expect(stockOk).toBe(true)
    expect(state.stockFlowCount.value).toBe(1)
    expect(state.stockFlowPeriodLabel.value).toBe('周')
    expect(state.stockFlowRangeText.value).toBe('2026-03-30 ~ 2026-04-05')
  })
})
