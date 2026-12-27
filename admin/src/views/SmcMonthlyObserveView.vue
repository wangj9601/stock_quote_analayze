<template>
  <div class="smc-monthly-observe-page">
    <div class="page-head">
      <div>
        <h2 class="page-title">SMC 月线看涨 OB / FVG 观察</h2>
        <p class="page-sub">
          {{ filters.scope === 'watchlist' ? '系统自选股' : '全 A 股' }}筛选股价接近或进入已收盘月线看涨 OB / FVG 价区的股票
          <template v-if="meta.trade_date">
            · 扫描日 <b>{{ meta.trade_date }}</b>
          </template>
          <template v-if="meta.closed_month_end">
            · 已收盘月末 <b>{{ meta.closed_month_end }}</b>
          </template>
          · 当前阈值 ≤ <b>{{ filters.near_threshold_pct }}%</b>
          <template v-if="filters.exclude_trash && (summary.trash_blocked_count || 0) > 0">
            · 已筛除 <b>{{ summary.trash_blocked_count }}</b> 只垃圾股
          </template>
        </p>
      </div>
      <div class="head-actions">
        <el-button
          type="primary"
          :loading="scanStatus.running"
          @click="openScanDialog"
        >
          {{ scanStatus.running ? '全A股扫描中...' : '全A股扫描 / 更新' }}
        </el-button>
        <el-button :loading="exporting" @click="handleExportCsv">导出 CSV</el-button>
        <el-button @click="refreshAll">刷新</el-button>
      </div>
    </div>

    <!-- 扫描进度条 -->
    <el-alert
      v-if="scanStatus.running || (scanBannerVisible && (scanStatus.error || scanStatus.message))"
      :type="scanStatus.error ? 'error' : scanStatus.running ? 'info' : 'success'"
      :closable="!scanStatus.running"
      class="scan-alert"
      @close="scanBannerVisible = false"
    >
      <template #title>
        <div class="scan-alert-content">
          <span>{{ scanStatus.message }}</span>
          <el-progress
            v-if="scanStatus.running && scanStatus.total > 0"
            :percentage="scanProgressPct"
            :stroke-width="10"
            style="width: 240px"
          />
        </div>
      </template>
    </el-alert>

    <!-- 统计摘要卡片 -->
    <div class="summary-grid">
      <div
        class="stat-card"
        :class="{ active: !filters.relation && !filters.match_type && !filters.only_overlap }"
        @click="quickFilter({})"
      >
        <div class="stat-label">观察池总数</div>
        <div class="stat-val">{{ summary.total }}</div>
      </div>
      <div
        class="stat-card stat-inside"
        :class="{ active: filters.relation === 'inside' }"
        @click="quickFilter({ relation: 'inside' })"
      >
        <div class="stat-label">已进入区间</div>
        <div class="stat-val">{{ summary.inside }}</div>
      </div>
      <div
        class="stat-card"
        :class="{ active: filters.relation === 'near' }"
        @click="quickFilter({ relation: 'near' })"
      >
        <div class="stat-label">接近区间</div>
        <div class="stat-val">{{ summary.near }}</div>
      </div>
      <div
        class="stat-card stat-resonance"
        :class="{ active: filters.match_type === 'resonance' }"
        @click="quickFilter({ match_type: 'resonance' })"
      >
        <div class="stat-label">OB + FVG 共振</div>
        <div class="stat-val">{{ summary.resonance }}</div>
      </div>
      <div
        class="stat-card"
        :class="{ active: filters.match_type === 'ob' }"
        @click="quickFilter({ match_type: 'ob' })"
      >
        <div class="stat-label">命中看涨 OB</div>
        <div class="stat-val">{{ summary.ob_hit }}</div>
      </div>
      <div
        class="stat-card"
        :class="{ active: filters.match_type === 'fvg' }"
        @click="quickFilter({ match_type: 'fvg' })"
      >
        <div class="stat-label">命中看涨 FVG</div>
        <div class="stat-val">{{ summary.fvg_hit }}</div>
      </div>
    </div>

    <!-- 筛选栏 -->
    <el-card shadow="never" class="filter-card">
      <el-form :inline="true" :model="filters" size="small" class="filter-form">
        <el-form-item label="扫描日">
          <el-select
            v-model="filters.trade_date"
            placeholder="最新已扫描日"
            clearable
            style="width: 210px"
            @change="handleSearch"
          >
            <el-option
              v-for="d in availableDates"
              :key="d.trade_date"
              :label="`${d.trade_date}（${d.total}只 / 进${d.inside_count} 共${d.resonance}）`"
              :value="d.trade_date"
            />
          </el-select>
        </el-form-item>

        <el-form-item label="数据范围">
          <el-select
            v-model="filters.scope"
            style="width: 120px"
            @change="handleSearch"
          >
            <el-option label="全 A 股" value="all" />
            <el-option label="系统自选股" value="watchlist" />
          </el-select>
        </el-form-item>

        <el-form-item label="接近阈值">
          <el-select
            v-model="filters.near_threshold_pct"
            style="width: 96px"
            @change="handleSearch"
          >
            <el-option label="1%" :value="1" />
            <el-option label="3%" :value="3" />
            <el-option label="5%" :value="5" />
            <el-option label="8%" :value="8" />
            <el-option label="10%" :value="10" />
            <el-option label="15%" :value="15" />
          </el-select>
        </el-form-item>

        <el-form-item label="位置状态">
          <el-select
            v-model="filters.relation"
            clearable
            placeholder="全部"
            style="width: 105px"
            @change="handleSearch"
          >
            <el-option label="已进入" value="inside" />
            <el-option label="接近" value="near" />
          </el-select>
        </el-form-item>

        <el-form-item label="命中类型">
          <el-select
            v-model="filters.match_type"
            clearable
            placeholder="全部"
            style="width: 130px"
            @change="handleSearch"
          >
            <el-option label="OB+FVG 共振" value="resonance" />
            <el-option label="含看涨 OB" value="ob" />
            <el-option label="含看涨 FVG" value="fvg" />
            <el-option label="仅看涨 OB" value="ob_only" />
            <el-option label="仅看涨 FVG" value="fvg_only" />
          </el-select>
        </el-form-item>

        <el-form-item label="月线趋势">
          <el-select
            v-model="filters.monthly_trend"
            clearable
            placeholder="全部"
            style="width: 115px"
            @change="handleSearch"
          >
            <el-option label="上升趋势" value="uptrend" />
            <el-option label="下降趋势" value="downtrend" />
            <el-option label="趋势转换" value="transition" />
            <el-option label="震荡整理" value="range" />
          </el-select>
        </el-form-item>

        <el-form-item label="代码/名称">
          <el-input
            v-model="filters.code_or_name"
            placeholder="如 600519 / 茅台"
            clearable
            style="width: 145px"
            @keyup.enter="handleSearch"
            @clear="handleSearch"
          />
        </el-form-item>

        <el-form-item>
          <el-checkbox v-model="filters.only_overlap" @change="handleSearch">
            仅区间重叠
          </el-checkbox>
        </el-form-item>

        <el-form-item>
          <el-switch
            v-model="filters.exclude_st"
            active-text="排除ST/退"
            @change="handleSearch"
          />
        </el-form-item>

        <el-form-item>
          <el-switch
            v-model="filters.exclude_trash"
            active-text="筛除垃圾股"
            @change="handleSearch"
          />
        </el-form-item>

        <el-form-item>
          <el-button type="primary" @click="handleSearch">查询</el-button>
          <el-button @click="resetFilters">重置</el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <!-- 结果表格 -->
    <el-card shadow="never">
      <el-table
        v-loading="loading"
        :data="items"
        stripe
        border
        size="small"
        style="width: 100%"
        @sort-change="onSortChange"
      >
        <el-table-column label="代码 / 名称" min-width="140" fixed="left" prop="code" sortable="custom">
          <template #default="{ row }">
            <div class="stock-cell">
              <span class="stock-code">{{ row.code }}</span>
              <span class="stock-name">{{ row.name || '-' }}</span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="收盘价" width="95" align="right" prop="close" sortable="custom">
          <template #default="{ row }">
            <div>{{ fmtPx(row.close) }}</div>
            <div class="sub-muted">{{ row.price_adjust === 'qfq' ? '前复权' : '不复权' }}</div>
          </template>
        </el-table-column>

        <el-table-column label="命中类型" width="130" align="center" prop="match_type" sortable="custom">
          <template #default="{ row }">
            <el-tag
              v-if="row.match_type === 'resonance'"
              type="warning"
              effect="dark"
              size="small"
            >
              OB+FVG共振
            </el-tag>
            <el-tag v-else-if="row.match_type === 'ob'" type="danger" size="small">
              看涨 OB
            </el-tag>
            <el-tag v-else type="success" size="small">
              看涨 FVG
            </el-tag>
            <div v-if="row.zones_overlap" class="overlap-badge">区间重叠</div>
          </template>
        </el-table-column>

        <el-table-column label="最佳位置 / 距上沿" width="135" align="center" prop="best_dist_pct" sortable="custom">
          <template #default="{ row }">
            <el-tag
              :type="row.best_relation === 'inside' ? 'danger' : 'primary'"
              effect="plain"
              size="small"
            >
              {{ row.best_relation === 'inside' ? '已进入' : `接近 +${fmtPct(row.best_dist_pct)}` }}
            </el-tag>
          </template>
        </el-table-column>

        <el-table-column label="月线看涨 OB（最近命中）" min-width="200">
          <template #default="{ row }">
            <template v-if="row.has_ob">
              <div class="zone-line">
                <span class="zone-range">{{ fmtPx(row.ob_low) }} ~ {{ fmtPx(row.ob_high) }}</span>
                <el-tag
                  size="small"
                  :type="row.ob_relation === 'inside' ? 'danger' : 'info'"
                  effect="plain"
                >
                  {{ row.ob_relation === 'inside' ? `深度 ${fmtPct(row.ob_depth_pct)}` : `+${fmtPct(row.ob_dist_pct)}` }}
                </el-tag>
              </div>
              <div class="sub-muted">
                形成 {{ row.ob_bar_date || '-' }}
                <template v-if="row.ob_volume_confirmed"> · 放量</template>
                <template v-if="row.ob_count > 1"> · 共{{ row.ob_count }}个</template>
              </div>
            </template>
            <span v-else class="sub-muted">-</span>
          </template>
        </el-table-column>

        <el-table-column label="月线看涨 FVG（最近命中）" min-width="200">
          <template #default="{ row }">
            <template v-if="row.has_fvg">
              <div class="zone-line">
                <span class="zone-range">{{ fmtPx(row.fvg_low) }} ~ {{ fmtPx(row.fvg_high) }}</span>
                <el-tag
                  size="small"
                  :type="row.fvg_relation === 'inside' ? 'danger' : 'info'"
                  effect="plain"
                >
                  {{ row.fvg_relation === 'inside' ? `深度 ${fmtPct(row.fvg_depth_pct)}` : `+${fmtPct(row.fvg_dist_pct)}` }}
                </el-tag>
              </div>
              <div class="sub-muted">
                形成 {{ row.fvg_end_date || '-' }} · {{ row.fvg_status === 'partial' ? '部分回补' : '未回补' }}
                <template v-if="row.fvg_count > 1"> · 共{{ row.fvg_count }}个</template>
              </div>
            </template>
            <span v-else class="sub-muted">-</span>
          </template>
        </el-table-column>

        <el-table-column label="月线趋势 / 最近事件" min-width="150">
          <template #default="{ row }">
            <div>{{ row.monthly_trend_label || row.monthly_trend || '-' }}</div>
            <div class="sub-muted">
              {{ row.last_event_key || '-' }}
              <template v-if="row.last_event_date"> ({{ row.last_event_date }})</template>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="操作" width="80" fixed="right" align="center">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openDetail(row)">详情</el-button>
          </template>
        </el-table-column>
      </el-table>

      <el-empty
        v-if="!loading && !items.length"
        description="当前条件下暂无记录；如首次使用请点击右上角「全A股扫描 / 更新」"
      />

      <div class="pager-row">
        <el-pagination
          v-model:current-page="filters.page"
          v-model:page-size="filters.page_size"
          :total="total"
          :page-sizes="[20, 50, 100, 200]"
          layout="total, sizes, prev, pager, next"
          @current-change="fetchList"
          @size-change="handleSearch"
        />
      </div>
    </el-card>

    <!-- 扫描弹窗 -->
    <el-dialog v-model="scanDialogVisible" title="触发月线看涨 OB/FVG 扫描" width="480px">
      <el-form :model="scanForm" label-width="110px" size="small">
        <el-form-item label="扫描范围">
          <el-radio-group v-model="scanForm.scope">
            <el-radio label="all">全 A 股</el-radio>
            <el-radio label="watchlist">仅系统自选股</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="扫描基准日">
          <el-date-picker
            v-model="scanForm.trade_date"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="留空默认最新 A 股行情日"
            clearable
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="入库距离上限">
          <el-input-number v-model="scanForm.max_near_pct" :min="5" :max="30" :step="1" />
          <span class="sub-muted" style="margin-left: 8px">%（默认 15%，查询时可再按 1%~15% 过滤）</span>
        </el-form-item>
        <el-form-item label="指定代码">
          <el-input
            v-model="scanForm.codes_text"
            placeholder="留空按上方范围扫描；可选逗号分隔代码局部重算"
            clearable
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="scanDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="startingScan" @click="submitScan">开始扫描</el-button>
      </template>
    </el-dialog>

    <!-- 详情抽屉 -->
    <el-drawer
      v-model="detailVisible"
      :title="detailRow ? `${detailRow.code} ${detailRow.name} - 月线看涨价区详情` : '详情'"
      size="620px"
    >
      <div v-loading="detailLoading" class="detail-body">
        <template v-if="detailRow">
          <el-descriptions :column="2" border size="small" style="margin-bottom: 16px">
            <el-descriptions-item label="扫描日">{{ detailRow.trade_date }}</el-descriptions-item>
            <el-descriptions-item label="已收盘月末">{{ detailRow.closed_month_end }}</el-descriptions-item>
            <el-descriptions-item label="最新收盘价">{{ fmtPx(detailRow.close) }}</el-descriptions-item>
            <el-descriptions-item label="月线趋势">{{ detailRow.monthly_trend_label || detailRow.monthly_trend || '-' }}</el-descriptions-item>
            <el-descriptions-item label="最近事件">{{ detailRow.last_event_key || '-' }} ({{ detailRow.last_event_date || '-' }})</el-descriptions-item>
            <el-descriptions-item label="复权方式">{{ detailRow.price_adjust === 'qfq' ? '前复权' : '不复权' }}</el-descriptions-item>
          </el-descriptions>

          <h4>命中的月线看涨 OB（{{ detailObs.length }}）</h4>
          <el-table :data="detailObs" border size="small" style="margin-bottom: 16px">
            <el-table-column label="区间" min-width="130">
              <template #default="{ row }">{{ fmtPx(row.low) }} ~ {{ fmtPx(row.high) }}</template>
            </el-table-column>
            <el-table-column label="关系" width="90" align="center">
              <template #default="{ row }">
                {{ row.relation === 'inside' ? `进入 ${fmtPct(row.depth_pct)}` : `+${fmtPct(row.dist_pct)}` }}
              </template>
            </el-table-column>
            <el-table-column prop="bar_date" label="形成月" width="105" />
            <el-table-column prop="source_event" label="来源事件" min-width="120" />
            <el-table-column label="放量" width="60" align="center">
              <template #default="{ row }">{{ row.volume_confirmed ? '是' : '否' }}</template>
            </el-table-column>
          </el-table>

          <h4>命中的月线看涨 FVG（{{ detailFvgs.length }}）</h4>
          <el-table :data="detailFvgs" border size="small">
            <el-table-column label="区间" min-width="130">
              <template #default="{ row }">{{ fmtPx(row.low) }} ~ {{ fmtPx(row.high) }}</template>
            </el-table-column>
            <el-table-column label="关系" width="90" align="center">
              <template #default="{ row }">
                {{ row.relation === 'inside' ? `进入 ${fmtPct(row.depth_pct)}` : `+${fmtPct(row.dist_pct)}` }}
              </template>
            </el-table-column>
            <el-table-column prop="end_date" label="形成月" width="105" />
            <el-table-column label="状态" width="90" align="center">
              <template #default="{ row }">{{ row.status === 'partial' ? '部分回补' : '未回补' }}</template>
            </el-table-column>
          </el-table>
        </template>
      </div>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import {
  smcMonthlyObserveService,
  type MonthlyZoneDateStat,
  type MonthlyZoneItem,
  type MonthlyZoneQueryParams,
  type MonthlyZoneScanStatus,
  type MonthlyZoneSummary,
} from '@/services/smcMonthlyObserve.service'

