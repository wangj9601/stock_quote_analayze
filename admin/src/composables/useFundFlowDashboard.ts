import { computed, ref } from 'vue'
import boardFundFlowService, {
  BOARD_FUND_FLOW_RANK_PERIODS,
  type BoardConstituentFundFlowItem,
  type BoardFundFlowRankPeriod,
  type BoardFundFlowTodayItem,
  type BoardFundFlowTrendSeriesData,
} from '@/services/boardFundFlow.service'
import stockFundFlowRankService, {
  STOCK_FUND_FLOW_RANK_PERIODS,
  type StockFundFlowRankItem,
  type StockFundFlowRankPeriod,
  type StockFundFlowTrendSeriesData,
} from '@/services/stockFundFlowRank.service'

export const TREND_DAYS_BY_PERIOD: Record<BoardFundFlowRankPeriod, number> = {
  day: 20,
  week: 40,
  month: 60,
}

export function yuanToYi(yuan: number | null | undefined): number | null {
  if (yuan == null || !Number.isFinite(Number(yuan))) return null
  const rounded = Math.round((Number(yuan) / 1e8) * 100) / 100
  return Object.is(rounded, -0) ? 0 : rounded
}

export function formatYi(val: number | null | undefined): string {
  const yi = yuanToYi(val)
  if (yi == null) return '--'
  const sign = yi > 0 ? '+' : ''
  return `${sign}${yi.toFixed(2)}`
}

export function formatYiSigned(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(Number(val))) return '--'
  const n = Math.round(Number(val) * 100) / 100
  const safe = Object.is(n, -0) ? 0 : n
  const sign = safe > 0 ? '+' : ''
  return `${sign}${safe.toFixed(2)} 亿`
}

export function formatPct(val: number | null | undefined, withSymbol = true): string {
  if (val == null || !Number.isFinite(Number(val))) return '--'
  const rounded = Math.round(Number(val) * 100) / 100
  const safe = Object.is(rounded, -0) ? 0 : rounded
  const sign = safe > 0 ? '+' : ''
  const suffix = withSymbol ? '%' : ''
  return `${sign}${safe.toFixed(2)}${suffix}`
}

export function netClass(val: number | null | undefined): 'is-rise' | 'is-fall' | '' {
  if (val == null || !Number.isFinite(Number(val))) return ''
  const n = Number(val)
  if (n > 0) return 'is-rise'
  if (n < 0) return 'is-fall'
  return ''
}

export function desktopNetClass(val: number | null | undefined): 'net-pos' | 'net-neg' | '' {
  const cls = netClass(val)
  if (cls === 'is-rise') return 'net-pos'
  if (cls === 'is-fall') return 'net-neg'
  return ''
}

export function formatFlowRange(
  start: string | null | undefined,
  end: string | null | undefined
): string {
  if (start && end && start !== end) return `${start} ~ ${end}`
  return end || start || ''
}

export function formatSlope(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(Number(val))) return '--'
  const v = Number(val)
  const abs = Math.abs(v)
  const digits = abs >= 0.01 ? 4 : abs >= 0.001 ? 5 : 6
  const sign = v > 0 ? '+' : ''
  return `${sign}${v.toFixed(digits)}`
}

export function sortBoardByNetInflowAsc(
  items: BoardFundFlowTodayItem[]
): BoardFundFlowTodayItem[] {
  return [...items]
    .filter((x) => x.main_net_inflow != null && Number.isFinite(Number(x.main_net_inflow)))
    .sort((a, b) => Number(a.main_net_inflow) - Number(b.main_net_inflow))
}

export function sortBoardByNetInflowDesc(
  items: BoardFundFlowTodayItem[]
): BoardFundFlowTodayItem[] {
  return [...items].sort(
    (a, b) => Number(b.main_net_inflow || 0) - Number(a.main_net_inflow || 0)
  )
}

export function sortStockByNetAsc(items: StockFundFlowRankItem[]): StockFundFlowRankItem[] {
  return [...items]
    .filter((x) => x.net_amount != null && Number.isFinite(Number(x.net_amount)))
    .sort((a, b) => Number(a.net_amount) - Number(b.net_amount))
}

export function sortStockByNetDesc(items: StockFundFlowRankItem[]): StockFundFlowRankItem[] {
  return [...items].sort((a, b) => Number(b.net_amount || 0) - Number(a.net_amount || 0))
}

