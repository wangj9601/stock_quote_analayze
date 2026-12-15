<template>
  <div class="urt-report-analysis">
    <el-card header="历史报告与统计分析">
      <div class="report-header">
        <el-button :loading="loading" @click="refresh">刷新</el-button>
      </div>
      <el-table :data="reports" v-loading="loading" stripe size="small">
        <el-table-column prop="report_id" label="报告ID" width="100">
          <template #default="{ row }">{{ (row.report_id || '').slice(0, 8) }}</template>
        </el-table-column>
        <el-table-column prop="name" label="名称" min-width="160" />
        <el-table-column label="结果摘要" min-width="340">
          <template #default="{ row }">
            <span v-if="row.summary">
              {{ row.summary.total_signals ?? row.summary.total_samples ?? 0 }} 信号 ·
              胜率 {{ formatPct(row.summary.win_rate) }} ·
              均盈亏 {{ row.summary.avg_pnl_pct ?? '-' }}%
              <template v-if="row.summary.profit_factor != null">
                · PF {{ row.summary.profit_factor }}
              </template>
              <template v-if="row.summary.portfolio_metrics?.cumulative_return_pct != null">
                · 组合 {{ row.summary.portfolio_metrics.cumulative_return_pct }}% / 回撤 {{ row.summary.portfolio_metrics.max_drawdown_pct ?? '-' }}%
              </template>
            </span>
            <span v-else>-</span>
          </template>
        </el-table-column>
        <el-table-column prop="created_at" label="完成时间" width="180" />
        <el-table-column label="操作" width="260" fixed="right">
          <template #default="{ row }">
            <el-button size="small" link type="primary" @click="viewReport(row)">查看</el-button>
            <el-button size="small" type="success" @click="downloadReport(row)" :disabled="!row.has_details_csv">下载明细</el-button>
            <el-button size="small" type="danger" plain @click="deleteReport(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="detailVisible" title="URT 报告详情" width="960px" destroy-on-close>
      <div v-if="currentReport" class="report-detail">
        <el-tabs v-model="detailTab">
          <el-tab-pane label="摘要" name="summary">
            <el-descriptions :column="2" border size="small">
              <el-descriptions-item label="报告ID">{{ currentReport.report_id?.slice(0, 8) }}</el-descriptions-item>
              <el-descriptions-item label="名称">{{ currentReport.name }}</el-descriptions-item>
              <el-descriptions-item label="完成时间" :span="2">{{ currentReport.created_at }}</el-descriptions-item>
              <template v-if="currentReport.summary">
                <el-descriptions-item label="信号数">{{ currentReport.summary.total_signals ?? currentReport.summary.total_samples }}</el-descriptions-item>
                <el-descriptions-item label="命中数">{{ currentReport.summary.target_hits ?? currentReport.summary.hit_count }}</el-descriptions-item>
                <el-descriptions-item label="命中率">{{ formatPct(currentReport.summary.hit_rate) }}</el-descriptions-item>
                <el-descriptions-item v-if="reportTargetRangeOpen" label="上限触及率">{{ formatPct(currentReport.summary.hit_rate_upper) }}</el-descriptions-item>
                <el-descriptions-item label="胜率">{{ formatPct(currentReport.summary.win_rate) }}</el-descriptions-item>
                <el-descriptions-item label="净均盈亏">{{ currentReport.summary.avg_pnl_pct }}%</el-descriptions-item>
                <el-descriptions-item v-if="currentReport.summary.avg_gross_pnl_pct != null" label="毛均盈亏">
                  {{ currentReport.summary.avg_gross_pnl_pct }}%
                </el-descriptions-item>
                <el-descriptions-item v-if="currentReport.summary.profit_factor != null" label="盈亏比(PF)">
                  {{ currentReport.summary.profit_factor }}
                </el-descriptions-item>
                <el-descriptions-item v-if="currentReport.summary.round_trip_cost_pct != null" label="双边交易成本">
                  {{ (Number(currentReport.summary.round_trip_cost_pct) * 100).toFixed(2) }}%
                </el-descriptions-item>
                <el-descriptions-item v-if="currentReport.summary.market_regime_filter" label="大盘趋势滤网">
                  {{ formatRegimeFilter(currentReport.summary.market_regime_filter) }}
                </el-descriptions-item>
                <el-descriptions-item label="目标涨幅">{{ formatTargetPctRange(currentReport.summary) }}</el-descriptions-item>
                <el-descriptions-item label="观察日数">{{ currentReport.summary.horizon_days }}</el-descriptions-item>
                <el-descriptions-item label="日期区间" :span="2">
                  {{ currentReport.summary.start_date }} ~ {{ currentReport.summary.end_date }}
                </el-descriptions-item>
              </template>
            </el-descriptions>

            <template v-if="portfolioMetrics">
              <h4 class="mt-4 mb-2">组合表现（等权槽位）</h4>
              <el-descriptions :column="3" border size="small">
                <el-descriptions-item label="并发槽位上限">{{ portfolioMetrics.max_concurrent_positions ?? '-' }}</el-descriptions-item>
                <el-descriptions-item label="接受 / 跳过笔数">
                  {{ portfolioMetrics.taken_trades ?? 0 }} / {{ portfolioMetrics.skipped_trades ?? 0 }}
                </el-descriptions-item>
                <el-descriptions-item label="期末净值">{{ portfolioMetrics.final_equity ?? '-' }}</el-descriptions-item>
                <el-descriptions-item label="组合累计净收益">{{ portfolioMetrics.cumulative_return_pct ?? '-' }}%</el-descriptions-item>
                <el-descriptions-item label="组合最大回撤">{{ portfolioMetrics.max_drawdown_pct ?? '-' }}%</el-descriptions-item>
                <el-descriptions-item label="收益回撤比(Calmar)">{{ portfolioMetrics.calmar_ratio ?? '-' }}</el-descriptions-item>
              </el-descriptions>
            </template>

            <template v-if="optimizationAdviceList.length">
              <h4 class="mt-4 mb-2">策略诊断与优化建议</h4>
              <div class="advice-list">
                <el-alert
                  v-for="(item, idx) in optimizationAdviceList"
                  :key="idx"
                  :type="mapAdviceType(item.level)"
                  :closable="false"
                  show-icon
                  class="mb-2"
                >
                  <template #title>
                    <el-tag size="small" :type="mapTagType(item.level)" class="mr-2">{{ item.category || '诊断' }}</el-tag>
                    <span class="advice-title">{{ item.title }}</span>
                  </template>
                  <div class="advice-body">
                    <div v-if="item.detail"><strong>实证：</strong>{{ item.detail }}</div>
                    <div v-if="item.suggestion" class="mt-1"><strong>建议：</strong>{{ item.suggestion }}</div>
                  </div>
                </el-alert>
              </div>
            </template>

            <h4 v-if="scoreBucketRows.length" class="mt-4 mb-2">按分数分桶</h4>
            <el-table v-if="scoreBucketRows.length" :data="scoreBucketRows" size="small" border>
              <el-table-column prop="name" label="分桶" />
              <el-table-column prop="total" label="样本" width="80" />
              <el-table-column prop="hit" label="命中" width="80" />
              <el-table-column label="命中率" width="100">
                <template #default="{ row }">{{ formatPct(row.hit_rate) }}</template>
              </el-table-column>
              <el-table-column label="胜率" width="100">
                <template #default="{ row }">{{ formatPct(row.win_rate) }}</template>
              </el-table-column>
              <el-table-column label="均盈亏" width="100">
                <template #default="{ row }">{{ row.avg_pnl_pct ?? '-' }}%</template>
              </el-table-column>
            </el-table>

            <h4 v-if="factorBucketRows.length" class="mt-4 mb-2">按信号因子分桶</h4>
            <el-table v-if="factorBucketRows.length" :data="factorBucketRows" size="small" border>
              <el-table-column prop="factor" label="因子" width="120" />
              <el-table-column prop="bucket" label="分箱" width="100" />
              <el-table-column prop="total" label="样本" width="70" />
              <el-table-column label="命中率" width="90">
                <template #default="{ row }">{{ formatPct(row.hit_rate) }}</template>
              </el-table-column>
              <el-table-column label="均盈亏" width="90">
                <template #default="{ row }">{{ row.avg_pnl_pct ?? '-' }}%</template>
              </el-table-column>
              <el-table-column label="均最大涨幅" width="100">
                <template #default="{ row }">{{ row.avg_max_gain_pct ?? '-' }}%</template>
              </el-table-column>
            </el-table>
          </el-tab-pane>
          <el-tab-pane label="分布图表" name="charts" v-if="currentReport.summary">
            <div
              v-if="hasEquityCurve"
              ref="equityChartRef"
              style="width:100%;height:280px;margin-bottom:16px"
            ></div>
            <div ref="holdingChartRef" style="width:100%;height:260px;margin-bottom:16px"></div>
            <div ref="monthlyChartRef" style="width:100%;height:260px"></div>
          </el-tab-pane>
        </el-tabs>
      </div>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, inject, nextTick, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import * as echarts from 'echarts'

