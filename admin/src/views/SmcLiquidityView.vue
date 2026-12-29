<template>
  <div class="liq-page">
    <header class="liq-head">
      <div class="liq-head-row">
        <div>
          <h2>扫荡池与扫单</h2>
          <p>
            扫荡池默认读日终落库快照（A股日线）；可切「现算」对照。
            代码留空时分页列出全部标的；填代码可看事件链四个回答。
            扫单事件与 SMC 结构事件同批入库；扫荡池快照由独立日终节点写入。
          </p>
        </div>
        <el-button v-if="tab === 'sweeps'" type="primary" @click="openRecomputeDialog">
          手动重算扫单
        </el-button>
        <el-button v-else type="primary" @click="openPoolRecomputeDialog">
          补算扫荡池快照
        </el-button>
      </div>
    </header>

    <el-tabs v-model="tab">
      <el-tab-pane label="扫单事件" name="sweeps">
        <el-form :inline="true" class="liq-form" @submit.prevent="searchSweeps">
          <el-form-item label="交易日">
            <el-date-picker v-model="sweepFilters.trade_date" type="date" value-format="YYYY-MM-DD" placeholder="不限" />
          </el-form-item>
          <el-form-item label="代码或名称">
            <el-input v-model="sweepFilters.code_or_name" clearable placeholder="如 600519" />
          </el-form-item>
          <el-form-item label="方向">
            <el-select v-model="sweepFilters.direction" clearable placeholder="全部" style="width: 120px">
              <el-option label="看涨扫单" value="bullish" />
              <el-option label="看跌扫单" value="bearish" />
            </el-select>
          </el-form-item>
          <el-form-item label="扫的一侧">
            <el-select v-model="sweepFilters.pool_side" clearable placeholder="全部" style="width: 120px">
              <el-option label="卖侧（低点）" value="sell_side" />
              <el-option label="买侧（高点）" value="buy_side" />
            </el-select>
          </el-form-item>
          <el-form-item label="市场">
            <el-select v-model="sweepFilters.market_type" style="width: 140px">
              <el-option label="A股" value="CN" />
              <el-option label="系统自选股" value="WATCHLIST" />
              <el-option label="港股" value="HK" />
              <el-option label="指数" value="CN_IDX" />
              <el-option label="行业" value="CN_IND" />
              <el-option label="概念" value="CN_CON" />
            </el-select>
          </el-form-item>
          <el-form-item label="周期">
            <el-select v-model="sweepFilters.period" style="width: 100px">
              <el-option label="日线" value="daily" />
              <el-option label="周线" value="weekly" />
              <el-option label="月线" value="monthly" />
            </el-select>
          </el-form-item>
          <el-form-item>
            <el-button type="primary" :loading="sweepLoading" @click="searchSweeps">查询</el-button>
            <el-button :loading="recomputing" @click="openRecomputeDialog">重算</el-button>
          </el-form-item>
        </el-form>
        <p class="liq-sum" v-if="sweepSummary">
          共 {{ sweepSummary.total }} 条，看涨 {{ sweepSummary.bullish }}，看跌 {{ sweepSummary.bearish }}
        </p>
        <el-table :data="sweeps" v-loading="sweepLoading" size="small" border>
          <el-table-column prop="trade_date" label="日期" width="110" />
          <el-table-column prop="code" label="代码" width="120" />
          <el-table-column prop="name" label="名称" width="100" show-overflow-tooltip />
          <el-table-column prop="direction_label" label="扫单" width="100" />
          <el-table-column label="被扫流动性" min-width="180">
            <template #default="{ row }">
              {{ sideZh(row.pool_side) }}{{ kindZh(row.pool_kind) }} {{ fmt(row.pool_price) }}
              <span class="muted">（{{ row.pool_date || '--' }}）</span>
            </template>
          </el-table-column>
          <el-table-column label="影线 / 收盘" width="140">
            <template #default="{ row }">{{ fmt(row.wick) }} / {{ fmt(row.close) }}</template>
          </el-table-column>
          <el-table-column label="刺破%" width="90">
            <template #default="{ row }">{{ row.penetration_pct != null ? Number(row.penetration_pct).toFixed(2) : '--' }}</template>
          </el-table-column>
        </el-table>
        <div class="liq-pager">
          <el-pagination
            background
            layout="total, prev, pager, next"
            :total="sweepTotal"
            :page-size="pageSize"
            :current-page="page"
            @current-change="onPage"
          />
        </div>
      </el-tab-pane>

      <el-tab-pane label="扫荡池" name="pools">
        <el-form :inline="true" class="liq-form" @submit.prevent="searchPools">
          <el-form-item label="数据源">
            <el-radio-group v-model="poolForm.source" @change="onPoolSourceChange">
              <el-radio-button value="snapshot">读库快照</el-radio-button>
              <el-radio-button value="live">现算对照</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item label="代码">
            <el-input v-model="poolForm.code" placeholder="留空查询全部" clearable />
          </el-form-item>
          <el-form-item label="截至日">
            <el-date-picker
              v-model="poolForm.asof"
              type="date"
              value-format="YYYY-MM-DD"
              :placeholder="poolForm.source === 'snapshot' ? '默认最新快照日' : '默认最新行情日'"
            />
          </el-form-item>
          <el-form-item label="市场">
            <el-select
              v-model="poolForm.market_type"
              style="width: 140px"
            >
              <el-option label="A股" value="CN" />
              <el-option label="系统自选股" value="WATCHLIST" />
              <el-option label="港股" value="HK" :disabled="poolForm.source === 'snapshot'" />
              <el-option label="指数" value="CN_IDX" :disabled="poolForm.source === 'snapshot'" />
              <el-option label="行业" value="CN_IND" :disabled="poolForm.source === 'snapshot'" />
              <el-option label="概念" value="CN_CON" :disabled="poolForm.source === 'snapshot'" />
            </el-select>
          </el-form-item>
          <el-form-item label="周期">
            <el-select
              v-model="poolForm.period"
              style="width: 100px"
              :disabled="poolForm.source === 'snapshot'"
            >
              <el-option label="日线" value="daily" />
              <el-option label="周线" value="weekly" />
              <el-option label="月线" value="monthly" />
            </el-select>
          </el-form-item>
          <el-form-item>
            <el-button type="primary" :loading="poolLoading" @click="searchPools">查询</el-button>
            <el-button
              v-if="poolForm.source === 'snapshot'"
              :loading="poolRecomputing"
              @click="openPoolRecomputeDialog"
            >
              补算快照
            </el-button>
          </el-form-item>
        </el-form>

        <el-alert v-if="poolError" type="warning" :closable="false" :title="poolError" class="mb" />

        <template v-if="poolMode === 'list'">
          <p class="liq-sum" v-if="poolSummary">
            {{ poolForm.source === 'snapshot' ? '快照' : '现算' }} · 截至 {{ poolAsof || '--' }} · 共 {{ poolTotal }} 只
            · 未扫合计 {{ poolSummary.open }} · 已扫 {{ poolSummary.swept }} · 已穿越 {{ poolSummary.broken }}
          </p>
          <el-table :data="poolRows" v-loading="poolLoading" size="small" border>
            <el-table-column prop="code" label="代码" width="120" />
            <el-table-column prop="name" label="名称" width="100" show-overflow-tooltip />
            <el-table-column prop="side_label" label="一侧" width="80" />
            <el-table-column prop="kind_label" label="类型" width="110" />
            <el-table-column label="价位" width="100">
              <template #default="{ row }">{{ fmt(row.price) }}</template>
            </el-table-column>
            <el-table-column prop="date" label="形成日" width="110" />
            <el-table-column prop="status_label" label="状态" width="90" />
            <el-table-column prop="swept_date" label="扫单日" width="110" />
            <el-table-column prop="broken_date" label="穿越日" width="110" />
            <el-table-column label="距现价%" width="100">
              <template #default="{ row }">
                {{ row.distance_pct != null ? Number(row.distance_pct).toFixed(2) : '--' }}
              </template>
            </el-table-column>
            <el-table-column prop="member_count" label="点数" width="70" />
          </el-table>
          <div class="liq-pager">
            <el-pagination
              background
              layout="total, prev, pager, next"
              :total="poolTotal"
              :page-size="poolPageSize"
              :current-page="poolPage"
              @current-change="onPoolPage"
            />
          </div>
        </template>

        <template v-else-if="board">
          <p class="liq-sum">
            {{ board.name }} {{ board.code }} · 截至 {{ board.asof }} · 收盘 {{ fmt(board.last_close) }}
            · 未扫 {{ board.open_count }} · 已扫 {{ board.swept_count }} · 已穿越 {{ board.broken_count }}
            · {{ board.price_adjust === 'qfq' ? '前复权' : '不复权' }}
          </p>
          <ol v-if="answerList.length" class="answers">
            <li v-for="row in answerList" :key="row.asked">
              <strong>{{ row.asked }}</strong>
              <span>{{ row.text }}</span>
            </li>
          </ol>
          <p v-if="board.trade_plan?.valid" class="liq-sum">
            交易计划参考：入场 {{ fmt(board.trade_plan.entry_ref) }}
            · 止损 SL {{ fmt(board.trade_plan.stop_loss) }}（风险 {{ board.trade_plan.risk_pct }}%）
            · TP1 {{ fmt(board.trade_plan.tp1) }}（{{ board.trade_plan.rr_tp1 }}R）
            · TP2 {{ fmt(board.trade_plan.tp2) }}（{{ board.trade_plan.rr_tp2 }}R · {{ board.trade_plan.rr_grade_label || '' }}）
          </p>
          <p v-else-if="board.trade_plan?.note" class="liq-sum">
            交易计划参考：{{ board.trade_plan.note }}
          </p>
          <el-table :data="board.pools" size="small" border>
            <el-table-column prop="side_label" label="一侧" width="80" />
            <el-table-column prop="kind_label" label="类型" width="110" />
            <el-table-column label="价位" width="100">
              <template #default="{ row }">{{ fmt(row.price) }}</template>
            </el-table-column>
            <el-table-column prop="date" label="形成日" width="110" />
            <el-table-column prop="status_label" label="状态" width="90" />
            <el-table-column prop="swept_date" label="扫单日" width="110" />
            <el-table-column prop="broken_date" label="穿越日" width="110" />
            <el-table-column label="距现价%" width="100">
              <template #default="{ row }">
                {{ row.distance_pct != null ? Number(row.distance_pct).toFixed(2) : '--' }}
              </template>
            </el-table-column>
            <el-table-column prop="member_count" label="点数" width="70" />
          </el-table>
        </template>
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="poolRecomputeVisible" title="补算扫荡池日快照" width="480px">
      <el-form label-width="88px" size="small">
        <el-form-item label="模式">
          <el-radio-group v-model="poolRecomputeForm.mode">
            <el-radio value="single">单日</el-radio>
            <el-radio value="range">区间</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="poolRecomputeForm.mode === 'single'" label="交易日">
          <el-date-picker
            v-model="poolRecomputeForm.trade_date"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="留空=最新行情交易日"
            clearable
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item v-else label="日期区间">
          <el-date-picker
            v-model="poolRecomputeForm.range"
            type="daterange"
            value-format="YYYY-MM-DD"
            range-separator="至"
            start-placeholder="开始日"
            end-placeholder="结束日"
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="限定代码">
          <el-input
            v-model="poolRecomputeForm.stock_codes_text"
            type="textarea"
            :rows="2"
            placeholder="可选；逗号/空格分隔。留空=全市场（较慢）"
          />
        </el-form-item>
      </el-form>
      <p class="liq-hint">一期仅 A 股日线快照；写入 smc_liquidity_pool_snapshots（含 pools + answers），不改扫单/结构事件表。</p>
      <template #footer>
        <el-button @click="poolRecomputeVisible = false">取消</el-button>
        <el-button type="primary" :loading="poolRecomputing" @click="submitPoolRecompute">开始补算</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="recomputeVisible" title="重算扫单事件" width="480px">
      <el-form label-width="88px" size="small">
        <el-form-item label="重算模式">
          <el-radio-group v-model="recomputeForm.mode">
            <el-radio value="single">当日 / 单日</el-radio>
            <el-radio value="range">交易日区间</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="recomputeForm.mode === 'single'" label="交易日">
          <el-date-picker
            v-model="recomputeForm.trade_date"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="留空=最新行情交易日"
            clearable
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item v-else label="日期区间">
          <el-date-picker
            v-model="recomputeForm.range"
            type="daterange"
            value-format="YYYY-MM-DD"
            range-separator="至"
            start-placeholder="开始日"
            end-placeholder="结束日"
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="市场">
          <el-select v-model="recomputeForm.market_type" style="width: 100%">
            <el-option label="A股" value="CN" />
            <el-option label="港股" value="HK" />
            <el-option label="指数" value="CN_IDX" />
            <el-option label="行业" value="CN_IND" />
            <el-option label="概念" value="CN_CON" />
          </el-select>
        </el-form-item>
        <el-form-item label="周期">
          <el-select v-model="recomputeForm.period" style="width: 100%">
            <el-option label="日线" value="daily" />
            <el-option label="周线" value="weekly" />
            <el-option label="月线" value="monthly" />
          </el-select>
        </el-form-item>
        <el-form-item label="限定代码">
          <el-input
            v-model="recomputeForm.stock_codes_text"
            type="textarea"
            :rows="2"
            placeholder="可选；逗号/空格分隔。留空=全市场（较慢）"
          />
        </el-form-item>
      </el-form>
      <p class="liq-hint">
        扫单与结构事件同一次扫描写入；本操作会幂等覆盖命中记录并清理未再命中的旧扫单/结构事件。全市场单日约 30～90 秒。
      </p>
      <template #footer>
        <el-button @click="recomputeVisible = false">取消</el-button>
        <el-button type="primary" :loading="recomputing" @click="submitRecompute">开始重算</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ElLoading, ElMessage } from 'element-plus'
