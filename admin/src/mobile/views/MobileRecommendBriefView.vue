<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { apiService } from '@/services/api'
import { stockDetailUrl } from '@/utils/publicStockLinks'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import MobileCardList from '@/mobile/components/MobileCardList.vue'
import MobileStatStrip, { type MobileStatItem } from '@/mobile/components/MobileStatStrip.vue'

const PREFIX = '/recommend'

const horizon = ref('daily')
const asofDate = ref('')
const asofDates = ref<string[]>([])
const brief = ref<any>(null)
const loading = ref(false)
const briefError = ref('')
const datesError = ref('')
const touchRate = ref<number | null>(null)
const touchLoading = ref(false)

const rerunVisible = ref(false)
const rerunning = ref(false)
const rerunForm = reactive({
  asof_date: '' as string,
  late_run: false,
  force_weekly: false,
  force_monthly: false,
})

const exportVisible = ref(false)
const exporting = ref(false)

const detailVisible = ref(false)
const detailRow = ref<any>(null)

const items = computed<any[]>(() => (brief.value?.items as any[]) || [])
const execCount = computed(() => items.value.filter((x) => x.action === 'buy').length)
const watchCount = computed(() => items.value.filter((x) => x.action !== 'buy').length)
const regimeText = computed(() => {
  const r = brief.value?.summary?.regime
  if (r && typeof r === 'object') return r.regime || '-'
  return r || brief.value?.kpi?.regime || '-'
})
const lateRunText = computed(() => {
  const late = brief.value?.late_run ?? brief.value?.summary?.late_run
  if (late) {
    const n = brief.value?.summary?.late_degraded ?? brief.value?.kpi?.late_degraded
    return n != null ? `是(${n}降)` : '是'
  }
  return '否'
})
const kpiText = computed(() => {
  const hhi = brief.value?.kpi?.board_hhi
  const tr = touchRate.value
  const a = hhi != null ? `HHI ${hhi}` : 'HHI -'
  const b = tr != null ? `触达 ${(tr * 100).toFixed(1)}%` : '触达 -'
  return `${a} / ${b}`
})

const stats = computed<MobileStatItem[]>(() => [
  { key: 'stance', label: '大盘立场', value: brief.value?.market_stance || '-', clickable: false },
  { key: 'regime', label: '场景 regime', value: regimeText.value, clickable: false },
  { key: 'late', label: '尾盘确认', value: lateRunText.value, clickable: false },
  { key: 'exec', label: '可执行', value: execCount.value, tone: 'rise', clickable: false },
  { key: 'watch', label: '观察', value: watchCount.value, clickable: false },
])

function errDetail(e: any): string {
  return e?.response?.data?.detail || e?.message || '请求失败'
}

function scoreDetailText(row: any): string {
  const d = row?.score_detail
  if (!d || typeof d !== 'object') return ''
  const parts: string[] = []
  if (d.resonance != null) parts.push(`共振 ${d.resonance}（${d.resonance_note || '命中×10'}）`)
  if (d.quality != null) parts.push(`质量 ${d.quality}（${d.quality_note || 'min(分,100)×0.3'}）`)
  if (d.action_bonus != null) parts.push(`立场 ${d.action_bonus}（${d.action_note || ''}）`)
  if (d.role_bonus != null) parts.push(`角色 ${d.role_bonus}（${d.role_note || ''}）`)
  if (d.theme_bonus != null && Number(d.theme_bonus) !== 0) {
    parts.push(`主题 ${d.theme_bonus}（${d.theme_note || ''}）`)
  }
  if (d.s_base != null) parts.push(`S_base ${d.s_base}`)
  if (d.s_sr != null) parts.push(`S_sr ${d.s_sr}（${d.s_sr_note || ''}）`)
  if (d.e_slope != null) parts.push(`E斜率 ${d.e_slope}（${d.e_slope_note || ''}）`)
  if (d.note) parts.push(d.note)
  return parts.join('；')
}

function regimeOf(row: any): string {
  return row?.regime || row?.evidence?.regime || '-'
}