const urtApi = inject<any>('urtApi')
const loading = ref(false)
const reports = ref<any[]>([])
const detailVisible = ref(false)
const detailTab = ref('summary')
const currentReport = ref<any>(null)
const equityChartRef = ref<HTMLElement | null>(null)
const holdingChartRef = ref<HTMLElement | null>(null)
const monthlyChartRef = ref<HTMLElement | null>(null)
let equityChart: echarts.ECharts | null = null
let holdingChart: echarts.ECharts | null = null
let monthlyChart: echarts.ECharts | null = null

const portfolioMetrics = computed(() => currentReport.value?.summary?.portfolio_metrics || null)
const optimizationAdviceList = computed(() => {
  const list = currentReport.value?.summary?.optimization_advice
  return Array.isArray(list) ? list : []
})
const hasEquityCurve = computed(() => {
  const curve = portfolioMetrics.value?.equity_curve
  return Array.isArray(curve) && curve.length > 0
})

function formatRegimeFilter(mrf: any) {
  if (!mrf) return '-'
  if (!mrf.enabled) return '未开启'
  return `${mrf.index_code || '000300'} ≥ MA${mrf.ma_period || 20}（屏蔽 ${mrf.blocked_days ?? 0} 日）`
}

function mapAdviceType(level: string): 'success' | 'info' | 'warning' | 'error' {
  const lv = String(level || '').toLowerCase()
  if (lv === 'success') return 'success'
  if (lv === 'warning') return 'warning'
  if (lv === 'danger' || lv === 'error') return 'error'
  return 'info'
}