import {
  smcLiquidityService,
  type LiquidityAnswer,
  type LiquidityPoolItem,
  type LiquiditySweepItem,
} from '@/services/smcLiquidity.service'

const tab = ref('sweeps')
const sweepLoading = ref(false)
const poolLoading = ref(false)
const recomputing = ref(false)
const recomputeVisible = ref(false)
const poolRecomputing = ref(false)
const poolRecomputeVisible = ref(false)
const sweeps = ref<LiquiditySweepItem[]>([])
const sweepTotal = ref(0)
const page = ref(1)
const pageSize = 50
const sweepSummary = ref<{ total: number; bullish: number; bearish: number } | null>(null)
const board = ref<any>(null)
const poolError = ref('')
const poolMode = ref<'one' | 'list' | ''>('')
const poolPage = ref(1)
const poolPageSize = 20
const poolTotal = ref(0)
const poolAsof = ref('')
const poolSummary = ref<{ symbols: number; open: number; swept: number; broken: number } | null>(null)
const poolItems = ref<Array<{
  code: string
  name: string
  pools?: LiquidityPoolItem[]
}>>([])

const sweepFilters = reactive({
  trade_date: '',
  code_or_name: '',
  direction: '',
  pool_side: '',
  market_type: 'CN',
  period: 'daily',
})
const poolForm = reactive({
  code: '',
  asof: '',
  market_type: 'CN',
  period: 'daily',
  source: 'snapshot' as 'snapshot' | 'live',
})
const recomputeForm = reactive({
  mode: 'single' as 'single' | 'range',
  trade_date: '',
  range: null as [string, string] | null,
  market_type: 'CN',
  period: 'daily',
  stock_codes_text: '',
})
const poolRecomputeForm = reactive({
  mode: 'single' as 'single' | 'range',
  trade_date: '',
  range: null as [string, string] | null,
  stock_codes_text: '',
})

