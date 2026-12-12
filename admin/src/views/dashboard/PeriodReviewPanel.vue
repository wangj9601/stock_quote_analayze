<template>
  <div class="daily-review-panel" v-loading="loading">
    <div class="dr-toolbar">
      <el-date-picker v-model="anchor" type="date" value-format="YYYY-MM-DD" placeholder="区间内日期" size="small" />
      <el-button size="small" @click="load">加载</el-button>
      <el-button size="small" type="primary" @click="compute">重算</el-button>
      <el-button size="small" type="success" @click="save">保存观点/建议</el-button>
      <el-button size="small" @click="exportFile('md')">导出 MD</el-button>
      <el-button size="small" type="warning" @click="exportFile('pdf')">导出 PDF</el-button>
      <span class="dr-status">{{ status }}</span>
    </div>
    <p class="dr-desc">{{ hint }}</p>
    <template v-if="data">
      <el-card shadow="never" class="dr-block">
        <template #header>大盘</template>
        <p>{{ data.note }}</p>
        <p>日均成交 {{ fmt(data.vol_avg) }} 万亿，上一期日均 {{ fmt(data.prev_vol_avg) }} 万亿。</p>
        <el-table :data="data.indexes || []" size="small" border empty-text="暂无">
          <el-table-column prop="name" label="指数" />
          <el-table-column label="期初收盘"><template #default="{ row }">{{ fmt(row.start_close) }}</template></el-table-column>
          <el-table-column label="期末收盘"><template #default="{ row }">{{ fmt(row.end_close) }}</template></el-table-column>
          <el-table-column label="区间涨跌%"><template #default="{ row }"><span :class="tone(row.period_pct)">{{ fmt(row.period_pct) }}</span></template></el-table-column>
        </el-table>
      </el-card>
      <el-card shadow="never" class="dr-block">
        <template #header>宽广度 / 阿姆士</template>
        <template v-if="breadthSeries.length">
          <p v-if="data.breadth?.gap_note">{{ data.breadth.gap_note }}</p>
          <p>
            日均上涨占比 {{ pctRatio(data.breadth?.avg_up_ratio) }}，普涨 {{ data.breadth?.broad_up_days || 0 }} 天、分歧
            {{ data.breadth?.mixed_days || 0 }} 天、普跌 {{ data.breadth?.broad_down_days || 0 }} 天。日均跌停
            {{ fmt(data.breadth?.avg_limit_down) }} 家。
          </p>
          <p>
            日均涨额占比 {{ pctRatio(data.breadth?.avg_up_amount_ratio) }}，日均额价差
            {{ spreadPp(data.breadth?.avg_amount_spread) }} 个百分点。指数型反弹
            {{ data.breadth?.index_rebound_days || 0 }} 天。
          </p>
          <p>
            阿姆士(TRIN，成交额口径) 日均 {{ fmt(data.breadth?.avg_trin) }}{{ perCapitaText(data.breadth?.avg_trin) }}，小于1共
            {{ data.breadth?.trin_lt1_days || 0 }} 天，大于1共 {{ data.breadth?.trin_gt1_days || 0 }} 天，等于1共
            {{ data.breadth?.trin_eq1_days || 0 }} 天。区间合成 TRIN {{ fmt(data.breadth?.period_trin) }}。
          </p>
          <p>
            期初 {{ data.breadth?.start?.trade_date || '—' }} 上涨占比 {{ pctRatio(data.breadth?.start?.up_ratio) }}、TRIN
            {{ fmt(data.breadth?.start?.trin) }} → 期末 {{ data.breadth?.end?.trade_date || '—' }} 上涨占比
            {{ pctRatio(data.breadth?.end?.up_ratio) }}、TRIN {{ fmt(data.breadth?.end?.trin) }}。
          </p>
          <p class="dr-desc">成交额口径。上涨股人均成交额约为下跌股的 1/TRIN 倍，不单独当成多空。区间合成 TRIN 按各日涨跌家数与成交额加总。额价差按每日先算再平均。上涨家数不少于下跌家数的 1.5 倍记普涨，反之为普跌，其余为分歧。</p>
          <el-table :data="breadthSeries" size="small" border empty-text="暂无">
            <el-table-column prop="trade_date" label="日期" />
            <el-table-column label="上涨"><template #default="{ row }">{{ intText(row.up_count) }}</template></el-table-column>
            <el-table-column label="下跌"><template #default="{ row }">{{ intText(row.down_count) }}</template></el-table-column>
            <el-table-column label="上涨占比"><template #default="{ row }">{{ pctRatio(row.up_ratio) }}</template></el-table-column>
            <el-table-column label="涨额占比"><template #default="{ row }">{{ pctRatio(row.up_amount_ratio) }}</template></el-table-column>
            <el-table-column label="额价差"><template #default="{ row }">{{ spreadPp(row.amount_spread) }}</template></el-table-column>
            <el-table-column label="TRIN"><template #default="{ row }">{{ fmt(row.trin) }}</template></el-table-column>
            <el-table-column prop="breadth_label" label="结构" />
          </el-table>
        </template>
        <p v-else>区间内暂无宽广度 / 阿姆士数据。请先完成日复盘，再重算本区间。</p>
      </el-card>
      <el-card shadow="never" class="dr-block">
        <template #header>恐惧贪婪指数</template>
        <template v-if="data.fgi?.available">
          <p>
            日均 {{ fmt(data.fgi.avg_score) }}（{{ fmt(data.fgi.min_score) }}–{{ fmt(data.fgi.max_score) }}）；
            极恐 {{ data.fgi.extreme_fear_days || 0 }} 天、恐慌 {{ data.fgi.fear_days || 0 }} 天、
            贪婪 {{ data.fgi.greed_days || 0 }} 天、极贪 {{ data.fgi.extreme_greed_days || 0 }} 天。
          </p>
          <p class="dr-desc">{{ data.fgi.disclaimer || '' }}</p>
          <el-table :data="data.fgi.series || []" size="small" border empty-text="暂无">
            <el-table-column prop="trade_date" label="日期" />
            <el-table-column label="指数"><template #default="{ row }">{{ fmt(row.score) }}</template></el-table-column>
            <el-table-column prop="label" label="档位" />
          </el-table>
        </template>
        <p v-else>{{ data.fgi?.note || '区间内暂无恐惧贪婪指数。请先重算日复盘。' }}</p>
      </el-card>
      <el-card shadow="never" class="dr-block">
        <template #header>板块拥挤度</template>
        <template v-if="data.crowding?.available">
          <p>
            高拥挤交易日 {{ data.crowding.high_crowding_days || 0 }}/{{ data.crowding.covered_days || 0 }}
            （阈值 ≥{{ data.crowding.threshold ?? 80 }}）。
          </p>
          <p class="dr-desc">{{ data.crowding.disclaimer || '' }}</p>
          <el-table :data="data.crowding.boards || []" size="small" border empty-text="暂无">
            <el-table-column prop="board_name" label="板块" />
            <el-table-column label="高拥挤天数"><template #default="{ row }">{{ row.high_days || 0 }}</template></el-table-column>
            <el-table-column label="上榜天数"><template #default="{ row }">{{ row.appear_days || 0 }}</template></el-table-column>
            <el-table-column label="日均拥挤度"><template #default="{ row }">{{ fmt(row.avg_crowding) }}</template></el-table-column>
            <el-table-column label="期末拥挤度"><template #default="{ row }">{{ fmt(row.last_crowding) }}</template></el-table-column>
          </el-table>
        </template>
        <p v-else>{{ data.crowding?.note || '区间内暂无板块拥挤度。请先重算日复盘。' }}</p>
      </el-card>
      <el-card shadow="never" class="dr-block">
        <template #header>趋势路径</template>
        <p>高度 {{ deltaText(data.delta?.height, '板', 0) }}；连板 {{ deltaText(data.delta?.cb_count, '家', 0) }}</p>
        <el-table :data="data.path || []" size="small" border empty-text="暂无">
          <el-table-column prop="trade_date" label="日期" />
          <el-table-column label="高度"><template #default="{ row }">{{ intText(row.height) }}</template></el-table-column>
          <el-table-column label="连板"><template #default="{ row }">{{ intText(row.cb_count) }}</template></el-table-column>
          <el-table-column prop="season" label="季节" />
          <el-table-column label="成交(万亿)"><template #default="{ row }">{{ fmt(row.vol_trillion) }}</template></el-table-column>
          <el-table-column prop="tape_label" label="盘面" />
        </el-table>
      </el-card>
      <el-card shadow="never" class="dr-block">
        <template #header>硬门槛达标天数</template>
        <el-table :data="data.gates || []" size="small" border empty-text="暂无">
          <el-table-column prop="name" label="门槛" />
          <el-table-column prop="standard" label="标准" />
          <el-table-column label="达标天数"><template #default="{ row }">{{ row.passed_days || 0 }}/{{ row.total_days || 0 }}</template></el-table-column>
        </el-table>
      </el-card>
      <el-card shadow="never" class="dr-block">
        <template #header>主线持续性</template>
        <el-table :data="data.mainlines || []" size="small" border empty-text="暂无">
          <el-table-column prop="board_name" label="概念" />
          <el-table-column prop="hit_days" label="上榜天数" />
          <el-table-column prop="tier_label" label="期末定性" />
          <el-table-column label="持续"><template #default="{ row }">{{ row.persistent ? '是' : '否' }}</template></el-table-column>
        </el-table>
        <p>{{ data.industry_confirm?.summary }}</p>
        <p>情绪 {{ (data.seasons || []).join(' → ') || '—' }}，切换 {{ data.season_switches || 0 }} 次，期末 {{ data.end_season || '—' }}。</p>
      </el-card>
      <el-card shadow="never" class="dr-block">
        <template #header>启动观察（区间）</template>
        <p>低迷后拐头：汇总每日启动/观察/不确认天数。周持续：启动≥2 或启动+观察≥3；月持续：启动≥3 或启动+观察占比≥30%。</p>
        <p>{{ data.startup?.summary || '暂无板块启动观察汇总。' }}</p>
        <p v-if="data.startup?.gap_note">{{ data.startup.gap_note }}</p>
        <h4>行业</h4>
        <el-table
          :data="data.startup?.industry?.rows || []"
          size="small"
          border
          empty-text="暂无"
          :row-class-name="periodStartupRowClass"
        >
          <el-table-column prop="board_name" label="板块" />
          <el-table-column prop="startup_days" label="启动天数" />
          <el-table-column prop="watch_days" label="观察天数" />
          <el-table-column prop="hollow_days" label="不确认" />
          <el-table-column label="期末判断">
            <template #default="{ row }">
              <span :class="{ 'dr-stance-startup': isStartupStance(row.last_stance) }">{{ row.last_stance || '—' }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="last_signal_label" label="信号" />
          <el-table-column label="持续改善"><template #default="{ row }">{{ row.persistent ? '是' : '否' }}</template></el-table-column>
        </el-table>
        <h4>概念</h4>
        <el-table
          :data="data.startup?.concept?.rows || []"
          size="small"
          border
          empty-text="暂无"
          :row-class-name="periodStartupRowClass"
        >
          <el-table-column prop="board_name" label="板块" />
          <el-table-column prop="startup_days" label="启动天数" />
          <el-table-column prop="watch_days" label="观察天数" />
          <el-table-column prop="hollow_days" label="不确认" />
          <el-table-column label="期末判断">
            <template #default="{ row }">
              <span :class="{ 'dr-stance-startup': isStartupStance(row.last_stance) }">{{ row.last_stance || '—' }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="last_signal_label" label="信号" />
          <el-table-column label="持续改善"><template #default="{ row }">{{ row.persistent ? '是' : '否' }}</template></el-table-column>
        </el-table>
      </el-card>
      <el-card shadow="never" class="dr-block">
        <template #header>启动观察（个股·区间）</template>
        <p>启动须 SMC 结构确认；涨停/连板不计入启动。区间汇总不等于买卖点。</p>
        <p>{{ data.stock_startup?.summary || '暂无个股启动观察汇总。' }}</p>
        <p v-if="data.stock_startup?.disclaimer">{{ data.stock_startup.disclaimer }}</p>
        <el-table
          :data="data.stock_startup?.rows || []"
          size="small"
          border
          empty-text="暂无"
          :row-class-name="periodStartupRowClass"
        >
          <el-table-column label="个股"><template #default="{ row }"><a :href="link(row)" target="_blank">{{ row.name }} {{ row.code }}</a></template></el-table-column>
          <el-table-column prop="startup_days" label="启动天数" />
          <el-table-column prop="watch_days" label="观察天数" />
          <el-table-column prop="hollow_days" label="不确认" />
          <el-table-column label="期末判断">
            <template #default="{ row }">
              <span :class="{ 'dr-stance-startup': isStartupStance(row.last_stance) }">{{ row.last_stance || '—' }}</span>
            </template>
          </el-table-column>
          <el-table-column label="行业"><template #default="{ row }">{{ industryText(row.board_name) }}</template></el-table-column>
          <el-table-column prop="last_signal_label" label="板信号" />
          <el-table-column label="持续改善"><template #default="{ row }">{{ row.persistent ? '是' : '否' }}</template></el-table-column>
        </el-table>
      </el-card>
      <el-card shadow="never" class="dr-block">
        <template #header>{{ nxt }}个股</template>
        <p>{{ data.picks?.disclaimer }}</p>
        <p>{{ data.picks?.note }}</p>
        <h4>不追</h4>
        <el-table :data="data.picks?.no_chase || []" size="small" border empty-text="暂无">
          <el-table-column label="个股"><template #default="{ row }"><a :href="link(row)" target="_blank">{{ row.name }} {{ row.code }}</a></template></el-table-column>
          <el-table-column label="连板"><template #default="{ row }">{{ intText(row.board_count) }}</template></el-table-column>
          <el-table-column label="立场" prop="stance" />
          <el-table-column label="区间涨跌%"><template #default="{ row }"><span :class="tone(row.period_pct)">{{ fmt(row.period_pct) }}</span></template></el-table-column>
        </el-table>
        <h4>可跟踪</h4>
        <el-table :data="data.picks?.track || []" size="small" border empty-text="暂无">
          <el-table-column label="个股"><template #default="{ row }"><a :href="link(row)" target="_blank">{{ row.name }} {{ row.code }}</a></template></el-table-column>
          <el-table-column prop="concept" label="概念" min-width="100" />
          <el-table-column label="行业"><template #default="{ row }">{{ industryText(row.industry) }}</template></el-table-column>
          <el-table-column prop="stance" label="立场" />
          <el-table-column label="区间涨跌%"><template #default="{ row }"><span :class="tone(row.period_pct)">{{ fmt(row.period_pct) }}</span></template></el-table-column>
          <el-table-column prop="trigger" label="触发" min-width="180" />
        </el-table>
        <h4>支线只观察</h4>
        <el-table :data="data.picks?.sideline || []" size="small" border empty-text="暂无">
          <el-table-column label="个股"><template #default="{ row }"><a :href="link(row)" target="_blank">{{ row.name }} {{ row.code }}</a></template></el-table-column>
          <el-table-column label="行业"><template #default="{ row }">{{ industryText(row.industry) }}</template></el-table-column>
          <el-table-column label="区间涨跌%"><template #default="{ row }"><span :class="tone(row.period_pct)">{{ fmt(row.period_pct) }}</span></template></el-table-column>
          <el-table-column prop="stance" label="立场" />
        </el-table>
        <h4>回避</h4>
        <el-table :data="data.picks?.avoid || []" size="small" border empty-text="暂无">
          <el-table-column label="个股"><template #default="{ row }"><a :href="link(row)" target="_blank">{{ row.name }} {{ row.code }}</a></template></el-table-column>
          <el-table-column prop="reason" label="原因" />
        </el-table>
      </el-card>
      <el-card shadow="never" class="dr-block">
        <template #header>观点与建议</template>
        <el-input v-model="viewpoint" type="textarea" :rows="4" />
        <el-input v-model="advice" type="textarea" :rows="4" style="margin-top: 8px" />
      </el-card>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import {
  computePeriodReview,
  exportPeriodReview,
  getPeriodReview,
  savePeriodReviewText,
} from '@/services/marketReview.service'
import { stockDetailUrl } from '@/utils/publicStockLinks'

const props = defineProps<{ periodType: 'week' | 'month' }>()
const nxt = computed(() => (props.periodType === 'month' ? '下月' : '下周'))
const hint = computed(() =>
  props.periodType === 'month'
    ? '按自然月汇总已有每日复盘。个股是下月计划，不是按月末收盘价买入。'
    : '按自然周汇总已有每日复盘。个股是下周计划，不是把每日明日名单拼在一起。'
)

const anchor = ref(yesterday())
const loading = ref(false)
const status = ref('')
const data = ref<any>(null)
const breadthSeries = computed(() => data.value?.breadth?.series || [])
const viewpoint = ref('')
const advice = ref('')

function yesterday() {
  const d = new Date()
  d.setDate(d.getDate() - 1)
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${d.getFullYear()}-${m}-${day}`
}

function industryText(v: any) {
  const s = String(v ?? '').trim()
  if (!s || ['nan', 'none', 'null', '-', '--', 'nat'].includes(s.toLowerCase())) return '—'
  return s
}

function pctRatio(v: any) {
  if (v == null || v === '') return '—'
  const n = Number(v)
  return Number.isFinite(n) ? `${(n * 100).toFixed(1)}%` : String(v)
}

function spreadPp(v: any) {
  if (v == null || v === '') return '—'
  const n = Number(v)
  if (!Number.isFinite(n)) return '—'
  const pp = n * 100
  const text = pp.toFixed(1)
  return pp > 0 ? `+${text}` : text
}

function perCapitaText(trin: any) {
  const n = Number(trin)
  if (!Number.isFinite(n) || n <= 0) return ''
  return `，上涨股人均成交额约为下跌股的 ${(1 / n).toFixed(1)} 倍`
}

function fmt(v: any) {
  if (v == null || v === '') return '—'
  const n = Number(v)
  return Number.isFinite(n) ? n.toFixed(2) : String(v)
}

function intText(v: any) {
  if (v == null || v === '') return '—'
  const n = Number(v)
  return Number.isFinite(n) ? String(Math.round(n)) : String(v)
}

function tone(v: any) {
  const n = Number(v)
  if (!Number.isFinite(n) || n === 0) return ''
  return n > 0 ? 'dr-up' : 'dr-down'
}

function isStartupStance(stance: any): boolean {
  return String(stance || '').trim() === '启动'
}

function periodStartupRowClass({ row }: { row: any }): string {
  return isStartupStance(row?.last_stance) ? 'dr-row-startup' : ''
}

function deltaText(pair: any, unit = '', digits = 2) {
  if (!pair || (pair.from == null && pair.to == null)) return '—'
  const show = (v: any) => {
    if (v == null || v === '') return '—'
    const n = Number(v)
    if (!Number.isFinite(n)) return String(v)
    return digits === 0 ? String(Math.round(n)) : n.toFixed(digits)
  }
  if (pair.from == null || pair.to == null) return `${show(pair.from)} → ${show(pair.to)}`
  const diff = Number(pair.to) - Number(pair.from)
  const sign = diff > 0 ? '+' : ''
  return `${show(pair.from)} → ${show(pair.to)}（${sign}${show(diff)}${unit}）`
}

function link(row: any) {
  return stockDetailUrl(row.code, row.name)
}

function apply(payload: any) {
  data.value = payload || null
  viewpoint.value = payload?.viewpoint_md || ''
  advice.value = payload?.advice_md || ''
}

async function load() {
  if (!anchor.value) return
  loading.value = true
  try {
    const res = await getPeriodReview(props.periodType, anchor.value)
    if (!res.success) {
      data.value = null
      status.value = res.message || '暂无快照'
      return
    }
    apply(res.data)
    status.value = `已加载 ${res.data?.period_key || ''}`
  } catch (e: any) {
    ElMessage.error(e?.message || '加载失败')
  } finally {
    loading.value = false
  }
}

async function compute() {
  if (!anchor.value) return
  loading.value = true
  status.value = '正在汇总…'
  try {
    const res = await computePeriodReview(props.periodType, anchor.value)
    if (!res.success) {
      ElMessage.error(res.message || '重算失败')
      status.value = res.message || '重算失败'
      return
    }
    apply(res.data)
    status.value = `已重算 ${res.data?.period_key || ''}`
  } catch (e: any) {
    ElMessage.error(e?.message || '重算失败')
  } finally {
    loading.value = false
  }
}

async function save() {
  if (!anchor.value) return
  loading.value = true
  try {
    const res = await savePeriodReviewText(props.periodType, anchor.value, {
      viewpoint_md: viewpoint.value,
      advice_md: advice.value,
    })
    if (!res.success) {
      ElMessage.error(res.message || '保存失败')
      return
    }
    apply(res.data)
    ElMessage.success('已保存')
    status.value = '观点/建议已保存'
  } catch (e: any) {
    ElMessage.error(e?.message || '保存失败')
  } finally {
    loading.value = false
  }
}

async function exportFile(ext: 'md' | 'pdf') {
  if (!anchor.value) return
  loading.value = true
  try {
    const res = await exportPeriodReview(props.periodType, anchor.value, ext)
    if (!res.ok) {
      ElMessage.error(res.message || '导出失败')
      return
    }
    status.value = res.filename || '已下载'
  } catch (e: any) {
    ElMessage.error(e?.message || '导出失败')
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.daily-review-panel { display: flex; flex-direction: column; gap: 12px; }
.dr-toolbar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.dr-status, .dr-desc { color: #64748b; font-size: 13px; }
.dr-block { margin-top: 4px; }
.dr-up { color: #dc2626; font-weight: 600; }
.dr-down { color: #16a34a; font-weight: 600; }
.dr-stance-startup { color: #c2410c; font-weight: 700; }
:deep(.dr-row-startup > td) { background: #fff7ed !important; }
:deep(.el-table__body tr.dr-row-startup:hover > td) { background: #ffedd5 !important; }
</style>