const loading = ref(false)
const exporting = ref(false)
const items = ref<MonthlyZoneItem[]>([])
const total = ref(0)
const availableDates = ref<MonthlyZoneDateStat[]>([])

const meta = reactive<{ trade_date: string | null; closed_month_end: string | null }>({
  trade_date: null,
  closed_month_end: null,
})

const summary = reactive<MonthlyZoneSummary>({
  total: 0,
  resonance: 0,
  ob_only: 0,
  fvg_only: 0,
  ob_hit: 0,
  fvg_hit: 0,
  inside: 0,
  near: 0,
  overlap: 0,
  trash_blocked_count: 0,
})

const filters = reactive<MonthlyZoneQueryParams>({
  trade_date: undefined,
  scope: 'all',
  near_threshold_pct: 5,
  relation: undefined,
  match_type: undefined,
  only_overlap: false,
  exclude_st: true,
  exclude_trash: true,
  code_or_name: '',
  monthly_trend: undefined,
  sort_by: 'best_dist_pct',
  sort_order: 'asc',
  page: 1,
  page_size: 50,
})

const scanDialogVisible = ref(false)
const startingScan = ref(false)
const scanBannerVisible = ref(false)
const scanForm = reactive({
  scope: 'all' as 'all' | 'watchlist',
  trade_date: '',
  max_near_pct: 15,
  codes_text: '',
})
const scanStatus = reactive<MonthlyZoneScanStatus>({
  running: false,
  started_at: null,
  finished_at: null,
  trade_date: null,
  closed_month_end: null,
  scanned: 0,
  total: 0,
  hits: 0,
  resonance: 0,
  inside: 0,
  near: 0,
  elapsed_sec: 0,
  error: null,
  message: '',
})
let pollTimer: number | null = null

