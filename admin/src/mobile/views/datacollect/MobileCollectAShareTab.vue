<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import axios from 'axios'
import { ElMessage } from 'element-plus'
import { API_BASE } from '@/config/api'
import { confirmForceOverwrite } from '@/utils/confirmDanger'
import {
  buildHistoryCollectPayload,
  extractCollectErrorMessage,
  parseStockCodes,
  withCollectAuth,
} from '@/composables/useDataCollect'
import MobileIndicatorSelector from './MobileIndicatorSelector.vue'
import MobileCollectFileUploadCard from './MobileCollectFileUploadCard.vue'

type AShareSource = 'akshare' | 'tushare' | 'realtime_hist' | 'file'

const props = defineProps<{
  currentTaskIsRunning: boolean
}>()

const emit = defineEmits<{
  (e: 'started'): void
}>()

const SOURCES: { key: AShareSource; label: string }[] = [
  { key: 'akshare', label: 'AkShare' },
  { key: 'tushare', label: 'TuShare' },
  { key: 'realtime_hist', label: '行情表' },
  { key: 'file', label: '文件' },
]

const activeSource = ref<AShareSource>('akshare')

const akForm = reactive({
  start_date: '',
  end_date: '',
  collection_type: 'single' as 'single' | 'multiple' | 'all',
  single_stock_code: '',
  stock_codes_text: '',
  test_mode: false,
  indicators: [] as string[],
})

const tsForm = reactive({
  start_date: '',
  end_date: '',
  force_update: false,
  indicators: [] as string[],
})

const rtHistForm = reactive({
  start_date: '',
  end_date: '',
  indicators: [] as string[],
})

const fileForm = reactive({
  start_date: '',
  end_date: '',
  file_type: 'txt' as 'txt' | 'csv' | 'xlsx',
  force_update: false,
  indicators: [] as string[],
})

const akLoading = ref(false)
const tsLoading = ref(false)
const rtHistLoading = ref(false)
const fileLoading = ref(false)

const isSubmitting = computed(
  () => akLoading.value || tsLoading.value || rtHistLoading.value || fileLoading.value
)

const FILE_NAME_PATTERN = /^(daily_|historical_quotes_)\d{4}-?\d{2}-?\d{2}\.(txt|csv|xlsx)$/

async function submitAkShare(): Promise<void> {
  if (!akForm.start_date || !akForm.end_date) {
    ElMessage.error('请选择开始日期和结束日期')
    return
  }
  if (props.currentTaskIsRunning) {
    ElMessage.error('已有采集任务正在运行，请等待完成后再启动新任务')
    return
  }
  if (akForm.collection_type === 'single' && !akForm.single_stock_code.trim()) {
    ElMessage.error('请输入股票代码')
    return
  }
  if (akForm.collection_type === 'multiple' && parseStockCodes(akForm.stock_codes_text).length === 0) {
    ElMessage.error('请输入至少一个股票代码')
    return
  }

  try {
    akLoading.value = true
    const payload = buildHistoryCollectPayload({
      startDate: akForm.start_date,
      endDate: akForm.end_date,
      collectionType: akForm.collection_type,
      singleStockCode: akForm.single_stock_code,
      stockCodesText: akForm.stock_codes_text,
      testMode: akForm.test_mode,
      indicators: akForm.indicators,
    })
    const res = await axios.post(
      `${API_BASE}/api/data-collection/historical`,
      payload,
      withCollectAuth()
    )
    if (res.data?.status === 'started') {
      ElMessage.success('采集任务已启动')
      emit('started')
    }
  } catch (err: unknown) {
    ElMessage.error(extractCollectErrorMessage(err, '启动采集任务失败'))
  } finally {
    akLoading.value = false
  }
}

