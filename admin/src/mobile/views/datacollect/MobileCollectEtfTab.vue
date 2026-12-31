<script setup lang="ts">
import { onMounted, onUnmounted, reactive, ref } from 'vue'
import axios from 'axios'
import { ElMessage } from 'element-plus'
import { API_BASE } from '@/config/api'
import {
  extractCollectErrorMessage,
  handleCollectUnauthorized,
  parseStockCodes,
  withCollectAuth,
  type EtfStats,
  type EtfTaskStatus,
} from '@/composables/useDataCollect'

const etfStats = ref<EtfStats | null>(null)
const etfTaskStatus = ref<EtfTaskStatus>({ is_running: false, message: '', result: null })
const syncLoading = ref(false)
const collectLoading = ref(false)

const form = reactive({
  start_date: '',
  end_date: '',
  collection_type: 'all' as 'all' | 'specified',
  etf_codes_text: '',
})

let etfPollingTimer: ReturnType<typeof setInterval> | null = null

function stopEtfPolling(): void {
  if (etfPollingTimer !== null) {
    clearInterval(etfPollingTimer)
    etfPollingTimer = null
  }
}

async function loadEtfStats(): Promise<void> {
  try {
    const res = await axios.get(`${API_BASE}/api/admin/etf/stats`, withCollectAuth())
    if (res.data?.success) {
      etfStats.value = res.data.data
    }
  } catch (err: unknown) {
    handleCollectUnauthorized(err)
  }
}

async function pollEtfTaskStatus(): Promise<void> {
  try {
    const res = await axios.get(`${API_BASE}/api/admin/etf/task-status`, withCollectAuth())
    if (res.data?.success) {
      etfTaskStatus.value = res.data.data
      if (!res.data.data?.is_running && etfPollingTimer !== null) {
        stopEtfPolling()
        syncLoading.value = false
        collectLoading.value = false
        await loadEtfStats()
      }
    }
  } catch (err: unknown) {
    handleCollectUnauthorized(err)
  }
}

function startEtfPolling(): void {
  stopEtfPolling()
  etfPollingTimer = setInterval(() => {
    void pollEtfTaskStatus()
  }, 3000)
}

async function syncEtfList(): Promise<void> {
  try {
    syncLoading.value = true
    const res = await axios.post(`${API_BASE}/api/admin/etf/sync-list`, {}, withCollectAuth())
    if (res.data?.success) {
      ElMessage.success('ETF列表同步任务已启动')
      startEtfPolling()
    } else {
      ElMessage.error(res.data?.detail || '同步启动失败')
      syncLoading.value = false
    }
  } catch (err: unknown) {
    ElMessage.error(extractCollectErrorMessage(err, 'ETF列表同步失败'))
    syncLoading.value = false
  }
}

async function startEtfCollection(): Promise<void> {
  if (!form.start_date || !form.end_date) {
    ElMessage.warning('请选择日期范围')
    return
  }

  let etfCodes: string[] | null = null
  if (form.collection_type === 'specified') {
    const text = form.etf_codes_text.trim()
    if (!text) {
      ElMessage.warning('请输入ETF代码')
      return
    }
    etfCodes = parseStockCodes(text)
    if (etfCodes.length === 0) {
      ElMessage.warning('请输入有效的ETF代码')
      return
    }
  }

  try {
    collectLoading.value = true
    const res = await axios.post(
      `${API_BASE}/api/admin/etf/collect`,
      {
        start_date: form.start_date,
        end_date: form.end_date,
        etf_codes: etfCodes,
      },
      withCollectAuth()
    )
    if (res.data?.success) {
      ElMessage.success('ETF行情采集任务已启动')
      startEtfPolling()
    } else {
      ElMessage.error(res.data?.detail || '采集启动失败')
      collectLoading.value = false
    }
  } catch (err: unknown) {
    ElMessage.error(extractCollectErrorMessage(err, 'ETF行情采集失败'))
    collectLoading.value = false
  }
}

function resetForm(): void {
  form.start_date = ''
  form.end_date = ''
  form.collection_type = 'all'
  form.etf_codes_text = ''
}

onMounted(() => {
  void loadEtfStats()
  void pollEtfTaskStatus()
})

onUnmounted(() => {
  stopEtfPolling()
})
</script>

