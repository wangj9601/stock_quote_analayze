<template>
  <div class="tp-page">
    <header class="tp-head">
      <h2>SMC 扫荡池 · 第三方组件</h2>
      <p>
        调用可选依赖 <code>smartmoneyconcepts.liquidity</code> 现算等高/等低池与扫单索引，仅供对照。
        不写回自研扫单表，也不替代生产扫荡池口径。
      </p>
    </header>

    <el-alert
      v-if="statusLoaded && !statusOk"
      type="warning"
      :closable="false"
      class="mb"
      :title="statusHint"
    />

    <el-form :inline="true" class="tp-form" @submit.prevent="runQuery">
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
      <el-form-item label="range%">
        <el-input-number
          v-model="form.range_percent"
          :min="0.001"
          :max="0.1"
          :step="0.005"
          :precision="3"
        />
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :loading="loading" :disabled="!statusOk" @click="runQuery">
          生成扫荡池
        </el-button>
      </el-form-item>
    </el-form>

    <el-alert v-if="resultError" type="error" :closable="false" class="mb" :title="resultError" />
    <el-alert v-if="caveat" type="info" :closable="false" class="mb" :title="caveat" />

    <p class="tp-sum" v-if="metaLine">{{ metaLine }}</p>
    <p class="tp-sum" v-if="summaryLine">{{ summaryLine }}</p>

    <h3 class="tp-sec">扫荡池</h3>
    <el-table :data="pools" v-loading="loading" size="small" border empty-text="暂无">
      <el-table-column prop="formed_date" label="形成日" width="110" />
      <el-table-column prop="side_label" label="一侧" width="110" />
      <el-table-column prop="kind_label" label="类型" width="90" />
      <el-table-column label="价位" width="100">
        <template #default="{ row }">{{ fmt(row.price) }}</template>
      </el-table-column>
      <el-table-column prop="end_date" label="结束日" width="110" />
      <el-table-column prop="status_label" label="状态" width="80" />
      <el-table-column prop="swept_date" label="扫单日" width="110" />
    </el-table>

    <h3 class="tp-sec">扫单事件（由 Swept 推导）</h3>
    <el-table :data="sweeps" size="small" border empty-text="暂无">
      <el-table-column prop="trade_date" label="扫单日" width="110" />
      <el-table-column prop="direction_label" label="扫单" width="100" />
      <el-table-column label="被扫价位" min-width="160">
        <template #default="{ row }">
          {{ row.pool_kind === 'equal_highs' ? '等高' : '等低' }} {{ fmt(row.pool_price) }}
          <span class="muted">（{{ row.pool_date || '--' }}）</span>
        </template>
      </el-table-column>
      <el-table-column label="收盘" width="100">
        <template #default="{ row }">{{ fmt(row.close) }}</template>
      </el-table-column>
    </el-table>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import {
  smcThirdpartyService,
  type ThirdpartyPoolItem,
  type ThirdpartySweepItem,
} from '@/services/smcThirdparty.service'

const loading = ref(false)
const statusLoaded = ref(false)
const statusOk = ref(false)
const statusHint = ref('')
const resultError = ref('')
const caveat = ref('')
const meta = ref<Record<string, any>>({})
const pools = ref<ThirdpartyPoolItem[]>([])
const sweeps = ref<ThirdpartySweepItem[]>([])
const summary = ref<Record<string, number> | null>(null)

const form = reactive({
  code: '',
  asof: '',
  market_type: 'CN',
  period: 'daily',
  lookback: 180,
  swing_length: 5,
  range_percent: 0.01,
})

const metaLine = computed(() => {
  if (!meta.value.code) return ''
  return (
    `${meta.value.name || ''} ${meta.value.code}` +
    ` · 截至 ${meta.value.asof || '--'}` +
    ` · ${meta.value.period || 'daily'}` +
    ` · ${meta.value.bar_count || 0} 根` +
    ` · 收盘 ${fmt(meta.value.last_close)}` +
    ` · swing_length=${meta.value.swing_length ?? '--'}` +
    ` · range%=${meta.value.range_percent ?? '--'}` +
    ` · ${meta.value.price_adjust === 'qfq' ? '前复权' : '不复权'}`
  )
})

const summaryLine = computed(() => {
  if (!summary.value) return ''
  const s = summary.value
  return `池 ${s.pools ?? 0} · 未扫 ${s.open ?? 0} · 已扫 ${s.swept ?? 0} · 扫单 ${s.sweeps ?? 0}`
})

function fmt(v: number | null | undefined) {
  if (v == null || Number.isNaN(Number(v))) return '--'
  return Number(v).toFixed(2)
}

async function loadStatus() {
  try {
    const res = await smcThirdpartyService.status()
    statusOk.value = !!res.data?.available
    statusHint.value =
      res.data?.hint ||
      res.data?.error ||
      '当前环境未安装 smartmoneyconcepts，无法生成第三方扫荡池'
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
  pools.value = []
  sweeps.value = []
  summary.value = null
  meta.value = {}
  try {
    const res = await smcThirdpartyService.liquidity({
      code,
      market_type: form.market_type,
      period: form.period,
      asof: form.asof || undefined,
      lookback: form.lookback,
      swing_length: form.swing_length,
      range_percent: form.range_percent,
    })
    const data = res.data || {}
    if (!data.ok) {
      resultError.value = data.error || data.hint || '计算失败'
      return
    }
    meta.value = data
    pools.value = [...(data.pools || [])].reverse()
    sweeps.value = [...(data.sweeps || [])].reverse()
    summary.value = data.summary || null
    caveat.value = data.caveat || ''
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
.tp-page { padding: 8px 4px 24px; }
.tp-head h2 { margin: 0 0 6px; font-size: 20px; }
.tp-head p { margin: 0 0 14px; color: #64748b; font-size: 13px; line-height: 1.5; max-width: 56em; }
.tp-form { margin-bottom: 10px; }
.tp-sum { margin: 0 0 8px; font-size: 13px; color: #334155; }
.tp-sec { margin: 16px 0 8px; font-size: 15px; }
.mb { margin-bottom: 10px; }
.muted { color: #94a3b8; }
code { font-size: 12px; }
</style>
