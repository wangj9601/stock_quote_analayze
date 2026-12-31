<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import axios from 'axios'
import { ElMessage } from 'element-plus'
import { API_BASE } from '@/config/api'
import { confirmForceOverwrite } from '@/utils/confirmDanger'
import {
  buildHistoryCollectPayload,
  extractCollectErrorMessage,
  getCollectAuthHeader,
  parseStockCodes,
  withCollectAuth,
} from '@/composables/useDataCollect'
import MobileIndicatorSelector from './MobileIndicatorSelector.vue'
import MobileCollectFileUploadCard from './MobileCollectFileUploadCard.vue'

type HKSource = 'hk_akshare' | 'hk_file' | 'hk_fund_flow'

const props = defineProps<{
  currentTaskIsRunning: boolean
}>()

const emit = defineEmits<{
  (e: 'started'): void
}>()

const SOURCES: { key: HKSource; label: string }[] = [
  { key: 'hk_akshare', label: 'AkShare' },
  { key: 'hk_file', label: '港股文件' },
  { key: 'hk_fund_flow', label: '资金流向文件' },
]

const activeSource = ref<HKSource>('hk_akshare')

const hkForm = reactive({
  start_date: '',
  end_date: '',
  collection_type: 'specified' as 'specified' | 'all' | 'sync_realtime',
  stock_codes_text: '',
  force_update: false,
})

const hkFileForm = reactive({
  start_date: '',
  end_date: '',
  file_type: 'csv' as 'txt' | 'csv' | 'xlsx',
  force_update: false,
  indicators: [] as string[],
})
const hkHistUploadTradeDate = ref('')

const hkFundFlowTradeDate = ref('')

const hkLoading = ref(false)
const hkFileLoading = ref(false)
const hkFundFlowLoading = ref(false)

const isSubmitting = computed(
  () => hkLoading.value || hkFileLoading.value || hkFundFlowLoading.value
)

const hkHistUploadExtra = computed<Record<string, string>>(() => {
  const d =
    (hkHistUploadTradeDate.value || '').trim() ||
    (hkFileForm.start_date || '').trim()
  const extra: Record<string, string> = {}
  if (d) extra.trade_date = d
  return extra
})

const hkFundFlowUploadExtra = computed<Record<string, string>>(() => {
  const d = (hkFundFlowTradeDate.value || '').trim()
  const extra: Record<string, string> = {}
  if (d) extra.trade_date = d
  return extra
})

function onHkHistoricalUploaded(res: any): void {
  if (res?.trade_date) {
    hkFileForm.start_date = res.trade_date
    hkFileForm.end_date = res.trade_date
    hkHistUploadTradeDate.value = res.trade_date
  }
  if (res?.file_type === 'txt' || res?.file_type === 'csv' || res?.file_type === 'xlsx') {
    hkFileForm.file_type = res.file_type
  }
}

async function submitHkAkShare(): Promise<void> {
  if (!hkForm.start_date || !hkForm.end_date) {
    ElMessage.error('请选择开始日期和结束日期')
    return
  }
  if (
    hkForm.collection_type === 'specified' &&
    parseStockCodes(hkForm.stock_codes_text).length === 0
  ) {
    ElMessage.error('请输入港股代码')
    return
  }
  if (props.currentTaskIsRunning) {
    ElMessage.error('已有采集任务正在运行，请等待完成后再启动新任务')
    return
  }
  if (hkForm.force_update) {
    try {
      await confirmForceOverwrite('港股历史', hkForm.start_date, hkForm.end_date)
    } catch {
      return
    }
  }

  try {
    hkLoading.value = true
    const payload = buildHistoryCollectPayload({
      startDate: hkForm.start_date,
      endDate: hkForm.end_date,
      collectionType: hkForm.collection_type,
      stockCodesText: hkForm.stock_codes_text,
      testMode: false,
      market: 'HK',
      forceUpdate: hkForm.force_update,
    })
    const res = await axios.post(
      `${API_BASE}/api/data-collection/historical`,
      payload,
      withCollectAuth()
    )
    if (res.data?.status === 'started') {
      ElMessage.success('港股采集任务已启动')
      emit('started')
    }
  } catch (err: unknown) {
    ElMessage.error(extractCollectErrorMessage(err, '启动港股采集任务失败'))
  } finally {
    hkLoading.value = false
  }
}