const scanProgressPct = computed(() => {
  if (!scanStatus.total) return 0
  return Math.min(100, Math.round((scanStatus.scanned / scanStatus.total) * 100))
})

const detailVisible = ref(false)
const detailLoading = ref(false)
const detailRow = ref<MonthlyZoneItem | null>(null)
const detailObs = computed(() => detailRow.value?.detail?.matched_obs || [])
const detailFvgs = computed(() => detailRow.value?.detail?.matched_fvgs || [])

function fmtPx(v: number | null | undefined) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '-'
  return Number(v).toFixed(2)
}

function fmtPct(v: number | null | undefined) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '-'
  return `${Number(v).toFixed(2)}%`
}

async function fetchDates() {
  try {
    const res = await smcMonthlyObserveService.dates(30)
    if (res.success) {
      availableDates.value = res.data || []
    }
  } catch (e) {
    console.warn('加载扫描日期失败', e)
  }
}

async function fetchList() {
  loading.value = true
  try {
    const res = await smcMonthlyObserveService.list(filters)
    if (res.success && res.data) {
      items.value = res.data.items || []
      total.value = res.data.total || 0
      meta.trade_date = res.data.trade_date
      meta.closed_month_end = res.data.closed_month_end
      Object.assign(summary, res.data.summary || {})
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '查询月线观察列表失败')
  } finally {
    loading.value = false
  }
}