const poolRows = computed(() => {
  const rows: Array<LiquidityPoolItem & { code: string; name: string }> = []
  for (const item of poolItems.value) {
    for (const pool of item.pools || []) {
      rows.push({ ...pool, code: item.code, name: item.name })
    }
  }
  return rows
})

const answerList = computed(() => {
  const answers = board.value?.answers || {}
  return ['imbalance_after_sweep', 'structure_shift', 'retest', 'next_liquidity']
    .map((key) => answers[key] as LiquidityAnswer | undefined)
    .filter((row): row is LiquidityAnswer => !!row?.asked && !!row?.text)
})

function fmt(v: number | null | undefined) {
  if (v == null || Number.isNaN(Number(v))) return '--'
  return Number(v).toFixed(2)
}
function sideZh(side: string) {
  return side === 'buy_side' ? '买侧' : side === 'sell_side' ? '卖侧' : side || ''
}
function kindZh(kind: string) {
  const map: Record<string, string> = {
    swing_high: '摆动高点',
    swing_low: '摆动低点',
    equal_highs: '等高点',
    equal_lows: '等低点',
  }
  return map[kind] || kind || ''
}

async function searchSweeps() {
  sweepLoading.value = true
  try {
    const res = await smcLiquidityService.listSweeps({
      ...sweepFilters,
      page: page.value,
      page_size: pageSize,
    })
    sweeps.value = res.data.items || []
    sweepTotal.value = res.data.total || 0
    sweepSummary.value = res.data.summary
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '查询扫单失败')
  } finally {
    sweepLoading.value = false
  }
}

