<template>
  <div class="turnaround-veto-view">
    <div class="page-header">
      <h1 class="page-title">垃圾股排雷查询</h1>
      <p class="page-subtitle">
        支持全市场财务排雷快照直查（非标审计意见、有息负债率、现金短债比、疑似资金占用、商誉占比、中登质押率）与困境反转一票否决明细查询
      </p>
    </div>

    <el-tabs v-model="activeTab" type="card" class="main-tabs" @tab-change="onTabChange">
      <!-- Tab 1：全市场财务排雷快照（非标审计直查） -->
      <el-tab-pane label="全市场财务排雷快照（非标审计直查）" name="snapshot">
        <el-row :gutter="12" class="stat-row">
          <el-col :xs="12" :sm="8" :md="4">
            <el-card
              shadow="never"
              class="stat-card stat-card-total"
              :class="{ 'stat-card-active': !snapQuery.risk_filter && !snapQuery.only_non_standard_audit }"
              @click="selectSnapRisk('')"
            >
              <div class="stat-label">快照覆盖（{{ snapSummary.latest_annual_report_date || '--' }}）</div>
              <div class="stat-value">{{ snapSummary.total_stocks }}</div>
            </el-card>
          </el-col>
          <el-col :xs="12" :sm="8" :md="4">
            <el-card
              shadow="never"
              class="stat-card"
              :class="{ 'stat-card-active': snapQuery.risk_filter === 'non_std_audit' || snapQuery.only_non_standard_audit }"
              @click="selectSnapRisk('non_std_audit')"
            >
              <div class="stat-label">非标审计意见</div>
              <div class="stat-value text-danger">{{ snapSummary.non_standard_audit_count }}</div>
            </el-card>
          </el-col>
          <el-col :xs="12" :sm="8" :md="4">
            <el-card
              shadow="never"
              class="stat-card"
              :class="{ 'stat-card-active': snapQuery.risk_filter === 'high_pledge' }"
              @click="selectSnapRisk('high_pledge')"
            >
              <div class="stat-label">高质押 ≥30%（{{ snapSummary.pledge_latest_date || '--' }}）</div>
              <div class="stat-value">{{ snapSummary.high_pledge_count }}</div>
            </el-card>
          </el-col>
          <el-col :xs="12" :sm="8" :md="4">
            <el-card
              shadow="never"
              class="stat-card"
              :class="{ 'stat-card-active': snapQuery.risk_filter === 'high_other_rece' }"
              @click="selectSnapRisk('high_other_rece')"
            >
              <div class="stat-label">疑似资金占用（其他应收&gt;10%）</div>
              <div class="stat-value">{{ snapSummary.high_other_rece_count }}</div>
            </el-card>
          </el-col>
          <el-col :xs="12" :sm="8" :md="4">
            <el-card
              shadow="never"
              class="stat-card"
              :class="{ 'stat-card-active': snapQuery.risk_filter === 'severe_cash_debt' }"
              @click="selectSnapRisk('severe_cash_debt')"
            >
              <div class="stat-label">高危偿债（短债比&lt;0.5）</div>
              <div class="stat-value">{{ snapSummary.severe_cash_debt_count }}</div>
            </el-card>
          </el-col>
          <el-col :xs="12" :sm="8" :md="4">
            <el-card
              shadow="never"
              class="stat-card"
              :class="{ 'stat-card-active': snapQuery.risk_filter === 'high_goodwill' }"
              @click="selectSnapRisk('high_goodwill')"
            >
              <div class="stat-label">高商誉（&gt;30%）</div>
              <div class="stat-value">{{ snapSummary.high_goodwill_count }}</div>
            </el-card>
          </el-col>
        </el-row>

        <el-card shadow="never" class="filter-card">
          <el-form :inline="true" class="filter-form">
            <el-form-item label="非标直查">
              <el-switch
                v-model="snapQuery.only_non_standard_audit"
                active-text="仅看非标审计"
                @change="onSnapSearch"
              />
            </el-form-item>

            <el-form-item label="审计意见">
              <el-select
                v-model="snapQuery.audit_opinion"
                clearable
                filterable
                placeholder="全部审计意见"
                style="width: 210px"
                @change="onSnapSearch"
              >
                <el-option
                  v-for="op in snapSummary.opinion_breakdown"
                  :key="op.opinion"
                  :label="`${op.opinion} (${op.count})`"
                  :value="op.opinion"
                />
              </el-select>
            </el-form-item>

            <el-form-item label="风险维度">
              <el-select
                v-model="snapQuery.risk_filter"
                clearable
                placeholder="全部维度"
                style="width: 170px"
                @change="onSnapSearch"
              >
                <el-option label="非标审计意见" value="non_std_audit" />
                <el-option label="高质押（≥30%）" value="high_pledge" />
                <el-option label="疑似资金占用（>10%）" value="high_other_rece" />
                <el-option label="高危偿债（短债比<0.5）" value="severe_cash_debt" />
                <el-option label="高商誉（>30%）" value="high_goodwill" />
                <el-option label="净资产为负" value="neg_net_assets" />
              </el-select>
            </el-form-item>

            <el-form-item label="板型">
              <el-select
                v-model="snapQuery.boards"
                multiple
                collapse-tags
                clearable
                placeholder="全部板型"
                style="width: 190px"
                @change="onSnapSearch"
              >
                <el-option label="主板" value="MAIN" />
                <el-option label="中小板" value="SZ_SME" />
                <el-option label="创业板" value="CYB" />
                <el-option label="科创板" value="KCB" />
                <el-option label="北证" value="BJ" />
              </el-select>
            </el-form-item>

            <el-form-item label="关键词">
              <el-input
                v-model="snapQuery.keyword"
                clearable
                placeholder="代码 / 名称 / 行业 / 意见"
                style="width: 200px"
                @keyup.enter="onSnapSearch"
                @clear="onSnapSearch"
              />
            </el-form-item>

            <el-form-item>
              <el-button type="primary" @click="onSnapSearch">查询</el-button>
              <el-button @click="onSnapReset">重置</el-button>
            </el-form-item>
          </el-form>
        </el-card>

        <el-card shadow="never" class="table-card">
          <el-table :data="snapItems" stripe v-loading="snapLoading" empty-text="暂无符合条件的财务排雷快照">
            <el-table-column prop="code" label="代码" width="90" fixed="left" />
            <el-table-column prop="name" label="名称" width="105" fixed="left" show-overflow-tooltip />
            <el-table-column prop="industry" label="行业" width="105" show-overflow-tooltip />
            <el-table-column prop="board_segment" label="板型" width="75">
              <template #default="{ row }">
                <el-tag size="small" type="info">{{ boardLabel(row.board_segment) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="最新年报审计意见" min-width="210">
              <template #default="{ row }">
                <el-tag
                  v-if="row.is_non_standard_audit === true"
                  size="small"
                  type="danger"
                  effect="dark"
                >
                  {{ row.audit_opinion || '非标审计意见' }}
                </el-tag>
                <el-tag
                  v-else-if="row.audit_opinion"
                  size="small"
                  type="success"
                  effect="plain"
                >
                  {{ row.audit_opinion }}
                </el-tag>
                <span v-else class="text-muted">--</span>
                <span v-if="row.annual_report_date" class="sub-date">({{ row.annual_report_date }})</span>
              </template>
            </el-table-column>
            <el-table-column label="年营收(亿)" width="95" align="right">
              <template #default="{ row }">{{ fmtNum(row.revenue_yi) }}</template>
            </el-table-column>
            <el-table-column label="扣非净利(亿)" width="105" align="right">
              <template #default="{ row }">
                <span :class="{ 'text-danger': row.deducted_net_profit_yi != null && row.deducted_net_profit_yi < 0 }">
                  {{ fmtNum(row.deducted_net_profit_yi) }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="净资产(亿)" width="95" align="right">
              <template #default="{ row }">
                <span :class="{ 'text-danger': row.net_assets_yi != null && row.net_assets_yi < 0 }">
                  {{ fmtNum(row.net_assets_yi) }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="总负债率" width="88" align="right">
              <template #default="{ row }">{{ fmtPct(row.debt_to_asset_ratio) }}</template>
            </el-table-column>
            <el-table-column label="有息负债率" width="95" align="right">
              <template #default="{ row }">
                <span :class="{ 'text-danger': row.ib_debt_ratio != null && row.ib_debt_ratio > 40 }">
                  {{ fmtPct(row.ib_debt_ratio) }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="现金短债比" width="95" align="right">
              <template #default="{ row }">
                <span :class="{ 'text-danger': row.cash_to_short_debt != null && row.cash_to_short_debt < 0.5 }">
                  {{ fmtNum(row.cash_to_short_debt) }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="商誉占比" width="88" align="right">
              <template #default="{ row }">
                <span :class="{ 'text-danger': row.goodwill_to_net_assets_ratio != null && row.goodwill_to_net_assets_ratio > 30 }">
                  {{ fmtPct(row.goodwill_to_net_assets_ratio) }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="其他应收占比" width="105" align="right">
              <template #default="{ row }">
                <span :class="{ 'text-danger': row.other_rece_ratio != null && row.other_rece_ratio > 10 }">
                  {{ fmtPct(row.other_rece_ratio) }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="质押率(总股本)" width="115" align="right">
              <template #default="{ row }">
                <span :class="{ 'text-danger': row.pledge_ratio != null && row.pledge_ratio >= 30 }">
                  {{ fmtPct(row.pledge_ratio) }}
                </span>
              </template>
            </el-table-column>
          </el-table>

          <div class="pager-wrap">
            <el-pagination
              v-model:current-page="snapQuery.page"
              v-model:page-size="snapQuery.page_size"
              :total="snapTotal"
              :page-sizes="[20, 50, 100, 200]"
              layout="total, sizes, prev, pager, next, jumper"
              @size-change="onSnapSearch"
              @current-change="loadSnapList"
            />
          </div>
        </el-card>
      </el-tab-pane>

      <!-- Tab 2：困境反转一票否决明细（保留原有功能） -->
      <el-tab-pane label="困境反转一票否决明细" name="veto">
        <!-- 汇总卡片 -->
        <el-row :gutter="12" class="stat-row">
          <el-col :xs="12" :sm="8" :md="5">
            <el-card shadow="never" class="stat-card stat-card-total" @click="selectCategory('')">
              <div class="stat-label">排雷总数（{{ summary.trade_date || '--' }}）</div>
              <div class="stat-value">{{ summary.total }}</div>
            </el-card>
          </el-col>
          <el-col
            v-for="cat in summary.categories.slice(0, 7)"
            :key="cat.category"
            :xs="12"
            :sm="8"
            :md="5"
          >
            <el-card
              shadow="never"
              class="stat-card"
              :class="{ 'stat-card-active': query.category === cat.category }"
              @click="selectCategory(cat.category)"
            >
              <div class="stat-label">{{ cat.category }}</div>
              <div class="stat-value">{{ cat.count }}</div>
            </el-card>
          </el-col>
        </el-row>

        <!-- 筛选栏 -->
        <el-card shadow="never" class="filter-card">
          <el-form :inline="true" class="filter-form">
            <el-form-item label="基准日">
              <el-select
                v-model="query.trade_date"
                clearable
                placeholder="最新预计算日"
                style="width: 150px"
                @change="onDateChange"
              >
                <el-option
                  v-for="d in summary.available_dates"
                  :key="d"
                  :label="d"
                  :value="d"
                />
              </el-select>
            </el-form-item>

            <el-form-item label="否决分类">
              <el-select
                v-model="query.category"
                clearable
                placeholder="全部分类"
                style="width: 160px"
                @change="onSearch"
              >
                <el-option
                  v-for="cat in summary.categories"
                  :key="cat.category"
                  :label="`${cat.category} (${cat.count})`"
                  :value="cat.category"
                />
              </el-select>
            </el-form-item>

            <el-form-item label="板型">
              <el-select
                v-model="query.boards"
                multiple
                collapse-tags
                clearable
                placeholder="全部板型"
                style="width: 190px"
                @change="onSearch"
              >
                <el-option label="主板" value="MAIN" />
                <el-option label="中小板" value="SZ_SME" />
                <el-option label="创业板" value="CYB" />
                <el-option label="科创板" value="KCB" />
                <el-option label="北证" value="BJ" />
              </el-select>
            </el-form-item>

            <el-form-item label="关键词">
              <el-input
                v-model="query.keyword"
                clearable
                placeholder="代码 / 名称 / 行业 / 原因"
                style="width: 220px"
                @keyup.enter="onSearch"
                @clear="onSearch"
              />
            </el-form-item>

            <el-form-item>
              <el-button type="primary" @click="onSearch">查询</el-button>
              <el-button @click="onReset">重置</el-button>
              <el-button type="warning" plain :loading="precomputing" @click="onPrecompute">
                刷新预计算排雷表
              </el-button>
            </el-form-item>
          </el-form>
          <div class="meta-hint">
            <span v-if="coverage.table_exists">
              财务扩展快照覆盖：<strong>{{ coverage.stock_count }}</strong> 只（最新报告期：{{ coverage.latest_report_date || '--' }}）
            </span>
            <span v-if="latestRun" style="margin-left: 16px">
              最近预计算：{{ latestRun.trade_date }}（{{ latestRun.status }}，耗时 {{ latestRun.duration_sec }}s）
            </span>
          </div>
        </el-card>

        <!-- 明细表格 -->
        <el-card shadow="never" class="table-card">
          <el-table :data="items" stripe v-loading="loading" empty-text="暂无排雷明细（如刚上线，请先点击「刷新预计算排雷表」）">
            <el-table-column prop="code" label="代码" width="95" fixed="left" />
            <el-table-column prop="name" label="名称" width="110" fixed="left" />
            <el-table-column prop="industry" label="行业" width="110" show-overflow-tooltip />
            <el-table-column prop="board_segment" label="板型" width="85">
              <template #default="{ row }">
                <el-tag size="small" type="info">{{ boardLabel(row.board_segment) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="否决标签" min-width="190">
              <template #default="{ row }">
                <el-tag
                  v-for="cat in row.categories"
                  :key="cat"
                  size="small"
                  type="danger"
                  effect="light"
                  style="margin: 2px 4px 2px 0"
                >
                  {{ cat }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="具体否决原因" min-width="340">
              <template #default="{ row }">
                <div v-for="(r, idx) in row.veto_reasons" :key="idx" class="reason-line">
                  {{ idx + 1 }}. {{ r }}
                </div>
              </template>
            </el-table-column>
            <el-table-column label="最近财报摘要" min-width="190">
              <template #default="{ row }">
                <div v-if="row.fundamental_summary?.fina_summary" class="fina-line">
                  <span>{{ row.fundamental_summary.fina_summary.end_date || '--' }}</span>
                  <span> · 营收{{ fmtPct(row.fundamental_summary.fina_summary.q_sales_yoy) }}</span>
                  <span> · 净利{{ fmtPct(row.fundamental_summary.fina_summary.q_profit_yoy) }}</span>
                  <span> · ROE{{ fmtPct(row.fundamental_summary.fina_summary.roe) }}</span>
                </div>
                <span v-else class="text-muted">--</span>
              </template>
            </el-table-column>
          </el-table>

          <div class="pager-wrap">
            <el-pagination
              v-model:current-page="query.page"
              v-model:page-size="query.page_size"
              :total="total"
              :page-sizes="[20, 50, 100, 200]"
              layout="total, sizes, prev, pager, next, jumper"
              @size-change="onSearch"
              @current-change="loadList"
            />
          </div>
        </el-card>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import turnaroundApi, {
  type RiskSnapshotItem,
  type RiskSnapshotSummaryResp,
  type VetoStockItem,
  type VetoSummaryResp
} from '@/services/turnaroundApi'

const activeTab = ref<'snapshot' | 'veto'>('snapshot')

// ── Tab 1：全市场财务排雷快照（默认进入直接勾选「仅看非标审计」或全量直查） ──
const snapLoading = ref(false)
const snapTotal = ref(0)
const snapItems = ref<RiskSnapshotItem[]>([])
const snapSummary = reactive<RiskSnapshotSummaryResp>({
  success: true,
  total_stocks: 0,
  non_standard_audit_count: 0,
  high_pledge_count: 0,
  high_other_rece_count: 0,
  severe_cash_debt_count: 0,
  high_goodwill_count: 0,
  neg_net_assets_count: 0,
  latest_annual_report_date: null,
  pledge_latest_date: null,
  opinion_breakdown: []
})

const snapQuery = reactive({
  only_non_standard_audit: true,
  audit_opinion: '' as string,
  risk_filter: '' as string,
  boards: [] as string[],
  keyword: '' as string,
  page: 1,
  page_size: 50
})

// ── Tab 2：困境反转一票否决明细 ──
const loading = ref(false)
const precomputing = ref(false)
const total = ref(0)
const items = ref<VetoStockItem[]>([])
const coverage = ref<any>({})
const latestRun = ref<any>(null)
const vetoLoaded = ref(false)

const summary = reactive<VetoSummaryResp>({
  success: true,
  trade_date: null,
  available_dates: [],
  total: 0,
  categories: []
})

const query = reactive({
  trade_date: '' as string,
  category: '' as string,
  boards: [] as string[],
  keyword: '' as string,
  page: 1,
  page_size: 50
})

function boardLabel(seg: string) {
  const map: Record<string, string> = {
    MAIN: '主板',
    SZ_SME: '中小板',
    CYB: '创业板',
    KCB: '科创板',
    BJ: '北证'
  }
  return map[seg] || seg || '--'
}

function fmtPct(v: number | null | undefined) {
  if (v == null || Number.isNaN(Number(v))) return '--'
  return `${Number(v).toFixed(1)}%`
}

function fmtNum(v: number | null | undefined) {
  if (v == null || Number.isNaN(Number(v))) return '--'
  return Number(v).toFixed(2)
}

async function loadSnapSummary() {
  try {
    const resp = await turnaroundApi.getRiskSnapshotSummary()
    const s = (resp as any)?.data ?? resp
    snapSummary.total_stocks = s?.total_stocks || 0
    snapSummary.non_standard_audit_count = s?.non_standard_audit_count || 0
    snapSummary.high_pledge_count = s?.high_pledge_count || 0
    snapSummary.high_other_rece_count = s?.high_other_rece_count || 0
    snapSummary.severe_cash_debt_count = s?.severe_cash_debt_count || 0
    snapSummary.high_goodwill_count = s?.high_goodwill_count || 0
    snapSummary.neg_net_assets_count = s?.neg_net_assets_count || 0
    snapSummary.latest_annual_report_date = s?.latest_annual_report_date || null
    snapSummary.pledge_latest_date = s?.pledge_latest_date || null
    snapSummary.opinion_breakdown = s?.opinion_breakdown || []
  } catch (e: any) {
    ElMessage.error(`加载财务排雷快照汇总失败：${e?.message || e}`)
  }
}

async function loadSnapList() {
  snapLoading.value = true
  try {
    const resp = await turnaroundApi.listRiskSnapshots({
      only_non_standard_audit: snapQuery.only_non_standard_audit || undefined,
      audit_opinion: snapQuery.audit_opinion || undefined,
      risk_filter: snapQuery.risk_filter || undefined,
      board_segments: snapQuery.boards.length ? snapQuery.boards.join(',') : undefined,
      keyword: snapQuery.keyword.trim() || undefined,
      page: snapQuery.page,
      page_size: snapQuery.page_size
    })
    const data = (resp as any)?.data ?? resp
    snapTotal.value = data?.total || 0
    snapItems.value = data?.items || []
  } catch (e: any) {
    ElMessage.error(`查询财务排雷快照失败：${e?.message || e}`)
  } finally {
    snapLoading.value = false
  }
}

function selectSnapRisk(rf: string) {
  snapQuery.risk_filter = rf
  snapQuery.only_non_standard_audit = rf === 'non_std_audit'
  snapQuery.page = 1
  loadSnapList()
}

function onSnapSearch() {
  snapQuery.page = 1
  loadSnapList()
}

function onSnapReset() {
  snapQuery.only_non_standard_audit = false
  snapQuery.audit_opinion = ''
  snapQuery.risk_filter = ''
  snapQuery.boards = []
  snapQuery.keyword = ''
  snapQuery.page = 1
  loadSnapList()
}

async function loadStatusAndSummary() {
  try {
    const [stRes, sumRes] = await Promise.all([
      turnaroundApi.getStatus(),
      turnaroundApi.getVetoSummary(query.trade_date || undefined)
    ])
    const st = (stRes as any)?.data ?? stRes
    coverage.value = st?.risk_snapshot_coverage || {}
    latestRun.value = st?.latest_run || null

    const s = (sumRes as any)?.data ?? sumRes
    summary.trade_date = s?.trade_date || null
    summary.available_dates = s?.available_dates || []
    summary.total = s?.total || 0
    summary.categories = s?.categories || []
    if (!query.trade_date && summary.trade_date) {
      query.trade_date = summary.trade_date
    }
  } catch (e: any) {
    ElMessage.error(`加载排雷汇总失败：${e?.message || e}`)
  }
}

async function loadList() {
  loading.value = true
  try {
    const resp = await turnaroundApi.listVetoStocks({
      trade_date: query.trade_date || undefined,
      category: query.category || undefined,
      keyword: query.keyword.trim() || undefined,
      board_segments: query.boards.length ? query.boards.join(',') : undefined,
      page: query.page,
      page_size: query.page_size
    })
    const data = (resp as any)?.data ?? resp
    total.value = data?.total || 0
    items.value = data?.items || []
  } catch (e: any) {
    ElMessage.error(`查询垃圾股列表失败：${e?.message || e}`)
  } finally {
    loading.value = false
  }
}

function selectCategory(cat: string) {
  query.category = query.category === cat ? '' : cat
  query.page = 1
  loadList()
}

async function onDateChange() {
  query.page = 1
  await loadStatusAndSummary()
  await loadList()
}

function onSearch() {
  query.page = 1
  loadList()
}

function onReset() {
  query.category = ''
  query.boards = []
  query.keyword = ''
  query.page = 1
  loadList()
}

async function onPrecompute() {
  precomputing.value = true
  try {
    const resp = await turnaroundApi.triggerPrecompute({
      boards: ['MAIN', 'SZ_SME', 'CYB', 'KCB'],
      min_score: 40,
      max_results: 1000
    })
    const data = (resp as any)?.data ?? resp
    if (data?.success) {
      ElMessage.success(data.message || '已触发预计算，请稍后刷新')
      setTimeout(async () => {
        await loadStatusAndSummary()
        await loadList()
      }, 6000)
    } else {
      ElMessage.warning(data?.message || '触发未成功')
    }
  } catch (e: any) {
    ElMessage.error(`触发预计算失败：${e?.message || e}`)
  } finally {
    precomputing.value = false
  }
}

async function onTabChange(name: string | number) {
  if (name === 'veto' && !vetoLoaded.value) {
    vetoLoaded.value = true
    await loadStatusAndSummary()
    await loadList()
  }
}

onMounted(async () => {
  await Promise.all([loadSnapSummary(), loadSnapList()])
})
</script>

<style scoped>
.turnaround-veto-view {
  padding: 4px 0;
}
.page-header {
  margin-bottom: 14px;
}
.page-title {
  font-size: 20px;
  font-weight: 600;
  margin: 0 0 6px;
}
.page-subtitle {
  margin: 0;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.main-tabs {
  margin-top: 4px;
}
.stat-row {
  margin-bottom: 12px;
}
.stat-card {
  cursor: pointer;
  margin-bottom: 8px;
  transition: border-color 0.2s ease, transform 0.15s ease;
}
.stat-card:hover {
  border-color: var(--el-color-danger);
  transform: translateY(-1px);
}
.stat-card-active {
  border-color: var(--el-color-danger);
  background: var(--el-color-danger-light-9);
}
.stat-card-total {
  border-color: var(--el-color-primary-light-5);
}
.stat-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  margin-bottom: 4px;
}
.stat-value {
  font-size: 22px;
  font-weight: 700;
  color: var(--el-text-color-primary);
}
.text-danger {
  color: var(--el-color-danger);
  font-weight: 600;
}
.sub-date {
  margin-left: 6px;
  font-size: 11px;
  color: var(--el-text-color-secondary);
}
.filter-card {
  margin-bottom: 12px;
}
.meta-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.reason-line {
  font-size: 12px;
  line-height: 1.5;
  color: var(--el-text-color-regular);
}
.fina-line {
  font-size: 12px;
  color: var(--el-text-color-regular);
}
.text-muted {
  color: var(--el-text-color-placeholder);
}
.pager-wrap {
  display: flex;
  justify-content: flex-end;
  margin-top: 14px;
}
</style>
