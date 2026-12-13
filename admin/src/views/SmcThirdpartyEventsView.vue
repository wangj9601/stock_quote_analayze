<template>
  <div class="smc-events-page">
    <div class="page-head">
      <div>
        <h2 class="page-title">SMC 结构事件 · 第三方组件</h2>
        <p class="page-sub">
          现算 BOS / CHOCH，只供和自研结构事件对照。不写回事件表。
        </p>
      </div>
    </div>

    <el-alert
      v-if="statusLoaded && !statusOk"
      type="warning"
      :closable="false"
      :title="statusHint"
    />

    <el-card shadow="never" class="filter-card">
      <el-form :inline="true" size="small" class="filter-form" @submit.prevent="runQuery">
        <el-form-item label="代码" required>
          <el-input v-model="form.code" clearable placeholder="如 600519" style="width: 140px" />
        </el-form-item>
        <el-form-item label="截至日">
          <el-date-picker
            v-model="form.asof"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="默认最新行情日"
            clearable
            style="width: 150px"
          />
        </el-form-item>
        <el-form-item label="市场">
          <el-select v-model="form.market_type" style="width: 120px">
            <el-option label="A股" value="CN" />
            <el-option label="港股" value="HK" />
            <el-option label="指数" value="CN_IDX" />
            <el-option label="行业" value="CN_IND" />
            <el-option label="概念" value="CN_CON" />
          </el-select>
        </el-form-item>
        <el-form-item label="周期">
          <el-select v-model="form.period" style="width: 100px">
            <el-option label="日线" value="daily" />
            <el-option label="周线" value="weekly" />
            <el-option label="月线" value="monthly" />
          </el-select>
        </el-form-item>
        <el-form-item label="回看根数">
          <el-input-number v-model="form.lookback" :min="60" :max="400" :step="20" />
        </el-form-item>
        <el-form-item label="swing_length">
          <el-input-number v-model="form.swing_length" :min="2" :max="50" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="loading" :disabled="!statusOk" @click="runQuery">
            生成事件
          </el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <el-alert v-if="resultError" type="error" :closable="false" :title="resultError" />
    <el-alert v-if="caveat" type="info" :closable="false" :title="caveat" />
    <el-alert v-if="obError" type="warning" :closable="false" :title="`订单块计算异常：${obError}`" />

    <p v-if="metaLine" class="meta-line">{{ metaLine }}</p>

    <div v-if="hasResult" class="summary-strip">
      <div
        class="stat-pill stat-pill--total"
        :class="{ active: !activeKey }"
        @click="activeKey = ''"
      >
        <span class="stat-label">总触发</span>
        <span class="stat-val">{{ counts.total }}</span>
        <span class="stat-sub">多 {{ counts.bullish }} / 空 {{ counts.bearish }}</span>
      </div>
      <div
        v-for="cfg in eventKeyCards"
        :key="cfg.key"
        class="stat-pill"
        :class="[`stat-pill--${cfg.tone}`, { active: activeKey === cfg.key }]"
        @click="toggleKey(cfg.key)"
      >
        <span class="stat-label">{{ cfg.label }}</span>
        <span class="stat-val">{{ counts.byKey[cfg.key] || 0 }}</span>
        <span class="stat-sub">{{ cfg.sub }}</span>
      </div>
    </div>

    <el-card shadow="never" class="table-card">
      <el-table
        :data="visibleEvents"
        v-loading="loading"
        stripe
        size="small"
        style="width: 100%"
        empty-text="暂无"
        @row-click="openDetail"
      >
        <el-table-column prop="trade_date" label="交易日" width="102" fixed="left" />
        <el-table-column label="股票" width="150" fixed="left">
          <template #default>
            <div class="stock-cell">
              <strong class="mono">{{ meta.code }}</strong>
              <span class="stock-name">{{ meta.name || '--' }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="结构事件" width="195">
          <template #default="{ row }">
            <div class="event-cell">
              <el-tag size="small" :type="eventTagType(row)" effect="dark">
                {{ (row.event_type || '').toUpperCase() }} · {{ row.direction_label }}
              </el-tag>
              <span class="event-zh">{{ row.event_key_label }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="破位关键价" width="120">
          <template #default="{ row }">
            <span class="mono">{{ fmt(row.level) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="收盘 / 超幅" width="130">
          <template #default="{ row }">
            <div class="mono">
              <div>{{ fmt(row.close) }}</div>
              <div :class="excessClass(row.excess_pct)">{{ fmtExcess(row.excess_pct) }}</div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="活跃 OB" min-width="160">
          <template #default="{ row }">
            <div v-if="row.active_ob_count > 0">
              <el-tag size="small" type="info">{{ row.active_ob_count }} 个</el-tag>
              <span v-if="row.nearest_ob_low != null" class="mono ml-1 small-txt">
                {{ dirZh(row.nearest_ob_direction) }} [{{ fmt(row.nearest_ob_low) }}–{{ fmt(row.nearest_ob_high) }}]
              </span>
            </div>
            <span v-else class="muted">--</span>
          </template>
        </el-table-column>
        <el-table-column label="未补 FVG" min-width="160">
          <template #default="{ row }">
            <div v-if="row.open_fvg_count > 0">
              <el-tag size="small" type="warning">{{ row.open_fvg_count }} 个</el-tag>
              <span v-if="row.nearest_fvg_low != null" class="mono ml-1 small-txt">
                {{ dirZh(row.nearest_fvg_direction) }} [{{ fmt(row.nearest_fvg_low) }}–{{ fmt(row.nearest_fvg_high) }}]
              </span>
            </div>
            <span v-else class="muted">--</span>
          </template>
        </el-table-column>
        <el-table-column label="口径" width="75">
          <template #default>
            <el-tag size="small" :type="meta.price_adjust === 'qfq' ? 'success' : 'info'" effect="plain">
              {{ meta.price_adjust === 'qfq' ? '前复权' : '不复权' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="72" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click.stop="openDetail(row)">详情</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-drawer
      v-model="drawerVisible"
      :title="detailTitle"
      size="560px"
    >
      <div v-if="detail" class="detail-body">
        <el-descriptions :column="2" border size="small" class="mb-3">
          <el-descriptions-item label="结构事件">
            <el-tag size="small" :type="eventTagType(detail)" effect="dark">
              {{ (detail.event_type || '').toUpperCase() }} · {{ detail.event_key_label }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="方向 / 口径">
            {{ detail.direction_label }} / {{ meta.price_adjust === 'qfq' ? '前复权' : '不复权' }}
          </el-descriptions-item>
          <el-descriptions-item label="破位价位">{{ fmt(detail.level) }}</el-descriptions-item>
          <el-descriptions-item label="当日收盘 / 超幅">
            {{ fmt(detail.close) }} / {{ fmtExcess(detail.excess_pct) }}
          </el-descriptions-item>
        </el-descriptions>

        <h4 class="sec-title">订单块 OB（{{ detailObs.length }}）</h4>
        <el-table :data="detailObs" size="small" border class="mb-3" empty-text="暂无">
          <el-table-column label="方向" width="70">
            <template #default="{ row }">{{ row.direction_label }}</template>
          </el-table-column>
          <el-table-column label="区间" width="145">
            <template #default="{ row }">
              <span class="mono">{{ fmt(row.low) }} – {{ fmt(row.high) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="90">
            <template #default="{ row }">
              <el-tag size="small" :type="row.status === 'open' ? 'success' : 'info'">
                {{ row.status_label }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="trade_date" label="日期" width="98" />
        </el-table>

        <h4 class="sec-title">公允价值缺口 FVG（{{ detailFvgs.length }}）</h4>
        <el-table :data="detailFvgs" size="small" border empty-text="暂无">
          <el-table-column label="方向" width="70">
            <template #default="{ row }">{{ row.direction_label }}</template>
          </el-table-column>
          <el-table-column label="区间" width="145">
            <template #default="{ row }">
              <span class="mono">{{ fmt(row.low) }} – {{ fmt(row.high) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="90">
            <template #default="{ row }">
              <el-tag size="small" :type="row.status === 'open' ? 'warning' : 'info'">
                {{ row.status_label }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="trade_date" label="形成日" width="98" />
          <el-table-column prop="mitigated_date" label="回补日" width="98" />
        </el-table>
      </div>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import {
  smcThirdpartyService,
  type ThirdpartyEventItem,
  type ThirdpartyZoneItem,
} from '@/services/smcThirdparty.service'

const loading = ref(false)
const statusLoaded = ref(false)
const statusOk = ref(false)
const statusHint = ref('')
const resultError = ref('')
const caveat = ref('')
const obError = ref('')
const activeKey = ref('')
const events = ref<ThirdpartyEventItem[]>([])
const fvgs = ref<ThirdpartyZoneItem[]>([])
const orderBlocks = ref<ThirdpartyZoneItem[]>([])
const drawerVisible = ref(false)
const detail = ref<ThirdpartyEventItem | null>(null)

const meta = reactive({
  code: '',
  name: '',
  asof: '',
  period: '',
  bar_count: 0,
  last_close: null as number | null,
  swing_length: null as number | null,
  price_adjust: '',
})

const form = reactive({
  code: '',
  asof: '',
  market_type: 'CN',
  period: 'daily',
  lookback: 180,
  swing_length: 5,
})

const eventKeyCards = [
  { key: 'choch_bullish', label: '看涨性质转换', sub: 'CHOCH ↑', tone: 'bull' },
  { key: 'bos_bullish', label: '看涨结构延续', sub: 'BOS ↑', tone: 'bull-soft' },
  { key: 'choch_bearish', label: '看跌性质转换', sub: 'CHOCH ↓', tone: 'bear' },
  { key: 'bos_bearish', label: '看跌结构延续', sub: 'BOS ↓', tone: 'bear-soft' },
]

const hasResult = computed(() => !!meta.code && !resultError.value)

const counts = computed(() => {
  const byKey: Record<string, number> = {}
  let bullish = 0
  let bearish = 0
  for (const row of events.value) {
    byKey[row.event_key] = (byKey[row.event_key] || 0) + 1
    if (row.direction === 'bullish') bullish += 1
    else if (row.direction === 'bearish') bearish += 1
  }
  return { total: events.value.length, bullish, bearish, byKey }
})

const visibleEvents = computed(() => {
  if (!activeKey.value) return events.value
  return events.value.filter((row) => row.event_key === activeKey.value)
})

const metaLine = computed(() => {
  if (!meta.code) return ''
  const periodLabel = meta.period === 'weekly' ? '周线' : meta.period === 'monthly' ? '月线' : '日线'
  return (
    `${meta.name || ''} ${meta.code}` +
    ` · 截至 ${meta.asof || '--'}` +
    ` · ${periodLabel}` +
    ` · ${meta.bar_count || 0} 根` +
    ` · 收盘 ${fmt(meta.last_close)}` +
    ` · swing_length=${meta.swing_length ?? '--'}` +
    ` · ${meta.price_adjust === 'qfq' ? '前复权' : '不复权'}`
  )
})

const detailTitle = computed(() => {
  if (!detail.value) return 'SMC 明细'
  return `${meta.code} ${meta.name || ''} · ${detail.value.trade_date} SMC 明细`
})

const detailObs = computed(() => zonesAsOf(orderBlocks.value, detail.value, 'ob'))
const detailFvgs = computed(() => zonesAsOf(fvgs.value, detail.value, 'fvg'))

function zonesAsOf(
  zones: ThirdpartyZoneItem[],
  event: ThirdpartyEventItem | null,
  kind: 'ob' | 'fvg',
) {
  if (!event || event.index == null) return []
  const bar = event.index
  const openLabel = kind === 'ob' ? '活跃' : '未回补'
  const doneLabel = kind === 'ob' ? '已缓解' : '已回补'
  return zones
    .filter((zone) => (zone.index ?? 0) <= bar)
    .map((zone) => {
      const mit = zone.mitigated_index
      const open = mit == null || mit > bar
      return {
        ...zone,
        status: open ? 'open' : 'mitigated',
        status_label: open ? openLabel : doneLabel,
        mitigated_date: open ? '' : zone.mitigated_date || '',
      }
    })
    .reverse()
}

function fmt(v: number | null | undefined) {
  if (v == null || Number.isNaN(Number(v))) return '--'
  return Number(v).toFixed(2)
}

function fmtExcess(v: number | null | undefined) {
  if (v == null || Number.isNaN(Number(v))) return '--'
  const n = Number(v)
  return `${n > 0 ? '+' : ''}${n.toFixed(2)}%`
}

function dirZh(dir: string | null | undefined) {
  if (dir === 'bullish') return '看涨'
  if (dir === 'bearish') return '看跌'
  return dir || '--'
}

function eventTagType(row: ThirdpartyEventItem): 'danger' | 'success' | 'info' {
  return row.direction === 'bullish' ? 'danger' : 'success'
}

function excessClass(pct: number | null | undefined) {
  if (pct == null) return 'muted small-txt'
  return pct >= 0 ? 'num-up small-txt' : 'num-down small-txt'
}

function toggleKey(key: string) {
  activeKey.value = activeKey.value === key ? '' : key
}

function openDetail(row: ThirdpartyEventItem) {
  detail.value = row
  drawerVisible.value = true
}

async function loadStatus() {
  try {
    const res = await smcThirdpartyService.status()
    statusOk.value = !!res.data?.available
    statusHint.value =
      res.data?.hint ||
      res.data?.error ||
      '当前环境未安装 smartmoneyconcepts，无法生成第三方事件'
  } catch (e: any) {
    statusOk.value = false
    statusHint.value = e?.message || '无法探测第三方组件状态'
  } finally {
    statusLoaded.value = true
  }
}

async function runQuery() {
  const code = form.code.trim()
  if (!code) {
    ElMessage.warning('请填写代码')
    return
  }
  loading.value = true
  resultError.value = ''
  caveat.value = ''
  obError.value = ''
  activeKey.value = ''
  events.value = []
  fvgs.value = []
  orderBlocks.value = []
  detail.value = null
  meta.code = ''
  try {
    const res = await smcThirdpartyService.events({
      code,
      market_type: form.market_type,
      period: form.period,
      asof: form.asof || undefined,
      lookback: form.lookback,
      swing_length: form.swing_length,
    })
    const data = res.data || {}
    if (!data.ok) {
      resultError.value = data.error || data.hint || '计算失败'
      return
    }
    meta.code = data.code || code
    meta.name = data.name || ''
    meta.asof = data.asof || ''
    meta.period = data.period || form.period
    meta.bar_count = data.bar_count || 0
    meta.last_close = data.last_close ?? null
    meta.swing_length = data.swing_length ?? form.swing_length
    meta.price_adjust = data.price_adjust || ''
    events.value = [...(data.events || [])].reverse()
    fvgs.value = data.fvgs || []
    orderBlocks.value = data.order_blocks || []
    caveat.value = data.caveat || ''
    obError.value = data.ob_error || ''
  } catch (e: any) {
    resultError.value = e?.response?.data?.detail || e?.message || '请求失败'
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  loadStatus()
})
</script>

<style scoped>
.smc-events-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}
.page-title {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
}
.page-sub {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.filter-form {
  display: flex;
  flex-wrap: wrap;
  row-gap: 4px;
}
.meta-line {
  margin: 0;
  font-size: 13px;
  color: var(--el-text-color-regular);
}
.summary-strip {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 10px;
}
.stat-pill {
  border: 1px solid var(--el-border-color-light);
  border-radius: 8px;
  padding: 10px 12px;
  background: var(--el-bg-color);
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.stat-pill:hover {
  border-color: var(--el-color-primary);
}
.stat-pill.active {
  border-color: var(--el-color-primary);
  box-shadow: 0 0 0 2px var(--el-color-primary-light-8);
}
.stat-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.stat-val {
  font-size: 20px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.stat-sub {
  font-size: 11px;
  color: var(--el-text-color-placeholder);
}
.stat-pill--bull .stat-val { color: #dc2626; }
.stat-pill--bull-soft .stat-val { color: #ea580c; }
.stat-pill--bear .stat-val { color: #16a34a; }
.stat-pill--bear-soft .stat-val { color: #0d9488; }
.stock-cell {
  display: flex;
  flex-direction: column;
  line-height: 1.3;
}
.stock-name {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.event-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
}
.event-zh {
  font-size: 12px;
  color: var(--el-text-color-regular);
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-variant-numeric: tabular-nums;
}
.small-txt { font-size: 12px; }
.muted { color: var(--el-text-color-secondary); font-size: 12px; }
.ml-1 { margin-left: 4px; }
.mb-3 { margin-bottom: 12px; }
.num-up { color: #dc2626; font-weight: 600; }
.num-down { color: #16a34a; font-weight: 600; }
.sec-title {
  margin: 12px 0 8px;
  font-size: 13px;
  font-weight: 600;
}
</style>
