<script setup lang="ts">
import { computed } from 'vue'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import './strategy-mobile.css'
import {
  gmsFmt,
  gmsSignalStrength,
  mergeGmsScoreDetail,
  type GmsStockRow,
} from '@/utils/gmsScreeningFormat'
import { stockDetailUrl, stockGmsTraceUrl } from '@/utils/publicStockLinks'

const props = defineProps<{ modelValue: boolean; stock: GmsStockRow | null }>()
const emit = defineEmits<{ (e: 'update:modelValue', value: boolean): void }>()

const sd = computed<Record<string, any>>(() =>
  props.stock ? (mergeGmsScoreDetail(props.stock) as Record<string, any>) : {}
)
const code = computed(() => String(props.stock?.symbol || props.stock?.code || ''))
const name = computed(() => String(props.stock?.name || ''))
const title = computed(() => (props.stock ? `${name.value || '-'} ${code.value}`.trim() : '得分明细'))

const riskTags = computed(() => {
  if (!props.stock) return []
  const fromStock = (props.stock as Record<string, any>).risk_tags
  if (Array.isArray(fromStock) && fromStock.length) return fromStock
  return Array.isArray(sd.value.risk_tags) ? sd.value.risk_tags : []
})

const signalPct = computed(() =>
  props.stock ? `${(gmsSignalStrength(props.stock, sd.value) * 100).toFixed(1)}%` : '—'
)

const changeText = computed(() => {
  const p = props.stock?.current_change_percent
  return p == null || typeof p !== 'number' || Number.isNaN(p) ? '—' : `${p > 0 ? '+' : ''}${p.toFixed(2)}%`
})

const changeTone = computed(() => {
  const p = props.stock?.current_change_percent
  return p == null || typeof p !== 'number' ? '' : p > 0 ? 'm-tone-rise' : p < 0 ? 'm-tone-fall' : ''
})

const fmtScore = (v: unknown) => (v != null && !Number.isNaN(Number(v)) ? Number(v).toFixed(1) : '--')

const accRows = computed(() => {
  const s = sd.value
  return [
    { dim: '时间耗散 F/Z', score: fmtScore(s.score_acc_fz), judge: String(s.acc_fz_judge || '—') },
    { dim: '引力粘合 |Δ/d|', score: fmtScore(s.score_acc_balance), judge: String(s.acc_balance_judge || '—') },
    { dim: '成交量缩 m₂₀/m', score: fmtScore(s.score_acc_volume), judge: String(s.acc_volume_judge || '—') },
    { dim: '均值收敛态小计', score: fmtScore(s.score_accumulation), judge: `判定: ${String(s.accumulation_grade || '—')}`, isTotal: true },
  ]
})

const momRows = computed(() => {
  const s = sd.value
  return [
    { dim: '盈亏反转 Δ/d₁', score: fmtScore(s.score_mom_ratio_d1), judge: String(s.mom_ratio_d1_judge || '—') },
    { dim: '推力支撑 d₂₀-d', score: fmtScore(s.score_mom_deviation), judge: String(s.mom_deviation_judge || '—') },
    { dim: '攻击强度 m₂₀/m', score: fmtScore(s.score_mom_volume), judge: String(s.mom_volume_judge || '—') },
    { dim: '动量溢出态小计', score: fmtScore(s.score_momentum), judge: `判定: ${String(s.momentum_grade || '—')}`, isTotal: true },
  ]
})

const indicatorRows = computed(() => {
  const s = sd.value
  const d = s.d != null ? s.d : props.stock?.d_ma20
  const deltaOverD = s.delta != null && d != null && Number(d) !== 0 ? gmsFmt(Number(s.delta) / Number(d), 'pct') : '--'
  return [
    { label: 'd₁ (首日收盘)', val: gmsFmt(s.d1, 'price') },
    { label: 'd₂₀ (末日收盘)', val: gmsFmt(s.d20, 'price') },
    { label: 'd (20日均价)', val: gmsFmt(d, 'price') },
    { label: 'Δ (d₂₀ - d₁)', val: gmsFmt(s.delta, 'num') },
    { label: 'Δ/d', val: deltaOverD },
    { label: 'Δ/d₂₀ (宏观/收盘)', val: gmsFmt(s.ratio_d20, 'pct') },
    { label: 'Δ/d₁ (突变率)', val: gmsFmt(s.ratio_d1, 'pct') },
    { label: 'Δ₂₀/d (均线乖离)', val: gmsFmt(s.ratio_d, 'pct') },
    { label: 'Z / F (涨/跌天)', val: `${gmsFmt(s.rising_days, 'int')} / ${gmsFmt(s.falling_days, 'int')}` },
    { label: 'F/Z (数方比)', val: gmsFmt(s.fz_ratio, 'ratio') },
    { label: '量比 (m₂₀/m)', val: gmsFmt(s.volume_ratio, 'ratio') },
    { label: 'm (20日均量)', val: gmsFmt(s.avg_volume_20d, 'vol') },
    { label: 'm₂₀ (当日成交量)', val: gmsFmt(s.current_volume, 'vol') },
    { label: 'd₂₀ - d (偏离)', val: gmsFmt(s.instant_deviation, 'num') },
  ]
})
</script>