async function submitHkFile(): Promise<void> {
  if (!hkFileForm.start_date || !hkFileForm.end_date) {
    ElMessage.error('请选择开始日期和结束日期')
    return
  }
  if (props.currentTaskIsRunning) {
    ElMessage.error('已有采集任务正在运行，请等待完成后再启动新任务')
    return
  }
  if (hkFileForm.force_update) {
    try {
      await confirmForceOverwrite('港股文件', hkFileForm.start_date, hkFileForm.end_date)
    } catch {
      return
    }
  }

  try {
    hkFileLoading.value = true
    const res = await axios.post(
      `${API_BASE}/api/data-collection/historical/hk-file`,
      {
        start_date: hkFileForm.start_date,
        end_date: hkFileForm.end_date,
        force_update: hkFileForm.force_update,
        indicators: [...hkFileForm.indicators],
        file_type: hkFileForm.file_type,
      },
      withCollectAuth()
    )
    if (res.data?.status === 'started') {
      ElMessage.success('港股历史数据采集(文件)任务已启动')
      emit('started')
    }
  } catch (err: unknown) {
    ElMessage.error(extractCollectErrorMessage(err, '启动港股历史数据采集(文件)任务失败'))
  } finally {
    hkFileLoading.value = false
  }
}

async function submitHkFundFlow(): Promise<void> {
  try {
    hkFundFlowLoading.value = true
    const params: Record<string, string> = {}
    const d = (hkFundFlowTradeDate.value || '').trim()
    if (d) params.trade_date = d
    const res = await axios.post(
      `${API_BASE}/api/data-collection/hk-fund-flow/collect`,
      null,
      { params, headers: getCollectAuthHeader() }
    )
    const data = res.data
    if (data && data.success) {
      const r = data.data || {}
      ElMessage.success(
        `${data.message || '采集完成'}：写入 ${r.written ?? 0} 条` +
          `（历史回写 ${r.historical_updated ?? 0}，实时回写 ${r.realtime_updated ?? 0}）`
      )
      emit('started')
    } else {
      ElMessage.error((data && (data.detail || data.message)) || '采集失败')
    }
  } catch (err: unknown) {
    ElMessage.error(extractCollectErrorMessage(err, '港股资金流向采集失败'))
  } finally {
    hkFundFlowLoading.value = false
  }
}

function handleSubmit(): void {
  if (activeSource.value === 'hk_akshare') void submitHkAkShare()
  else if (activeSource.value === 'hk_file') void submitHkFile()
  else void submitHkFundFlow()
}

function handleReset(): void {
  if (activeSource.value === 'hk_akshare') {
    hkForm.start_date = ''
    hkForm.end_date = ''
    hkForm.collection_type = 'specified'
    hkForm.stock_codes_text = ''
    hkForm.force_update = false
  } else if (activeSource.value === 'hk_file') {
    hkHistUploadTradeDate.value = ''
    hkFileForm.start_date = ''
    hkFileForm.end_date = ''
    hkFileForm.file_type = 'csv'
    hkFileForm.force_update = false
    hkFileForm.indicators = []
  } else {
    hkFundFlowTradeDate.value = ''
  }
}
</script>