function handleSearch() {
  filters.page = 1
  fetchList()
}

function resetFilters() {
  filters.scope = 'all'
  filters.near_threshold_pct = 5
  filters.relation = undefined
  filters.match_type = undefined
  filters.only_overlap = false
  filters.exclude_st = true
  filters.exclude_trash = true
  filters.code_or_name = ''
  filters.monthly_trend = undefined
  filters.sort_by = 'best_dist_pct'
  filters.sort_order = 'asc'
  filters.page = 1
  fetchList()
}

function quickFilter(patch: { relation?: string; match_type?: string }) {
  filters.relation = patch.relation
  filters.match_type = patch.match_type
  filters.only_overlap = false
  filters.page = 1
  fetchList()
}

function onSortChange({ prop, order }: { prop?: string; order?: 'ascending' | 'descending' | null }) {
  if (!prop || !order) {
    filters.sort_by = 'best_dist_pct'
    filters.sort_order = 'asc'
  } else {
    filters.sort_by = prop
    filters.sort_order = order === 'descending' ? 'desc' : 'asc'
  }
  fetchList()
}

async function handleExportCsv() {
  exporting.value = true
  try {
    await smcMonthlyObserveService.exportCsv(filters)
  } catch (e: any) {
    ElMessage.error(e?.message || '导出 CSV 失败')
  } finally {
    exporting.value = false
  }
}