async function loadAsOf() {
  datesError.value = ''
  try {
    const data = await apiService.get<{ success?: boolean; data?: string[] }>(
      `${PREFIX}/asof-dates`,
      { params: { horizon: horizon.value, limit: 90 } }
    )
    asofDates.value = data?.data || []
    if (!asofDate.value && asofDates.value.length) asofDate.value = asofDates.value[0]
  } catch (e: any) {
    asofDates.value = []
    if (e?.response?.status !== 401) datesError.value = errDetail(e) || '加载 asof 列表失败'
  }
}

async function loadBrief() {
  loading.value = true
  briefError.value = ''
  try {
    const data = await apiService.get<{ success?: boolean; data?: any }>(
      `${PREFIX}/brief`,
      { params: { horizon: horizon.value, asof_date: asofDate.value || undefined } }
    )
    brief.value = data?.data || null
    if (brief.value?.asof_date) asofDate.value = brief.value.asof_date
  } catch (e: any) {
    brief.value = null
    if (e?.response?.status !== 404 && e?.response?.status !== 401) {
      briefError.value = errDetail(e) || '加载失败'
    }
  } finally {
    loading.value = false
  }
}

async function reloadAll() {
  await loadAsOf()
  await loadBrief()
}

async function onHorizonChange() {
  asofDate.value = ''
  touchRate.value = null
  await reloadAll()
}

function openRerun() {
  rerunForm.asof_date = asofDate.value || ''
  rerunVisible.value = true
}

async function doRerun() {
  rerunning.value = true
  try {
    const data = await apiService.post<{ success?: boolean; data?: any }>(`${PREFIX}/rerun`, {
      asof_date: rerunForm.asof_date || null,
      late_run: rerunForm.late_run,
      force_weekly: rerunForm.force_weekly,
      force_monthly: rerunForm.force_monthly,
    })
    ElMessage.success('重跑完成')
    rerunVisible.value = false
    await loadAsOf()
    if (data?.data?.asof_date) asofDate.value = data.data.asof_date
    await loadBrief()
  } catch (e: any) {
    ElMessage.error(errDetail(e) || '重跑失败')
  } finally {
    rerunning.value = false
  }
}

function isIOS(): boolean {
  return typeof navigator !== 'undefined' && /(iPhone|iPad|iPod)/i.test(navigator.userAgent)
}

const fallbackPdfUrl = ref('')
let fallbackTimer: number | undefined

function setFallbackPdf(url: string): void {
  if (fallbackTimer) window.clearTimeout(fallbackTimer)
  if (fallbackPdfUrl.value) URL.revokeObjectURL(fallbackPdfUrl.value)
  fallbackPdfUrl.value = url
  fallbackTimer = window.setTimeout(() => {
    URL.revokeObjectURL(url)
    if (fallbackPdfUrl.value === url) fallbackPdfUrl.value = ''
  }, 60000)
}

/** 从 blob 错误响应中提取后端 detail */
async function blobErrDetail(e: any): Promise<string> {
  const data = e?.response?.data
  if (data instanceof Blob) {
    try {
      const txt = await data.text()
      const j = JSON.parse(txt)
      if (j?.detail) return typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail)
    } catch {
      /* ignore */
    }
    return e?.message || ''
  }
  return errDetail(e)
}

/**
 * 移动端下载兜底：iOS 的 PDF 用（手势内预开的）新窗口预览；其余走 <a download>。
 * preWin 必须在用户手势内同步 window.open('', '_blank') 得到。
 */
function mobileDownloadBlob(
  blob: Blob,
  filename: string,
  kind: 'xlsx' | 'pdf',
  preWin: Window | null
): void {
  const url = URL.createObjectURL(blob)
  if (isIOS() && kind === 'pdf') {
    if (preWin && !preWin.closed) {
      preWin.location.href = url
      ElMessage.success('已在浏览器打开 PDF，可通过系统分享按钮保存')
      window.setTimeout(() => URL.revokeObjectURL(url), 60000)
    } else {
      // 弹窗被拦截：保留导出面板并给出可点击链接（60s 后自动 revoke）
      setFallbackPdf(url)
      ElMessage.warning('新窗口被拦截，请点击面板中的“打开 PDF”链接')
    }
    return
  }
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.rel = 'noopener'
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  ElMessage.success(kind === 'pdf' ? 'PDF 已开始下载' : 'Excel 已开始下载')
  window.setTimeout(() => URL.revokeObjectURL(url), isIOS() ? 60000 : 5000)
}