async function submitTuShare(): Promise<void> {
  if (!tsForm.start_date || !tsForm.end_date) {
    ElMessage.error('请选择开始日期和结束日期')
    return
  }
  if (props.currentTaskIsRunning) {
    ElMessage.error('已有采集任务正在运行，请等待完成后再启动新任务')
    return
  }
  if (tsForm.force_update) {
    try {
      await confirmForceOverwrite('TuShare 历史', tsForm.start_date, tsForm.end_date)
    } catch {
      return
    }
  }

  try {
    tsLoading.value = true
    const indicatorsToRun = Array.from(
      new Set([...tsForm.indicators, 'ma', 'mavol', 'pvfrs'])
    )
    const res = await axios.post(
      `${API_BASE}/api/data-collection/tushare-historical`,
      {
        start_date: tsForm.start_date,
        end_date: tsForm.end_date,
        force_update: tsForm.force_update,
        indicators: indicatorsToRun,
      },
      withCollectAuth()
    )
    if (res.data?.status === 'started') {
      ElMessage.success('TuShare采集任务已启动')
      emit('started')
    }
  } catch (err: unknown) {
    ElMessage.error(extractCollectErrorMessage(err, '启动TuShare采集任务失败'))
  } finally {
    tsLoading.value = false
  }
}

async function submitRealtimeHist(): Promise<void> {
  if (!rtHistForm.start_date || !rtHistForm.end_date) {
    ElMessage.error('请选择开始日期和结束日期')
    return
  }
  if (props.currentTaskIsRunning) {
    ElMessage.error('已有采集任务正在运行，请等待完成后再启动新任务')
    return
  }

  try {
    rtHistLoading.value = true
    const res = await axios.post(
      `${API_BASE}/api/data-collection/realtime-historical`,
      {
        start_date: rtHistForm.start_date,
        end_date: rtHistForm.end_date,
        indicators: [...rtHistForm.indicators],
      },
      withCollectAuth()
    )
    if (res.data?.status === 'started') {
      ElMessage.success('实时行情表历史采集任务已启动')
      emit('started')
    }
  } catch (err: unknown) {
    ElMessage.error(extractCollectErrorMessage(err, '启动实时行情表历史采集任务失败'))
  } finally {
    rtHistLoading.value = false
  }
}

async function submitFile(): Promise<void> {
  if (!fileForm.start_date || !fileForm.end_date) {
    ElMessage.error('请选择开始日期和结束日期')
    return
  }
  if (props.currentTaskIsRunning) {
    ElMessage.error('已有采集任务正在运行，请等待完成后再启动新任务')
    return
  }
  if (fileForm.force_update) {
    try {
      await confirmForceOverwrite('文件历史', fileForm.start_date, fileForm.end_date)
    } catch {
      return
    }
  }

  try {
    fileLoading.value = true
    const res = await axios.post(
      `${API_BASE}/api/data-collection/file-historical`,
      {
        start_date: fileForm.start_date,
        end_date: fileForm.end_date,
        force_update: fileForm.force_update,
        indicators: [...fileForm.indicators],
        file_type: fileForm.file_type,
      },
      withCollectAuth()
    )
    if (res.data?.status === 'started') {
      ElMessage.success('历史数据采集(文件)任务已启动')
      emit('started')
    }
  } catch (err: unknown) {
    ElMessage.error(extractCollectErrorMessage(err, '启动历史数据采集(文件)任务失败'))
  } finally {
    fileLoading.value = false
  }
}

function handleSubmit(): void {
  if (activeSource.value === 'akshare') void submitAkShare()
  else if (activeSource.value === 'tushare') void submitTuShare()
  else if (activeSource.value === 'realtime_hist') void submitRealtimeHist()
  else void submitFile()
}

function handleReset(): void {
  if (activeSource.value === 'akshare') {
    akForm.start_date = ''
    akForm.end_date = ''
    akForm.collection_type = 'single'
    akForm.single_stock_code = ''
    akForm.stock_codes_text = ''
    akForm.test_mode = false
    akForm.indicators = []
  } else if (activeSource.value === 'tushare') {
    tsForm.start_date = ''
    tsForm.end_date = ''
    tsForm.force_update = false
    tsForm.indicators = []
  } else if (activeSource.value === 'realtime_hist') {
    rtHistForm.start_date = ''
    rtHistForm.end_date = ''
    rtHistForm.indicators = []
  } else {
    fileForm.start_date = ''
    fileForm.end_date = ''
    fileForm.file_type = 'txt'
    fileForm.force_update = false
    fileForm.indicators = []
  }
}
</script>