function mapTagType(level: string): 'success' | 'info' | 'warning' | 'danger' {
  const lv = String(level || '').toLowerCase()
  if (lv === 'success') return 'success'
  if (lv === 'warning') return 'warning'
  if (lv === 'danger' || lv === 'error') return 'danger'
  return 'info'
}

const scoreBucketRows = computed(() => {
  const buckets = currentReport.value?.summary?.by_score_bucket || {}
  return Object.keys(buckets).map((name) => ({
    name,
    total: buckets[name]?.total ?? 0,
    hit: buckets[name]?.hit ?? 0,
    hit_rate: buckets[name]?.hit_rate ?? 0,
    win_rate: buckets[name]?.win_rate,
    avg_pnl_pct: buckets[name]?.avg_pnl_pct,
  }))
})

const factorBucketRows = computed(() => {
  const factors = currentReport.value?.summary?.by_factor_bucket || {}
  const rows: any[] = []
  Object.keys(factors).forEach((key) => {
    const spec = factors[key] || {}
    const label = spec.label || key
    const bins = Array.isArray(spec.bins) ? spec.bins : []
    bins.forEach((b: any) => {
      rows.push({
        factor: label,
        bucket: b.bucket,
        total: b.total,
        hit_rate: b.hit_rate,
        avg_pnl_pct: b.avg_pnl_pct,
        avg_max_gain_pct: b.avg_max_gain_pct,
      })
    })
  })
  return rows
})

function formatPct(v: unknown) {
  const n = Number(v)
  if (Number.isNaN(n)) return '-'
  return `${(n * 100).toFixed(2)}%`
}

function formatTargetPctRange(src: any) {
  if (!src) return '-'
  const lo = Number(src.target_pct || 0) * 100
  const hiRaw = src.target_pct_max
  const hi = hiRaw == null || hiRaw === '' ? lo : Number(hiRaw) * 100
  if (!Number.isFinite(lo)) return '-'
  if (!Number.isFinite(hi) || Math.abs(hi - lo) < 1e-6) return `${lo.toFixed(1)}%`
  return `${lo.toFixed(1)}%～${hi.toFixed(1)}%`
}

const reportTargetRangeOpen = computed(() => {
  const s = currentReport.value?.summary
  if (!s) return false
  const lo = Number(s.target_pct || 0)
  const hi = s.target_pct_max == null || s.target_pct_max === '' ? lo : Number(s.target_pct_max)
  return Number.isFinite(hi) && Math.abs(hi - lo) > 1e-9
})