async function doExport(kind: 'xlsx' | 'pdf') {
  exporting.value = true
  // iOS 必须在用户手势内同步预开窗口，await 之后再 open 会被拦截
  let preWin: Window | null = null
  if (kind === 'pdf' && isIOS()) preWin = window.open('', '_blank')
  try {
    const blob = await apiService.get<Blob>(`${PREFIX}/export/${kind}`, {
      params: { horizon: horizon.value, asof_date: asofDate.value || undefined },
      responseType: 'blob',
    })
    const iosPdfBlocked = kind === 'pdf' && isIOS() && (!preWin || preWin.closed)
    if (!iosPdfBlocked) exportVisible.value = false
    mobileDownloadBlob(
      blob,
      `recommend_${horizon.value}_${asofDate.value || 'latest'}.${kind}`,
      kind,
      preWin
    )
    preWin = null
  } catch (e: any) {
    if (preWin && !preWin.closed) preWin.close()
    const detail = await blobErrDetail(e)
    ElMessage.error(
      detail || (kind === 'pdf' ? 'PDF 导出失败（需 reportlab 与中文字体）' : 'Excel 导出失败')
    )
  } finally {
    exporting.value = false
  }
}

async function loadTouchKpi() {
  if (!asofDate.value) {
    ElMessage.warning('请先选择 asof')
    return
  }
  touchLoading.value = true
  try {
    const data = await apiService.get<{ success?: boolean; data?: any }>(
      `${PREFIX}/kpi/touch-rate`,
      { params: { asof_date: asofDate.value, horizon: horizon.value, forward_days: 3 } }
    )
    touchRate.value = data?.data?.touch_rate ?? null
    ElMessage.success(`样本 ${data?.data?.sample ?? 0}，触达 ${data?.data?.touched ?? 0}`)
  } catch (e: any) {
    ElMessage.error(errDetail(e) || 'KPI 计算失败')
  } finally {
    touchLoading.value = false
  }
}

function openDetail(row: any) {
  detailRow.value = row
  detailVisible.value = true
}

function detailLink(row: any): string {
  return stockDetailUrl(String(row?.code || ''), String(row?.name || ''))
}

onMounted(() => {
  void reloadAll()
})
</script>