function openScanDialog() {
  scanForm.scope = filters.scope || 'all'
  scanForm.trade_date = filters.trade_date || ''
  scanForm.max_near_pct = 15
  scanForm.codes_text = ''
  scanDialogVisible.value = true
}

async function submitScan() {
  startingScan.value = true
  try {
    const codes = scanForm.codes_text
      .split(/[,，\s]+/)
      .map((s) => s.trim())
      .filter(Boolean)
    const res = await smcMonthlyObserveService.triggerScan({
      trade_date: scanForm.trade_date || undefined,
      scope: scanForm.scope,
      max_near_pct: scanForm.max_near_pct,
      stock_codes: codes.length ? codes : undefined,
    })
    if (res.data) {
      Object.assign(scanStatus, res.data)
    }
    scanBannerVisible.value = true
    scanDialogVisible.value = false
    ElMessage.success(res.message || '已触发扫描任务')
    startPolling()
  } catch (e: any) {
    ElMessage.error(e?.message || '触发扫描失败')
  } finally {
    startingScan.value = false
  }
}

async function pollScanStatus() {
  try {
    const res = await smcMonthlyObserveService.scanStatus()
    const wasRunning = scanStatus.running
    if (res.success && res.data) {
      Object.assign(scanStatus, res.data)
      if (wasRunning && !res.data.running) {
        stopPolling()
        scanBannerVisible.value = true
        if (res.data.error) {
          ElMessage.error(res.data.message || `月线看涨 OB/FVG 扫描失败: ${res.data.error}`)
        } else {
          ElMessage.success('月线看涨 OB/FVG 扫描完成')
          await refreshAll()
        }
      }
    }
  } catch (e) {
    console.warn('查询扫描状态失败', e)
  }
}

