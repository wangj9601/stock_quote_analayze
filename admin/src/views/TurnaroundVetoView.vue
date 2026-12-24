<template>
  <div class="turnaround-veto-view">
    <div class="page-header">
      <h1 class="page-title">垃圾股排雷查询（困境反转）</h1>
      <p class="page-subtitle">
        查看困境反转策略在第一层硬排雷中一票否决的所有标的及具体原因（ST/退市、高风险公告、审计异常、营收红线、高负债、负现金流、高商誉、存贷双高、负毛利等）
      </p>
    </div>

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
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import turnaroundApi, {
  type VetoStockItem,
  type VetoSummaryResp
} from '@/services/turnaroundApi'

const loading = ref(false)
const precomputing = ref(false)
const total = ref(0)
const items = ref<VetoStockItem[]>([])
const coverage = ref<any>({})
const latestRun = ref<any>(null)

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

onMounted(async () => {
  await loadStatusAndSummary()
  await loadList()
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