<template>
  <div class="m-page m-rb-page">
    <div class="m-rb-bar">
      <select v-model="horizon" class="m-rb-select" aria-label="周期" @change="onHorizonChange">
        <option value="daily">每日</option>
        <option value="weekly">每周</option>
        <option value="monthly">每月</option>
      </select>
      <select v-model="asofDate" class="m-rb-select" aria-label="asof 日期" @change="loadBrief">
        <option v-if="!asofDates.length" value="">无可选日期</option>
        <option v-for="d in asofDates" :key="d" :value="d">{{ d }}</option>
      </select>
    </div>
    <p v-if="datesError" class="m-rb-err" role="alert">
      {{ datesError }}
      <button type="button" class="m-rb-link" @click="reloadAll">重试</button>
    </p>

    <div class="m-rb-actions">
      <button type="button" class="m-rb-btn" @click="loadBrief">刷新</button>
      <button type="button" class="m-rb-btn is-primary" @click="openRerun">重跑生成</button>
      <button type="button" class="m-rb-btn" @click="exportVisible = true">导出</button>
    </div>

    <MobileStatStrip :items="stats" :loading="loading && !brief" />

    <section class="m-rb-kpi">
      <div class="m-rb-kpi-text">
        <div class="m-rb-kpi-label">板上 HHI / 触达率</div>
        <div class="m-rb-kpi-value">{{ kpiText }}</div>
      </div>
      <button type="button" class="m-rb-btn" :disabled="touchLoading" @click="loadTouchKpi">
        {{ touchLoading ? '计算中' : '计算' }}
      </button>
    </section>

    <p v-if="brief?.summary?.disclaimer" class="m-rb-note">{{ brief.summary.disclaimer }}</p>

    <MobileCardList
      :loading="loading"
      :error="briefError"
      :empty="!items.length"
      empty-text="暂无推荐标的"
      @retry="loadBrief"
    >
      <button
        v-for="row in items"
        :key="row.code"
        type="button"
        class="m-rb-card"
        @click="openDetail(row)"
      >
        <div class="m-rb-card-head">
          <span class="m-rb-name">{{ row.name || '-' }}</span>
          <span class="m-rb-code">{{ row.code }}</span>
          <span class="m-rb-score">{{ row.recommend_score ?? '-' }}</span>
        </div>
        <div class="m-rb-tags">
          <span v-if="row.stance" class="m-rb-tag">{{ row.stance }}</span>
          <span v-if="row.role_label" class="m-rb-tag">{{ row.role_label }}</span>
          <span v-if="row.primary_strategy" class="m-rb-tag is-brand">{{ row.primary_strategy }}</span>
          <span v-for="s in row.strategies || []" :key="s" class="m-rb-tag">{{ s }}</span>
        </div>
        <div v-if="row.summary" class="m-rb-summary">{{ row.summary }}</div>
      </button>
    </MobileCardList>

    <MobileBottomSheet v-model="rerunVisible" title="重跑推荐简报">
      <div class="m-rb-form">
        <label class="m-rb-field">
          <span>asof 日期</span>
          <input v-model="rerunForm.asof_date" type="date" class="m-rb-input" />
        </label>
        <label class="m-rb-check">
          <input v-model="rerunForm.late_run" type="checkbox" />
          <span>late_run（尾盘确认，长上影/假突破降级）</span>
        </label>
        <label class="m-rb-check">
          <input v-model="rerunForm.force_weekly" type="checkbox" />
          <span>强制周报</span>
        </label>
        <label class="m-rb-check">
          <input v-model="rerunForm.force_monthly" type="checkbox" />
          <span>强制月报</span>
        </label>
      </div>
      <template #footer>
        <div class="m-rb-footer">
          <button type="button" class="m-rb-btn" @click="rerunVisible = false">取消</button>
          <button type="button" class="m-rb-btn is-primary" :disabled="rerunning" @click="doRerun">
            {{ rerunning ? '执行中…' : '执行' }}
          </button>
        </div>
      </template>
    </MobileBottomSheet>

    <MobileBottomSheet v-model="exportVisible" title="导出">
      <div class="m-rb-export">
        <button type="button" class="m-rb-btn is-primary" :disabled="exporting" @click="doExport('xlsx')">
          导出 Excel
        </button>
        <button type="button" class="m-rb-btn" :disabled="exporting" @click="doExport('pdf')">
          导出 PDF
        </button>
        <a
          v-if="fallbackPdfUrl"
          class="m-rb-btn is-primary m-rb-linkbtn"
          :href="fallbackPdfUrl"
          target="_self"
        >
          打开 PDF
        </a>
        <p class="m-rb-note">iOS 上 PDF 将在新窗口打开，可通过系统分享按钮保存。</p>
      </div>
    </MobileBottomSheet>

    <MobileBottomSheet v-model="detailVisible" :title="detailRow ? `${detailRow.name || ''} ${detailRow.code || ''}` : '详情'">
      <dl v-if="detailRow" class="m-rb-dl">
        <dt>立场</dt><dd>{{ detailRow.stance || '-' }}</dd>
        <dt>角色</dt><dd>{{ detailRow.role_label || '-' }}</dd>
        <dt>主策略</dt><dd>{{ detailRow.primary_strategy || '-' }}</dd>
        <dt>场景</dt><dd>{{ regimeOf(detailRow) }}</dd>
        <dt>共振</dt><dd>{{ (detailRow.strategies || []).join(',') || '-' }}</dd>
        <dt>行业</dt><dd>{{ detailRow.industry || detailRow.board_name || '-' }}</dd>
        <dt>推荐分</dt><dd>{{ detailRow.recommend_score ?? '-' }}</dd>
        <template v-if="scoreDetailText(detailRow)">
          <dt>分数明细</dt><dd>{{ scoreDetailText(detailRow) }}</dd>
        </template>
        <dt>摘要</dt><dd>{{ detailRow.summary || '-' }}</dd>
      </dl>
      <template #footer>
        <a v-if="detailRow" class="m-rb-btn is-primary m-rb-linkbtn" :href="detailLink(detailRow)" target="_blank" rel="noopener">
          查看个股详情
        </a>
      </template>
    </MobileBottomSheet>
  </div>