<template>
  <section class="m-collect-section">
    <!-- 单行紧凑子来源分段选择器 -->
    <div class="m-seg-row m-seg-row--4" role="tablist" aria-label="A股历史数据源">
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

    <!-- AkShare -->
    <form v-if="activeSource === 'akshare'" class="m-card m-collect-form" @submit.prevent="handleSubmit">
      <div class="m-form-head">
        <h3 class="m-section-title">历史数据采集 · AkShare</h3>
        <span class="m-form-sub">单任务限流防重</span>
      </div>

      <div class="m-date-grid">
        <label class="m-field">
          <span class="m-field-label">开始日期 <em class="m-req">*</em></span>
          <input v-model="akForm.start_date" type="date" class="m-input" required />
        </label>
        <label class="m-field">
          <span class="m-field-label">结束日期 <em class="m-req">*</em></span>
          <input v-model="akForm.end_date" type="date" class="m-input" required />
        </label>
      </div>

      <div class="m-field">
        <span class="m-field-label">股票选择</span>
        <div class="m-seg-row m-seg-row--3">
          <button
            type="button"
            class="m-seg-btn"
            :class="{ 'is-active': akForm.collection_type === 'single' }"
            @click="akForm.collection_type = 'single'"
          >
            单个股票
          </button>
          <button
            type="button"
            class="m-seg-btn"
            :class="{ 'is-active': akForm.collection_type === 'multiple' }"
            @click="akForm.collection_type = 'multiple'"
          >
            多个股票
          </button>
          <button
            type="button"
            class="m-seg-btn"
            :class="{ 'is-active': akForm.collection_type === 'all' }"
            @click="akForm.collection_type = 'all'"
          >
            全量采集
          </button>
        </div>
      </div>

      <label v-if="akForm.collection_type === 'single'" class="m-field">
        <span class="m-field-label">股票代码 <em class="m-req">*</em></span>
        <input
          v-model="akForm.single_stock_code"
          type="text"
          inputmode="numeric"
          class="m-input m-code"
          placeholder="例如：000001"
        />
      </label>

      <label v-else-if="akForm.collection_type === 'multiple'" class="m-field">
        <span class="m-field-label">股票代码（逗号/空格/换行分隔） <em class="m-req">*</em></span>
        <textarea
          v-model="akForm.stock_codes_text"
          rows="3"
          class="m-textarea m-code"
          placeholder="000001&#10;000002&#10;000858"
        />
      </label>

      <div v-else class="m-info-box">
        将采集数据库中所有股票历史数据，已采集过的股票自动跳过。
      </div>

      <label class="m-check-row">
        <input v-model="akForm.test_mode" type="checkbox" class="m-checkbox" />
        <span>测试模式（仅采集前 5 只股票）</span>
      </label>

      <MobileIndicatorSelector v-model="akForm.indicators" />

      <div class="m-form-actions">
        <button type="button" class="m-btn m-action-reset" @click="handleReset">重置</button>
        <button
          type="submit"
          class="m-btn m-btn--primary m-action-submit"
          :disabled="currentTaskIsRunning || isSubmitting"
        >
          {{ akLoading ? '启动中...' : currentTaskIsRunning ? '等待当前任务完成' : '开始采集' }}
        </button>
      </div>
    </form>

    <!-- TuShare -->
    <form v-else-if="activeSource === 'tushare'" class="m-card m-collect-form" @submit.prevent="handleSubmit">
      <div class="m-form-head">
        <h3 class="m-section-title">历史数据采集 · TuShare</h3>
        <span class="m-form-sub">自动附加 MA/MAVOL/PVFRS</span>
      </div>

      <div class="m-date-grid">
        <label class="m-field">
          <span class="m-field-label">开始日期 <em class="m-req">*</em></span>
          <input v-model="tsForm.start_date" type="date" class="m-input" required />
        </label>
        <label class="m-field">
          <span class="m-field-label">结束日期 <em class="m-req">*</em></span>
          <input v-model="tsForm.end_date" type="date" class="m-input" required />
        </label>
      </div>

      <label class="m-check-row is-warn">
        <input v-model="tsForm.force_update" type="checkbox" class="m-checkbox" />
        <span>强制更新（先删除已有日期历史数据再写入，提交前二次确认）</span>
      </label>

      <MobileIndicatorSelector v-model="tsForm.indicators" />

      <div class="m-form-actions">
        <button type="button" class="m-btn m-action-reset" @click="handleReset">重置</button>
        <button
          type="submit"
          class="m-btn m-btn--primary m-action-submit"
          :disabled="currentTaskIsRunning || isSubmitting"
        >
          {{ tsLoading ? '启动中...' : currentTaskIsRunning ? '等待当前任务完成' : '开始采集' }}
        </button>
      </div>
    </form>

    <!-- 实时行情表 -->
    <form v-else-if="activeSource === 'realtime_hist'" class="m-card m-collect-form" @submit.prevent="handleSubmit">
      <div class="m-form-head">
        <h3 class="m-section-title">实时行情表同步历史</h3>
        <span class="m-form-sub">从 stock_realtime_quote 同步</span>
      </div>

      <div class="m-date-grid">
        <label class="m-field">
          <span class="m-field-label">开始日期 <em class="m-req">*</em></span>
          <input v-model="rtHistForm.start_date" type="date" class="m-input" required />
        </label>
        <label class="m-field">
          <span class="m-field-label">结束日期 <em class="m-req">*</em></span>
          <input v-model="rtHistForm.end_date" type="date" class="m-input" required />
        </label>
      </div>

      <MobileIndicatorSelector v-model="rtHistForm.indicators" />

      <div class="m-form-actions">
        <button type="button" class="m-btn m-action-reset" @click="handleReset">重置</button>
        <button
          type="submit"
          class="m-btn m-btn--primary m-action-submit"
          :disabled="currentTaskIsRunning || isSubmitting"
        >
          {{ rtHistLoading ? '启动中...' : currentTaskIsRunning ? '等待当前任务完成' : '开始采集' }}
        </button>
      </div>
    </form>

    <!-- 文件采集 -->
    <form v-else class="m-card m-collect-form" @submit.prevent="handleSubmit">
      <div class="m-form-head">
        <h3 class="m-section-title">历史数据采集 · 文件</h3>
        <span class="m-form-sub">TXT / CSV / XLSX</span>
      </div>

      <div class="m-date-grid">
        <label class="m-field">
          <span class="m-field-label">开始日期 <em class="m-req">*</em></span>
          <input v-model="fileForm.start_date" type="date" class="m-input" required />
        </label>
        <label class="m-field">
          <span class="m-field-label">结束日期 <em class="m-req">*</em></span>
          <input v-model="fileForm.end_date" type="date" class="m-input" required />
        </label>
      </div>

      <div class="m-field">
        <span class="m-field-label">文件类型 <em class="m-req">*</em></span>
        <div class="m-seg-row m-seg-row--3">
          <button
            type="button"
            class="m-seg-btn"
            :class="{ 'is-active': fileForm.file_type === 'txt' }"
            @click="fileForm.file_type = 'txt'"
          >
            TXT (SQL)
          </button>
          <button
            type="button"
            class="m-seg-btn"
            :class="{ 'is-active': fileForm.file_type === 'csv' }"
            @click="fileForm.file_type = 'csv'"
          >
            CSV
          </button>
          <button
            type="button"
            class="m-seg-btn"
            :class="{ 'is-active': fileForm.file_type === 'xlsx' }"
            @click="fileForm.file_type = 'xlsx'"
          >
            XLSX
          </button>
        </div>
      </div>

      <div class="m-field">
        <span class="m-field-label">上传文件 <em class="m-req">*</em></span>
        <MobileCollectFileUploadCard
          :action-url="`${API_BASE}/api/data-collection/upload-historical-file`"
          accept=".txt,.csv,.xlsx"
          multiple
          :allowed-extensions="['.txt', '.csv', '.xlsx']"
          :filename-warning-pattern="FILE_NAME_PATTERN"
          button-label="选择本地文件并上传"
          helper-text="建议命名为 daily_YYYYMMDD.txt/.csv/.xlsx（支持失败重试）"
        />
      </div>

      <label class="m-check-row is-warn">
        <input v-model="fileForm.force_update" type="checkbox" class="m-checkbox" />
        <span>强制更新（重叠日期替换入库，提交前二次确认）</span>
      </label>

      <MobileIndicatorSelector v-model="fileForm.indicators" />

      <div class="m-form-actions">
        <button type="button" class="m-btn m-action-reset" @click="handleReset">重置</button>
        <button
          type="submit"
          class="m-btn m-btn--primary m-action-submit"
          :disabled="currentTaskIsRunning || isSubmitting"
        >
          {{ fileLoading ? '启动中...' : currentTaskIsRunning ? '等待当前任务完成' : '开始采集' }}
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

.m-seg-row--4 {
  grid-template-columns: repeat(4, minmax(0, 1fr));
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