<template>
  <section class="m-collect-section">
    <!-- 单行紧凑港股历史子来源选择器 -->
    <div class="m-seg-row m-seg-row--3" role="tablist" aria-label="港股历史数据源">
      <button
        v-for="src in SOURCES"
        :key="src.key"
        type="button"
        role="tab"
        class="m-seg-btn"
        :class="{ 'is-active': activeSource === src.key }"
        :aria-selected="activeSource === src.key"
        @click="activeSource = src.key"
      >
        {{ src.label }}
      </button>
    </div>

    <!-- 港股 AkShare -->
    <form v-if="activeSource === 'hk_akshare'" class="m-card m-collect-form" @submit.prevent="handleSubmit">
      <div class="m-form-head">
        <h3 class="m-section-title">港股历史 · AkShare</h3>
        <span class="m-form-sub">5 位港股代码</span>
      </div>

      <div class="m-date-grid">
        <label class="m-field">
          <span class="m-field-label">开始日期 <em class="m-req">*</em></span>
          <input v-model="hkForm.start_date" type="date" class="m-input" required />
        </label>
        <label class="m-field">
          <span class="m-field-label">结束日期 <em class="m-req">*</em></span>
          <input v-model="hkForm.end_date" type="date" class="m-input" required />
        </label>
      </div>

      <div class="m-field">
        <span class="m-field-label">采集类型</span>
        <div class="m-seg-row m-seg-row--3">
          <button
            type="button"
            class="m-seg-btn"
            :class="{ 'is-active': hkForm.collection_type === 'specified' }"
            @click="hkForm.collection_type = 'specified'"
          >
            指定股票
          </button>
          <button
            type="button"
            class="m-seg-btn"
            :class="{ 'is-active': hkForm.collection_type === 'all' }"
            @click="hkForm.collection_type = 'all'"
          >
            全量采集
          </button>
          <button
            type="button"
            class="m-seg-btn"
            :class="{ 'is-active': hkForm.collection_type === 'sync_realtime' }"
            @click="hkForm.collection_type = 'sync_realtime'"
          >
            实时表同步
          </button>
        </div>
      </div>

      <label v-if="hkForm.collection_type === 'specified'" class="m-field">
        <span class="m-field-label">港股代码 <em class="m-req">*</em></span>
        <textarea
          v-model="hkForm.stock_codes_text"
          rows="3"
          class="m-textarea m-code"
          placeholder="00700&#10;09988"
        />
      </label>

      <div v-else-if="hkForm.collection_type === 'all'" class="m-info-box">
        全量采集数据库中所有港股历史数据（限流间隔 5 秒）。
      </div>

      <div v-else class="m-info-box">
        从 stock_realtime_quote_hk 同步到历史表，并为自选股自动计算指标。
      </div>

      <label class="m-check-row is-warn">
        <input v-model="hkForm.force_update" type="checkbox" class="m-checkbox" />
        <span>强制更新（已有日期重新采集覆盖，提交前二次确认）</span>
      </label>

      <div class="m-form-actions">
        <button type="button" class="m-btn m-action-reset" @click="handleReset">重置</button>
        <button
          type="submit"
          class="m-btn m-btn--primary m-action-submit"
          :disabled="currentTaskIsRunning || isSubmitting"
        >
          {{ hkLoading ? '启动中...' : currentTaskIsRunning ? '等待当前任务完成' : '开始采集' }}
        </button>
      </div>
    </form>

    <!-- 港股历史文件 -->
    <form v-else-if="activeSource === 'hk_file'" class="m-card m-collect-form" @submit.prevent="handleSubmit">
      <div class="m-form-head">
        <h3 class="m-section-title">港股历史 · 文件导入</h3>
        <span class="m-form-sub">自动规范命名</span>
      </div>

      <label class="m-field">
        <span class="m-field-label">上传交易日（默认用下方开始日期）</span>
        <input v-model="hkHistUploadTradeDate" type="date" class="m-input" />
      </label>

      <MobileCollectFileUploadCard
        :action-url="`${API_BASE}/api/data-collection/upload-hk-historical-file`"
        accept=".xlsx,.xls,.csv,.txt"
        multiple
        :extra-data="hkHistUploadExtra"
        :allowed-extensions="['.xlsx', '.xls', '.csv', '.txt']"
        button-label="上传港股行情文件"
        helper-text="支持同花顺港股导出（.xlsx/.xls/.csv/.txt），上传后自动规范为 hk_historical_quotes_YYYYMMDD.csv"
        @uploaded="onHkHistoricalUploaded"
      />

      <div class="m-date-grid">
        <label class="m-field">
          <span class="m-field-label">开始日期 <em class="m-req">*</em></span>
          <input v-model="hkFileForm.start_date" type="date" class="m-input" required />
        </label>
        <label class="m-field">
          <span class="m-field-label">结束日期 <em class="m-req">*</em></span>
          <input v-model="hkFileForm.end_date" type="date" class="m-input" required />
        </label>
      </div>

      <div class="m-field">
        <span class="m-field-label">文件类型 <em class="m-req">*</em></span>
        <div class="m-seg-row m-seg-row--3">
          <button
            type="button"
            class="m-seg-btn"
            :class="{ 'is-active': hkFileForm.file_type === 'txt' }"
            @click="hkFileForm.file_type = 'txt'"
          >
            TXT
          </button>
          <button
            type="button"
            class="m-seg-btn"
            :class="{ 'is-active': hkFileForm.file_type === 'csv' }"
            @click="hkFileForm.file_type = 'csv'"
          >
            CSV
          </button>
          <button
            type="button"
            class="m-seg-btn"
            :class="{ 'is-active': hkFileForm.file_type === 'xlsx' }"
            @click="hkFileForm.file_type = 'xlsx'"
          >
            XLSX
          </button>
        </div>
      </div>

      <label class="m-check-row is-warn">
        <input v-model="hkFileForm.force_update" type="checkbox" class="m-checkbox" />
        <span>强制更新（已有日期重新插入，提交前二次确认）</span>
      </label>

      <MobileIndicatorSelector v-model="hkFileForm.indicators" />

      <div class="m-form-actions">
        <button type="button" class="m-btn m-action-reset" @click="handleReset">重置</button>
        <button
          type="submit"
          class="m-btn m-btn--primary m-action-submit"
          :disabled="currentTaskIsRunning || isSubmitting"
        >
          {{ hkFileLoading ? '启动中...' : currentTaskIsRunning ? '等待当前任务完成' : '开始采集' }}
        </button>
      </div>
    </form>

    <!-- 港股资金流向文件 -->
    <form v-else class="m-card m-collect-form" @submit.prevent="handleSubmit">
      <div class="m-form-head">
        <h3 class="m-section-title">港股资金流向文件</h3>
        <span class="m-form-sub">同花顺港股导出</span>
      </div>

      <label class="m-field">
        <span class="m-field-label">交易日（留空默认今日，休市须指定）</span>
        <input v-model="hkFundFlowTradeDate" type="date" class="m-input" />
      </label>

      <MobileCollectFileUploadCard
        :action-url="`${API_BASE}/api/data-collection/upload-hk-fund-flow-file`"
        accept=".xlsx,.xls,.csv"
        :extra-data="hkFundFlowUploadExtra"
        :allowed-extensions="['.xlsx', '.xls', '.csv']"
        button-label="上传港股资金流向文件"
        helper-text="支持 .xlsx / .xls / .csv；同日文件会被覆盖，上传后点击下方开始采集入库"
      />

      <div class="m-info-box">
        读取服务器对应交易日 hk_fund_flow_YYYYMMDD 文件并回写历史与实时表。
      </div>

      <div class="m-form-actions">
        <button type="button" class="m-btn m-action-reset" @click="handleReset">重置</button>
        <button
          type="submit"
          class="m-btn m-btn--primary m-action-submit"
          :disabled="isSubmitting"
        >
          {{ hkFundFlowLoading ? '采集中...' : '开始采集' }}
        </button>
      </div>
    </form>
  </section>