function onPage(next: number) {
  page.value = next
  searchSweeps()
}

function parseCodeText(raw: string): string[] {
  return raw
    .replace(/，/g, ',')
    .split(/[\s,]+/)
    .map((s) => s.trim())
    .filter(Boolean)
}

function openRecomputeDialog() {
  recomputeForm.mode = 'single'
  recomputeForm.trade_date = sweepFilters.trade_date || ''
  recomputeForm.range = null
  recomputeForm.market_type =
    sweepFilters.market_type && sweepFilters.market_type !== 'WATCHLIST'
      ? sweepFilters.market_type
      : 'CN'
  recomputeForm.period = sweepFilters.period || 'daily'
  recomputeForm.stock_codes_text = sweepFilters.code_or_name.trim()
  recomputeVisible.value = true
}

function formatRecomputeSuccess(d: Record<string, any>): string {
  const span =
    d.start_date && d.end_date && d.start_date !== d.end_date
      ? `${d.start_date} ~ ${d.end_date}，`
      : d.trade_date
        ? `${d.trade_date}，`
        : ''
  const days = Array.isArray(d.dates) && d.dates.length > 1 ? `共 ${d.dates.length} 个交易日，` : ''
  return (
    `重算完成：${span}${days}` +
    `扫描 ${d.screened ?? 0}，结构命中 ${d.hit_count ?? 0}，` +
    `扫单命中 ${d.sweep_hit_count ?? 0}（写入 ${d.sweep_saved ?? 0}）`
  )
}