async function refresh() {
  if (!urtApi) return
  loading.value = true
  try {
    reports.value = await urtApi.getReports({ limit: 100 })
  } catch (e: any) {
    ElMessage.error(e.message || '获取报告失败')
    reports.value = []
  } finally {
    loading.value = false
  }
}

async function viewReport(row: any) {
  try {
    currentReport.value = await urtApi.getReport(row.report_id)
    detailTab.value = 'summary'
    detailVisible.value = true
    await nextTick()
  } catch (e: any) {
    ElMessage.error(e.message || '获取报告详情失败')
  }
}

function renderCharts() {
  const summary = currentReport.value?.summary
  if (!summary) return
  const curve = summary.portfolio_metrics?.equity_curve || []
  const hist = summary.holding_days_histogram || {}
  const monthly = summary.monthly_returns || []
  if (equityChartRef.value && Array.isArray(curve) && curve.length) {
    equityChart?.dispose()
    equityChart = echarts.init(equityChartRef.value)
    equityChart.setOption({
      title: { text: '组合资金净值与回撤曲线', left: 'center', textStyle: { fontSize: 14 } },
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, data: ['组合净值', '回撤(%)'] },
      grid: { left: 52, right: 56, top: 40, bottom: 36 },
      xAxis: { type: 'category', data: curve.map((c: any) => c.date) },
      yAxis: [
        { type: 'value', name: '净值', scale: true },
        { type: 'value', name: '回撤%', max: 0 },
      ],
      series: [
        {
          name: '组合净值',
          type: 'line',
          data: curve.map((c: any) => c.equity),
          smooth: true,
          itemStyle: { color: '#409eff' },
        },
        {
          name: '回撤(%)',
          type: 'line',
          yAxisIndex: 1,
          data: curve.map((c: any) => Number((Number(c.drawdown || 0) * 100).toFixed(2))),
          areaStyle: { color: 'rgba(245, 108, 108, 0.18)' },
          itemStyle: { color: '#f56c6c' },
        },
      ],
    })
  }
  if (holdingChartRef.value) {
    holdingChart?.dispose()
    holdingChart = echarts.init(holdingChartRef.value)
    holdingChart.setOption({
      title: { text: '持有天数分布', left: 'center', textStyle: { fontSize: 14 } },
      tooltip: { trigger: 'axis' },
      xAxis: { type: 'category', data: Object.keys(hist) },
      yAxis: { type: 'value', name: '笔数' },
      series: [{ type: 'bar', data: Object.values(hist), itemStyle: { color: '#409eff' } }],
    })
  }
  if (monthlyChartRef.value && monthly.length) {
    monthlyChart?.dispose()
    monthlyChart = echarts.init(monthlyChartRef.value)
    monthlyChart.setOption({
      title: { text: '分月平均盈亏(%)', left: 'center', textStyle: { fontSize: 14 } },
      tooltip: { trigger: 'axis' },
      xAxis: { type: 'category', data: monthly.map((m: any) => m.month) },
      yAxis: { type: 'value', name: '%' },
      series: [{ type: 'line', data: monthly.map((m: any) => m.return_pct), smooth: true, itemStyle: { color: '#67c23a' } }],
    })
  }
}

watch(detailTab, async (tab) => {
  if (tab === 'charts' && detailVisible.value) {
    await nextTick()
    renderCharts()
  }
})

watch(detailVisible, (v) => {
  if (!v) {
    equityChart?.dispose()
    holdingChart?.dispose()
    monthlyChart?.dispose()
    equityChart = null
    holdingChart = null
    monthlyChart = null
  }
})

function downloadReport(row: any) {
  window.open(urtApi.reportDownloadUrl(row.report_id), '_blank')
}

async function deleteReport(row: any) {
  try {
    await ElMessageBox.confirm(`确认删除报告「${row.name}」？`, '提示', { type: 'warning' })
    await urtApi.deleteReport(row.report_id)
    ElMessage.success('已删除')
    await refresh()
  } catch (e: any) {
    if (e !== 'cancel') ElMessage.error(e.message || '删除失败')
  }
}

onMounted(refresh)

defineExpose({ refresh })
</script>

<style scoped>
.report-header { margin-bottom: 12px; }
.mt-4 { margin-top: 16px; }
.mt-1 { margin-top: 4px; }
.mb-2 { margin-bottom: 8px; }
.mr-2 { margin-right: 8px; }
.advice-title { font-weight: 600; }
.advice-body { font-size: 13px; line-height: 1.55; color: #334155; }
</style>