</template>

<style scoped>
.m-collect-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-seg-row {
  display: grid;
  gap: 4px;
  padding: 4px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-md);
  background: var(--m-surface);
}

.m-seg-row--3 {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.m-seg-btn {
  min-height: 38px;
  padding: 0 4px;
  border: none;
  border-radius: var(--m-radius-sm);
  background: transparent;
  color: var(--m-muted);
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  cursor: pointer;
}

.m-seg-btn.is-active {
  background: var(--m-brand);
  color: #ffffff;
  font-weight: 600;
}

.m-collect-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.m-form-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.m-form-sub {
  font-size: 11px;
  color: var(--m-muted);
}

.m-date-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.m-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.m-field-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--m-ink);
}

.m-req {
  font-style: normal;
  color: var(--m-rise);
}

.m-input,
.m-textarea {
  width: 100%;
  min-width: 0;
  min-height: 44px;
  padding: 8px 10px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-sm);
  background: var(--m-surface-2);
  color: var(--m-ink);
  font-size: 16px;
  line-height: 1.4;
  box-sizing: border-box;
}

.m-textarea {
  min-height: 84px;
  resize: vertical;
}

.m-info-box {
  padding: 10px;
  border-radius: var(--m-radius-sm);
  background: var(--m-brand-soft);
  color: var(--m-brand);
  font-size: 12px;
  line-height: 1.5;
}

.m-check-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  min-height: 36px;
  padding: 6px 8px;
  border-radius: var(--m-radius-sm);
  background: var(--m-surface-2);
  font-size: 13px;
  color: var(--m-ink);
  line-height: 1.4;
  cursor: pointer;
}

.m-check-row.is-warn {
  border: 1px solid var(--m-warn-soft);
  background: var(--m-warn-soft);
}

.m-checkbox {
  width: 18px;
  height: 18px;
  margin-top: 1px;
  flex-shrink: 0;
  accent-color: var(--m-brand);
}

.m-form-actions {
  display: flex;
  gap: 8px;
  padding-top: 4px;
}

.m-action-reset {
  flex: 0 0 88px;
}

.m-action-submit {
  flex: 1 1 auto;
}
</style>