async function submitRecompute() {
  const codes = parseCodeText(recomputeForm.stock_codes_text)
  const payload: Record<string, any> = {
    market_type: recomputeForm.market_type || 'CN',
    period: recomputeForm.period || 'daily',
  }
  if (codes.length) payload.stock_codes = codes

  if (recomputeForm.mode === 'single') {
    if (recomputeForm.trade_date) payload.trade_date = recomputeForm.trade_date
  } else {
    if (!recomputeForm.range || recomputeForm.range.length !== 2) {
      ElMessage.warning('请选择重算日期区间')
      return
    }
    payload.start_date = recomputeForm.range[0]
    payload.end_date = recomputeForm.range[1]
  }

  recomputing.value = true
  const loadingIns = ElLoading.service({
    lock: true,
    text:
      recomputeForm.mode === 'range'
        ? '扫单区间重算执行中，请稍候…'
        : '扫单单日重算执行中（全市场可能需要 30~90 秒）…',
    background: 'rgba(0, 0, 0, 0.2)',
  })
  ElMessage.info('已提交重算请求，正在执行…')
  try {
    const res = await smcLiquidityService.recompute(payload)
    const d = res?.data || {}
    ElMessage.success(formatRecomputeSuccess(d))
    recomputeVisible.value = false
    if (payload.start_date && payload.end_date) {
      sweepFilters.trade_date = ''
    } else if (d.trade_date) {
      sweepFilters.trade_date = d.trade_date
    }
    sweepFilters.market_type = payload.market_type
    sweepFilters.period = payload.period
    if (codes.length === 1) {
      sweepFilters.code_or_name = codes[0]
    }
    page.value = 1
    await searchSweeps()
  } catch (e: any) {
    const detail = e?.response?.data?.detail
    const msg = typeof detail === 'string' ? detail : e?.message || '重算失败'
    if (String(msg).toLowerCase().includes('timeout') || e?.response?.status === 504) {
      ElMessage.error('重算超时。请缩小区间或限定代码后分批重算。')
    } else {
      ElMessage.error(msg)
    }
  } finally {
    loadingIns.close()
    recomputing.value = false
  }
}

function searchPools() {
  poolPage.value = 1
  loadPools()
}

function onPoolSourceChange() {
  if (poolForm.source === 'snapshot') {
    if (poolForm.market_type !== 'CN' && poolForm.market_type !== 'WATCHLIST') {
      poolForm.market_type = 'CN'
    }
    poolForm.period = 'daily'
  }
  searchPools()
}