function startPolling() {
  stopPolling()
  pollTimer = window.setInterval(pollScanStatus, 2000)
}

function stopPolling() {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
}

async function openDetail(row: MonthlyZoneItem) {
  detailRow.value = row
  detailVisible.value = true
  detailLoading.value = true
  try {
    const res = await smcMonthlyObserveService.detail(row.id)
    if (res.success && res.data) {
      detailRow.value = res.data
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '加载详情失败')
  } finally {
    detailLoading.value = false
  }
}

async function refreshAll() {
  await Promise.all([fetchDates(), fetchList()])
}

onMounted(async () => {
  await refreshAll()
  await pollScanStatus()
  if (scanStatus.running || scanStatus.error) {
    scanBannerVisible.value = true
  }
  if (scanStatus.running) {
    startPolling()
  }
})

onBeforeUnmount(() => {
  stopPolling()
})
</script>

<style scoped>
.smc-monthly-observe-page {
  padding: 16px;
}
.page-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 14px;
  gap: 12px;
}
.page-title {
  margin: 0 0 4px;
  font-size: 20px;
  font-weight: 600;
}
.page-sub {
  margin: 0;
  color: #606266;
  font-size: 13px;
}
.head-actions {
  display: flex;
  gap: 8px;
}
.scan-alert {
  margin-bottom: 12px;
}
.scan-alert-content {
  display: flex;
  align-items: center;
  gap: 16px;
}
.summary-grid {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 12px;
}
.stat-card {
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 6px;
  padding: 12px 14px;
  cursor: pointer;
  transition: all 0.15s ease;
}
.stat-card:hover {
  border-color: #409eff;
}
.stat-card.active {
  border-color: #409eff;
  background: #ecf5ff;
}
.stat-inside .stat-val {
  color: #f56c6c;
}
.stat-resonance .stat-val {
  color: #e6a23c;
}
.stat-label {
  font-size: 12px;
  color: #909399;
  margin-bottom: 4px;
}
.stat-val {
  font-size: 22px;
  font-weight: 600;
  color: #303133;
}
.filter-card {
  margin-bottom: 12px;
}
.filter-form :deep(.el-form-item) {
  margin-bottom: 8px;
}
.stock-cell {
  display: flex;
  flex-direction: column;
}
.stock-code {
  font-weight: 600;
  color: #303133;
}
.stock-name {
  font-size: 12px;
  color: #606266;
}
.zone-line {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.zone-range {
  font-family: monospace;
  font-weight: 500;
}
.sub-muted {
  font-size: 12px;
  color: #909399;
}
.overlap-badge {
  margin-top: 2px;
  font-size: 11px;
  color: #e6a23c;
  font-weight: 600;
}
.pager-row {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}
.detail-body h4 {
  margin: 0 0 8px;
  font-size: 14px;
}
</style>