</template>

<style scoped>
.m-rb-page {
  gap: 10px;
}
.m-rb-bar {
  display: grid;
  grid-template-columns: 1fr 1.4fr;
  gap: 8px;
}
.m-rb-select,
.m-rb-input {
  min-height: 44px;
  padding: 0 10px;
  font-size: 16px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-sm);
  background: var(--m-surface);
  color: var(--m-ink);
  width: 100%;
  box-sizing: border-box;
}
.m-rb-actions,
.m-rb-footer {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 8px;
}
.m-rb-footer {
  grid-template-columns: 1fr 1fr;
}
.m-rb-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 44px;
  min-width: 44px;
  padding: 0 14px;
  font-size: 14px;
  font-weight: 500;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-sm);
  background: var(--m-surface);
  color: var(--m-ink);
  cursor: pointer;
  text-decoration: none;
}
.m-rb-btn.is-primary {
  background: var(--m-brand);
  border-color: var(--m-brand);
  color: #fff;
}
.m-rb-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.m-rb-linkbtn {
  width: 100%;
  box-sizing: border-box;
}
.m-rb-kpi {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-md);
  background: var(--m-surface);
}
.m-rb-kpi-label {
  font-size: 12px;
  color: var(--m-muted);
}
.m-rb-kpi-value {
  font-size: 15px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.m-rb-note {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--m-muted);
}
.m-rb-err {
  margin: 0;
  font-size: 13px;
  color: var(--m-rise);
}
.m-rb-link {
  min-height: 44px;
  min-width: 44px;
  border: none;
  background: transparent;
  color: var(--m-brand);
  font-size: 13px;
}
.m-rb-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  width: 100%;
  min-height: 44px;
  padding: 12px;
  text-align: left;
  font: inherit;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-md);
  background: var(--m-surface);
  color: var(--m-ink);
  cursor: pointer;
}
.m-rb-card-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
}
.m-rb-name {
  font-size: 15px;
  font-weight: 600;
}
.m-rb-code {
  font-size: 12px;
  color: var(--m-muted);
  font-variant-numeric: tabular-nums;
}
.m-rb-score {
  margin-left: auto;
  font-size: 16px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  color: var(--m-brand);
}
.m-rb-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.m-rb-tag {
  padding: 2px 8px;
  font-size: 12px;
  border-radius: 999px;
  background: var(--m-surface-2);
  color: var(--m-muted);
}
.m-rb-tag.is-brand {
  background: var(--m-brand);
  color: #fff;
}
.m-rb-summary {
  font-size: 13px;
  line-height: 1.5;
  color: var(--m-muted);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.m-rb-form,
.m-rb-export {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.m-rb-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13px;
  color: var(--m-muted);
}
.m-rb-check {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 44px;
  font-size: 14px;
}
.m-rb-check input {
  width: 22px;
  height: 22px;
  flex-shrink: 0;
}
.m-rb-dl {
  display: grid;
  grid-template-columns: 76px 1fr;
  gap: 8px 10px;
  margin: 0;
  font-size: 14px;
}
.m-rb-dl dt {
  color: var(--m-muted);
}
.m-rb-dl dd {
  margin: 0;
  word-break: break-word;
  font-variant-numeric: tabular-nums;
}
</style>