<template>
  <MobileBottomSheet :model-value="modelValue" :title="title" @update:model-value="emit('update:modelValue', $event)">
    <div v-if="stock" class="m-gms-detail">
      <div class="m-gms-summary-grid">
        <div class="m-gms-kv">
          <span class="m-muted">当前价格</span>
          <strong class="m-num">{{ stock.current_price != null ? Number(stock.current_price).toFixed(2) : '—' }}</strong>
        </div>
        <div class="m-gms-kv">
          <span class="m-muted">涨跌幅</span>
          <strong class="m-num" :class="changeTone">{{ changeText }}</strong>
        </div>
        <div class="m-gms-kv">
          <span class="m-muted">信号强度</span>
          <strong class="m-num m-tone-brand">{{ signalPct }}</strong>
        </div>
        <div class="m-gms-kv">
          <span class="m-muted">买点类型</span>
          <strong>{{ stock.buy_type || '—' }}</strong>
        </div>
      </div>

      <div v-if="riskTags.length" class="m-gms-section">
        <div class="m-gms-sec-title">风险提示</div>
        <div class="m-gms-tags">
          <el-tag
            v-for="t in riskTags"
            :key="t.id"
            :type="t.level === 'danger' ? 'danger' : t.level === 'warn' ? 'warning' : 'info'"
            size="small"
          >
            {{ t.label || t.id }}{{ t.reason ? ` · ${t.reason}` : '' }}
          </el-tag>
        </div>
      </div>

      <div class="m-gms-section">
        <div class="m-gms-sec-title">【均值收敛态】得分明细</div>
        <div class="m-gms-score-list">
          <div v-for="r in accRows" :key="r.dim" class="m-gms-score-row" :class="{ 'is-total': r.isTotal }">
            <span>{{ r.dim }}</span>
            <span class="m-gms-judge">{{ r.judge }}</span>
            <span class="m-gms-pts m-num">{{ r.score }}</span>
          </div>
        </div>
      </div>

      <div class="m-gms-section">
        <div class="m-gms-sec-title">【动量溢出态】得分明细</div>
        <div class="m-gms-score-list">
          <div v-for="r in momRows" :key="r.dim" class="m-gms-score-row" :class="{ 'is-total': r.isTotal }">
            <span>{{ r.dim }}</span>
            <span class="m-gms-judge">{{ r.judge }}</span>
            <span class="m-gms-pts m-num">{{ r.score }}</span>
          </div>
        </div>
        <p class="m-gms-note">
          综合总分 = max(均值收敛态, 动量溢出态) = <strong class="m-num">{{ fmtScore(sd.score_total) }}</strong>
        </p>
      </div>

      <div class="m-gms-section">
        <div class="m-gms-sec-title">计算指标细项</div>
        <dl class="m-strat-dl m-gms-dl">
          <template v-for="item in indicatorRows" :key="item.label">
            <dt>{{ item.label }}</dt>
            <dd class="m-num">{{ item.val }}</dd>
          </template>
        </dl>
      </div>
    </div>

    <template #footer>
      <div v-if="stock" class="m-strat-sheet-footer">
        <a class="m-btn m-strat-link" :href="stockDetailUrl(code, name)" target="_blank" rel="noopener">个股详情</a>
        <a class="m-btn m-btn--primary m-strat-link" :href="stockGmsTraceUrl(code, name)" target="_blank" rel="noopener">GMS 信号历史</a>
      </div>
    </template>
  </MobileBottomSheet>
</template>

<style scoped>
.m-gms-detail { display: flex; flex-direction: column; gap: 14px; }
.m-gms-summary-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.m-gms-kv { display: flex; flex-direction: column; gap: 2px; padding: 8px 10px; border-radius: var(--m-radius-sm); background: var(--m-surface-2); font-size: 12px; }
.m-gms-kv strong { font-size: 15px; color: var(--m-ink); }
.m-gms-section { display: flex; flex-direction: column; gap: 6px; }
.m-gms-sec-title { font-size: 13px; font-weight: 600; color: var(--m-ink); }
.m-gms-tags { display: flex; flex-wrap: wrap; gap: 6px; }
.m-gms-score-list { border: 1px solid var(--m-border); border-radius: var(--m-radius-sm); overflow: hidden; }
.m-gms-score-row { display: grid; grid-template-columns: 1.2fr 1fr auto; align-items: center; gap: 8px; padding: 8px 10px; font-size: 13px; border-bottom: 1px solid var(--m-divider); }
.m-gms-score-row:last-child { border-bottom: none; }
.m-gms-score-row.is-total { background: var(--m-surface-2); font-weight: 600; }
.m-gms-judge { font-size: 12px; color: var(--m-muted); text-align: right; }
.m-gms-pts { min-width: 40px; text-align: right; font-weight: 600; color: var(--m-brand); }
.m-gms-note { margin: 0; font-size: 12px; color: var(--m-muted); }
.m-gms-dl { grid-template-columns: 130px 1fr; font-size: 13px; }
</style>