<template>
  <section class="m-collect-section">
    <!-- ETF 统计网格 -->
    <div v-if="etfStats" class="m-etf-stats">
      <div class="m-stat-box">
        <span class="m-stat-val m-num">{{ etfStats.total_funds || 0 }}</span>
        <span class="m-stat-lbl">ETF 总数</span>
      </div>
      <div class="m-stat-box">
        <span class="m-stat-val m-num m-tone-fall">{{ etfStats.active_funds || 0 }}</span>
        <span class="m-stat-lbl">已启用</span>
      </div>
      <div class="m-stat-box">
        <span class="m-stat-val m-num m-tone-brand">{{ etfStats.historical_records || 0 }}</span>
        <span class="m-stat-lbl">历史行情条数</span>
      </div>
      <div class="m-stat-box">
        <span class="m-stat-val m-num m-tone-warn">{{ etfStats.latest_date || '暂无' }}</span>
        <span class="m-stat-lbl">最新日期</span>
      </div>
    </div>

    <!-- ETF 任务状态提示 -->
    <div v-if="etfTaskStatus.is_running" class="m-etf-banner is-running">
      {{ etfTaskStatus.message || 'ETF 任务进行中...' }}
    </div>
    <div
      v-else-if="etfTaskStatus.result"
      class="m-etf-banner"
      :class="(etfTaskStatus.result as any)?.error ? 'is-error' : 'is-success'"
    >
      {{ etfTaskStatus.message || 'ETF 任务已完成' }}
    </div>

    <!-- 第1步：同步ETF列表 -->
    <div class="m-card m-etf-step1">
      <div class="m-form-head">
        <h3 class="m-section-title">第 1 步：同步 ETF 列表</h3>
        <span class="m-form-sub">东方财富</span>
      </div>
      <button
        type="button"
        class="m-btn m-btn--primary"
        :disabled="etfTaskStatus.is_running || syncLoading"
        @click="syncEtfList"
      >
        {{ syncLoading ? '同步中...' : etfTaskStatus.is_running ? '等待任务完成' : '同步 ETF 列表' }}
      </button>
    </div>

    <!-- 第2步：历史行情采集 -->
    <form class="m-card m-collect-form" @submit.prevent="startEtfCollection">
      <div class="m-form-head">
        <h3 class="m-section-title">第 2 步：ETF 历史行情采集</h3>
        <span class="m-form-sub">自动算全量指标</span>
      </div>

      <div class="m-date-grid">
        <label class="m-field">
          <span class="m-field-label">开始日期 <em class="m-req">*</em></span>
          <input v-model="form.start_date" type="date" class="m-input" required />
        </label>
        <label class="m-field">
          <span class="m-field-label">结束日期 <em class="m-req">*</em></span>
          <input v-model="form.end_date" type="date" class="m-input" required />
        </label>
      </div>

      <div class="m-field">
        <span class="m-field-label">采集范围</span>
        <div class="m-seg-row">
          <button
            type="button"
            class="m-seg-btn"
            :class="{ 'is-active': form.collection_type === 'all' }"
            @click="form.collection_type = 'all'"
          >
            全量 ETF
          </button>
          <button
            type="button"
            class="m-seg-btn"
            :class="{ 'is-active': form.collection_type === 'specified' }"
            @click="form.collection_type = 'specified'"
          >
            指定 ETF 代码
          </button>
        </div>
      </div>

      <label v-if="form.collection_type === 'specified'" class="m-field">
        <span class="m-field-label">ETF 代码 <em class="m-req">*</em></span>
        <textarea
          v-model="form.etf_codes_text"
          rows="3"
          class="m-textarea m-code"
          placeholder="510300&#10;159919&#10;512100"
        />
      </label>

      <div v-else class="m-info-box">
        将采集所有已启用 ETF 历史行情，并自动计算 MA/MAVOL/MACD/KDJ/RSI/BOLL/GMS 指标。
      </div>

      <div class="m-form-actions">
        <button type="button" class="m-btn m-action-reset" @click="resetForm">重置</button>
        <button
          type="submit"
          class="m-btn m-btn--primary m-action-submit"
          :disabled="etfTaskStatus.is_running || collectLoading"
        >
          {{ collectLoading ? '启动中...' : etfTaskStatus.is_running ? '等待任务完成' : '开始采集' }}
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

.m-etf-stats {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.m-stat-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 10px 8px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-md);
  background: var(--m-surface);
  text-align: center;
}

.m-stat-val {
  font-size: 16px;
  font-weight: 700;
  color: var(--m-ink);
}

.m-stat-lbl {
  font-size: 11px;
  color: var(--m-muted);
  margin-top: 2px;
}

.m-etf-banner {
  padding: 10px 12px;
  border-radius: var(--m-radius-sm);
  font-size: 13px;
  font-weight: 500;
}

.m-etf-banner.is-running {
  background: var(--m-warn-soft);
  color: var(--m-warn);
}

.m-etf-banner.is-success {
  background: var(--m-fall-soft);
  color: var(--m-fall);
}

.m-etf-banner.is-error {
  background: var(--m-rise-soft);
  color: var(--m-rise);
}

.m-etf-step1 {
  display: flex;
  flex-direction: column;
  gap: 10px;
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

.m-seg-row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px;
  padding: 4px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-md);
  background: var(--m-surface-2);
}

.m-seg-btn {
  min-height: 40px;
  padding: 0 8px;
  border: none;
  border-radius: var(--m-radius-sm);
  background: transparent;
  color: var(--m-muted);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}

.m-seg-btn.is-active {
  background: var(--m-brand);
  color: #ffffff;
  font-weight: 600;
}

.m-input,
.m-textarea {
  width: 100%;
  min-height: 44px;
  padding: 8px 10px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-sm);
  background: var(--m-surface-2);
  color: var(--m-ink);
  font-size: 16px;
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