function onPoolPage(next: number) {
  if (next === poolPage.value) return
  poolPage.value = next
  loadPools()
}

function openPoolRecomputeDialog() {
  poolRecomputeForm.mode = 'single'
  poolRecomputeForm.trade_date = poolForm.asof || ''
  poolRecomputeForm.range = null
  poolRecomputeForm.stock_codes_text = poolForm.code.trim()
  poolRecomputeVisible.value = true
}

async function submitPoolRecompute() {
  const codes = parseCodeText(poolRecomputeForm.stock_codes_text)
  const payload: Record<string, any> = {}
  if (codes.length) payload.stock_codes = codes
  if (poolRecomputeForm.mode === 'single') {
    if (poolRecomputeForm.trade_date) payload.trade_date = poolRecomputeForm.trade_date
  } else {
    if (!poolRecomputeForm.range || poolRecomputeForm.range.length !== 2) {
      ElMessage.warning('请选择补算日期区间')
      return
    }
    payload.start_date = poolRecomputeForm.range[0]
    payload.end_date = poolRecomputeForm.range[1]
  }

  poolRecomputing.value = true
  const loadingIns = ElLoading.service({
    lock: true,
    text: '扫荡池快照补算执行中…',
    background: 'rgba(0, 0, 0, 0.2)',
  })
  try {
    const res = await smcLiquidityService.recomputePoolSnapshots(payload)
    const d = res?.data || {}
    ElMessage.success(
      `快照补算完成：${d.trade_date || (d.start_date && d.end_date ? `${d.start_date}~${d.end_date}` : '')}` +
        ` 扫描 ${d.screened ?? 0}，写入 ${d.saved ?? 0}`
    )
    poolRecomputeVisible.value = false
    poolForm.source = 'snapshot'
    poolForm.market_type = 'CN'
    poolForm.period = 'daily'
    if (d.trade_date) poolForm.asof = d.trade_date
    if (codes.length === 1) poolForm.code = codes[0]
    await searchPools()
  } catch (e: any) {
    const detail = e?.response?.data?.detail
    ElMessage.error(typeof detail === 'string' ? detail : e?.message || '快照补算失败')
  } finally {
    loadingIns.close()
    poolRecomputing.value = false
  }
}

async function loadPools() {
  const code = poolForm.code.trim()
  poolLoading.value = true
  poolError.value = ''
  board.value = null
  poolItems.value = []
  poolSummary.value = null
  try {
    const res = await smcLiquidityService.pools({
      code: code || undefined,
      asof: poolForm.asof || undefined,
      market_type: poolForm.market_type,
      period: poolForm.period,
      page: code ? undefined : poolPage.value,
      page_size: code ? undefined : poolPageSize,
      source: poolForm.source,
    })
    const data = res.data
    if (data.mode === 'list') {
      poolMode.value = 'list'
      poolAsof.value = data.asof || ''
      poolTotal.value = data.total || 0
      poolItems.value = data.items || []
      poolSummary.value = data.summary || null
      if (!data.ok) {
        poolError.value = data.error || '没有可用行情'
      }
      return
    }
    poolMode.value = 'one'
    if (!data.ok) {
      poolError.value = data.error || '样本不足'
    }
    board.value = data
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '扫荡池计算失败')
  } finally {
    poolLoading.value = false
  }
}
</script>

<style scoped>
.liq-page { padding: 8px 4px 24px; }
.liq-head-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}
.liq-head h2 { margin: 0 0 6px; font-size: 20px; }
.liq-head p { margin: 0; color: #64748b; font-size: 13px; line-height: 1.5; max-width: 52em; }
.liq-form { margin-bottom: 8px; }
.liq-sum { margin: 0 0 8px; font-size: 13px; color: #334155; }
.liq-hint { margin: 0; color: #64748b; font-size: 12px; line-height: 1.5; }
.liq-pager { margin-top: 12px; display: flex; justify-content: flex-end; }
.muted { color: #94a3b8; }
.mb { margin-bottom: 10px; }
.answers { margin: 0 0 12px; padding-left: 1.2em; max-width: 52em; }
.answers li { margin: 0 0 8px; }
.answers strong { display: block; font-size: 12px; }
.answers span { display: block; font-size: 13px; line-height: 1.5; }
</style>