export function useFundFlowDashboard() {
  // ---- Board fund flow (industry & concept) ----
  const boardFlowPeriods = BOARD_FUND_FLOW_RANK_PERIODS
  const boardFlowPeriod = ref<BoardFundFlowRankPeriod>('day')
  const boardFlowPeriodLabel = ref('日')
  const boardFlowRangeText = ref('')
  const boardTrendDaysText = computed(
    () => String(TREND_DAYS_BY_PERIOD[boardFlowPeriod.value] || 20)
  )

  const industryRows = ref<BoardFundFlowTodayItem[]>([])
  const conceptRows = ref<BoardFundFlowTodayItem[]>([])
  const industryLoading = ref(false)
  const conceptLoading = ref(false)
  const industryEmpty = ref(false)
  const conceptEmpty = ref(false)
  const industryError = ref('')
  const conceptError = ref('')
  const industryCount = ref(0)
  const conceptCount = ref(0)
  const industryTrendCache = ref<BoardFundFlowTrendSeriesData | null>(null)
  const conceptTrendCache = ref<BoardFundFlowTrendSeriesData | null>(null)

  const industryTableRows = computed(() => sortBoardByNetInflowDesc(industryRows.value))
  const conceptTableRows = computed(() => sortBoardByNetInflowDesc(conceptRows.value))

  let industryReqSeq = 0
  let conceptReqSeq = 0

  async function loadBoardKind(kind: 'industry' | 'concept'): Promise<boolean> {
    const isIndustry = kind === 'industry'
    const seq = isIndustry ? ++industryReqSeq : ++conceptReqSeq
    if (isIndustry) {
      industryLoading.value = true
      industryError.value = ''
      industryEmpty.value = false
    } else {
      conceptLoading.value = true
      conceptError.value = ''
      conceptEmpty.value = false
    }
    try {
      const resp = await boardFundFlowService.getRank({
        board_kind: kind,
        period: boardFlowPeriod.value,
      })
      if (seq !== (isIndustry ? industryReqSeq : conceptReqSeq)) return false
      if (!resp.success) {
        throw new Error(resp.message || '加载失败')
      }
      const items = resp.data?.items || []
      boardFlowPeriodLabel.value = resp.data?.period_label || '日'
      const range = formatFlowRange(resp.data?.start_date, resp.data?.end_date)
      if (range) boardFlowRangeText.value = range
      if (isIndustry) {
        industryCount.value = items.length
      } else {
        conceptCount.value = items.length
      }
      if (!items.length) {
        if (isIndustry) {
          industryEmpty.value = true
          industryRows.value = []
        } else {
          conceptEmpty.value = true
          conceptRows.value = []
        }
        return false
      }
      const sorted = sortBoardByNetInflowAsc(items)
      if (isIndustry) {
        industryRows.value = sorted
      } else {
        conceptRows.value = sorted
      }
      return true
    } catch (e: unknown) {
      if (seq !== (isIndustry ? industryReqSeq : conceptReqSeq)) return false
      const msg = e instanceof Error ? e.message : '加载失败'
      if (isIndustry) industryError.value = msg
      else conceptError.value = msg
      return false
    } finally {
      if (seq === (isIndustry ? industryReqSeq : conceptReqSeq)) {
        if (isIndustry) industryLoading.value = false
        else conceptLoading.value = false
      }
    }
  }

  async function loadBoardTrend(kind: 'industry' | 'concept'): Promise<boolean> {
    const isIndustry = kind === 'industry'
    const seq = isIndustry ? ++industryReqSeq : ++conceptReqSeq
    if (isIndustry) {
      industryLoading.value = true
      industryError.value = ''
    } else {
      conceptLoading.value = true
      conceptError.value = ''
    }
    try {
      const resp = await boardFundFlowService.getTrendSeries({
        board_kind: kind,
        period: boardFlowPeriod.value,
        top_n: 5,
      })
      if (seq !== (isIndustry ? industryReqSeq : conceptReqSeq)) return false
      if (!resp.success) throw new Error(resp.message || '加载趋势失败')
      const data = resp.data
      if (!data?.dates?.length) {
        if (isIndustry) {
          industryEmpty.value = true
          industryTrendCache.value = null
        } else {
          conceptEmpty.value = true
          conceptTrendCache.value = null
        }
        return false
      }
      if (isIndustry) {
        industryEmpty.value = false
        industryTrendCache.value = data
        industryCount.value = data.top_entities?.length || 0
      } else {
        conceptEmpty.value = false
        conceptTrendCache.value = data
        conceptCount.value = data.top_entities?.length || 0
      }
      boardFlowPeriodLabel.value = data.period_label || boardFlowPeriodLabel.value
      const range = formatFlowRange(data.start_date, data.end_date)
      if (range) boardFlowRangeText.value = range
      return true
    } catch (e: unknown) {
      if (seq !== (isIndustry ? industryReqSeq : conceptReqSeq)) return false
      const msg = e instanceof Error ? e.message : '加载趋势失败'
      if (isIndustry) industryError.value = msg
      else conceptError.value = msg
      return false
    } finally {
      if (seq === (isIndustry ? industryReqSeq : conceptReqSeq)) {
        if (isIndustry) industryLoading.value = false
        else conceptLoading.value = false
      }
    }
  }

  function clearBoardTrendCache(): void {
    industryTrendCache.value = null
    conceptTrendCache.value = null
  }

  // ---- Board constituents ----
  const constituentsVisible = ref(false)
  const constituentsLoading = ref(false)
  const constituentsEmpty = ref(false)
  const constituentsError = ref('')
  const constituentsEmptyMsg = ref('')
  const constituentsTitle = ref('板块成分股资金流向')
  const constituentsMetaText = ref('')
  const constituentsRows = ref<BoardConstituentFundFlowItem[]>([])
  const constituentsPeriodLabel = ref('日')
  const constituentsBoardKind = ref<'industry' | 'concept'>('industry')
  const constituentsBoardCode = ref('')
  const constituentsBoardName = ref('')

  const constituentsTableRows = computed(() =>
    [...constituentsRows.value].sort((a, b) => {
      const av = a.net_amount == null ? Number.NEGATIVE_INFINITY : Number(a.net_amount)
      const bv = b.net_amount == null ? Number.NEGATIVE_INFINITY : Number(b.net_amount)
      return bv - av
    })
  )

  let constituentsReqSeq = 0

  async function openBoardConstituents(
    kind: 'industry' | 'concept',
    boardCode: string,
    boardName: string,
    periodOverride?: BoardFundFlowRankPeriod
  ): Promise<boolean> {
    const seq = ++constituentsReqSeq
    constituentsBoardKind.value = kind
    constituentsBoardCode.value = boardCode
    constituentsBoardName.value = boardName || boardCode
    constituentsVisible.value = true
    constituentsLoading.value = true
    constituentsEmpty.value = false
    constituentsError.value = ''
    constituentsEmptyMsg.value = ''
    constituentsRows.value = []
    constituentsTitle.value = `${boardName || boardCode} · 成分股资金流向`
    constituentsMetaText.value = ''
    try {
      const resp = await boardFundFlowService.getConstituents({
        board_kind: kind,
        board_code: boardCode,
        period: periodOverride || boardFlowPeriod.value,
      })
      if (seq !== constituentsReqSeq) return false
      if (!resp.success) throw new Error(resp.message || '加载失败')
      const data = resp.data
      const items = data?.items || []
      const name = data?.board_name || boardName || boardCode
      constituentsBoardName.value = name
      constituentsTitle.value = `${name} · 成分股资金流向`
      constituentsPeriodLabel.value = data?.period_label || boardFlowPeriodLabel.value || '日'
      const range = formatFlowRange(data?.start_date, data?.end_date)
      const withFlow = items.filter((x) => x.net_amount != null).length
      const kindLabel = kind === 'concept' ? '概念' : '行业'
      constituentsMetaText.value = [
        kindLabel,
        `${constituentsPeriodLabel.value}净流入`,
        range || null,
        data?.member_count != null ? `成分 ${data.member_count} 只` : null,
        withFlow ? `有资金流 ${withFlow} 只` : null,
        '同花顺',
      ]
        .filter(Boolean)
        .join(' · ')

      if (!items.length) {
        constituentsEmpty.value = true
        constituentsEmptyMsg.value =
          data?.message || '暂无成分股资金流（请先同步成分股并日采同花顺资金流向）'
        return false
      }
      constituentsRows.value = [...items].sort(
        (a, b) => Number(b.net_amount || 0) - Number(a.net_amount || 0)
      )
      return true
    } catch (e: unknown) {
      if (seq !== constituentsReqSeq) return false
      constituentsError.value = e instanceof Error ? e.message : '加载失败'
      return false
    } finally {
      if (seq === constituentsReqSeq) {
        constituentsLoading.value = false
      }
    }
  }

  function resetConstituents(): void {
    constituentsRows.value = []
    constituentsError.value = ''
    constituentsEmpty.value = false
    constituentsEmptyMsg.value = ''
  }

  // ---- Stock fund flow rank & trend ----
  const stockFlowPeriods = STOCK_FUND_FLOW_RANK_PERIODS
  const stockFlowPeriod = ref<StockFundFlowRankPeriod>('day')
  const stockFlowLoading = ref(false)
  const stockFlowEmpty = ref(false)
  const stockFlowError = ref('')
  const stockFlowCount = ref(0)
  const stockFlowPeriodLabel = ref('日')
  const stockFlowRangeText = ref('')
  const stockFlowRows = ref<StockFundFlowRankItem[]>([])
  const stockTrendCache = ref<StockFundFlowTrendSeriesData | null>(null)
  const stockTrendDaysText = computed(
    () => String(TREND_DAYS_BY_PERIOD[stockFlowPeriod.value] || 20)
  )
  const stockFlowTableRows = computed(() => sortStockByNetDesc(stockFlowRows.value))

  let stockReqSeq = 0

  async function loadStockTrend(): Promise<boolean> {
    const seq = ++stockReqSeq
    stockFlowLoading.value = true
    stockFlowError.value = ''
    stockFlowEmpty.value = false
    try {
      const resp = await stockFundFlowRankService.getTrendSeries({
        period: stockFlowPeriod.value,
        top_n: 5,
      })
      if (seq !== stockReqSeq) return false
      if (!resp.success) throw new Error(resp.message || '加载趋势失败')
      const data = resp.data
      if (!data?.dates?.length) {
        stockFlowEmpty.value = true
        stockTrendCache.value = null
        return false
      }
      stockTrendCache.value = data
      stockFlowPeriodLabel.value = data.period_label || '日'
      stockFlowRangeText.value = formatFlowRange(data.start_date, data.end_date)
      stockFlowCount.value = data.top_entities?.length || 0
      return true
    } catch (e: unknown) {
      if (seq !== stockReqSeq) return false
      stockFlowError.value = e instanceof Error ? e.message : '加载趋势失败'
      stockTrendCache.value = null
      return false
    } finally {
      if (seq === stockReqSeq) {
        stockFlowLoading.value = false
      }
    }
  }

  async function loadStockFlowRank(sides = 40): Promise<boolean> {
    const seq = ++stockReqSeq
    stockFlowLoading.value = true
    stockFlowError.value = ''
    stockFlowEmpty.value = false
    try {
      const resp = await stockFundFlowRankService.getRank({
        period: stockFlowPeriod.value,
        sides,
      })
      if (seq !== stockReqSeq) return false
      if (!resp.success) {
        throw new Error(resp.message || '加载失败')
      }
      const data = resp.data
      const items = data?.items || []
      stockFlowPeriodLabel.value = data?.period_label || '日'
      stockFlowRangeText.value = formatFlowRange(data?.start_date, data?.end_date)
      stockFlowCount.value = items.length

      if (!items.length) {
        stockFlowEmpty.value = true
        stockFlowRows.value = []
        return false
      }
      stockFlowRows.value = sortStockByNetAsc(items)
      return true
    } catch (e: unknown) {
      if (seq !== stockReqSeq) return false
      stockFlowError.value = e instanceof Error ? e.message : '加载失败'
      stockFlowRows.value = []
      return false
    } finally {
      if (seq === stockReqSeq) {
        stockFlowLoading.value = false
      }
    }
  }

  function clearStockTrendCache(): void {
    stockTrendCache.value = null
  }

  return {
    // Board fund flow
    boardFlowPeriods,
    boardFlowPeriod,
    boardFlowPeriodLabel,
    boardFlowRangeText,
    boardTrendDaysText,
    industryRows,
    conceptRows,
    industryTableRows,
    conceptTableRows,
    industryLoading,
    conceptLoading,
    industryEmpty,
    conceptEmpty,
    industryError,
    conceptError,
    industryCount,
    conceptCount,
    industryTrendCache,
    conceptTrendCache,
    loadBoardKind,
    loadBoardTrend,
    clearBoardTrendCache,

    // Board constituents
    constituentsVisible,
    constituentsLoading,
    constituentsEmpty,
    constituentsError,
    constituentsEmptyMsg,
    constituentsTitle,
    constituentsMetaText,
    constituentsRows,
    constituentsTableRows,
    constituentsPeriodLabel,
    constituentsBoardKind,
    constituentsBoardCode,
    constituentsBoardName,
    openBoardConstituents,
    resetConstituents,

    // Stock fund flow
    stockFlowPeriods,
    stockFlowPeriod,
    stockFlowLoading,
    stockFlowEmpty,
    stockFlowError,
    stockFlowCount,
    stockFlowPeriodLabel,
    stockFlowRangeText,
    stockFlowRows,
    stockFlowTableRows,
    stockTrendCache,
    stockTrendDaysText,
    loadStockFlowRank,
    loadStockTrend,
    clearStockTrendCache,
  }
}
