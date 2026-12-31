<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import axios from 'axios'
import { ElMessage } from 'element-plus'
import { API_BASE } from '@/config/api'
import {
  extractCollectErrorMessage,
  withCollectAuth,
} from '@/composables/useDataCollect'

const props = defineProps<{
  market: 'CN' | 'HK'
  currentTaskIsRunning: boolean
}>()

const emit = defineEmits<{
  (e: 'started'): void
}>()

const form = reactive({
  collection_type: 'single' as 'single' | 'all',
  stock_code: '',
})
const loading = ref(false)

watch(
  () => props.market,
  () => {
    form.collection_type = 'single'
    form.stock_code = ''
  }
)

function resetForm(): void {
  form.collection_type = 'single'
  form.stock_code = ''
}

async function submitRealtime(): Promise<void> {
  const code = form.stock_code.trim()
  if (form.collection_type === 'single' && !code) {
    ElMessage.error(props.market === 'HK' ? '请输入港股代码' : '请输入股票代码')
    return
  }

  try {
    loading.value = true
    const payload = {
      market: props.market,
      stock_codes: form.collection_type === 'single' ? [code] : [],
      full_collection_mode: form.collection_type === 'all',
    }
    const res = await axios.post(
      `${API_BASE}/api/data-collection/realtime`,
      payload,
      withCollectAuth()
    )
    if (res.data?.status === 'started') {
      ElMessage.success(props.market === 'HK' ? '港股实时采集任务已启动' : 'A股实时采集任务已启动')
      emit('started')
    }
  } catch (err: unknown) {
    ElMessage.error(extractCollectErrorMessage(err, '启动失败'))
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <form class="m-card m-collect-form" @submit.prevent="submitRealtime">
    <div class="m-form-head">
      <h3 class="m-section-title">
        {{ market === 'HK' ? '港股实时数据采集' : 'A股实时数据采集' }}
      </h3>
      <span class="m-form-sub">
        {{ market === 'HK' ? 'stock_realtime_quote_hk' : 'stock_realtime_quote' }}
      </span>
    </div>

    <div class="m-field">
      <span class="m-field-label">股票选择</span>
      <div class="m-seg-row">
        <button
          type="button"
          class="m-seg-btn"
          :class="{ 'is-active': form.collection_type === 'single' }"
          @click="form.collection_type = 'single'"
        >
          单个股票采集
        </button>
        <button
          type="button"
          class="m-seg-btn"
          :class="{ 'is-active': form.collection_type === 'all' }"
          @click="form.collection_type = 'all'"
        >
          全量股票采集
        </button>
      </div>
    </div>

    <label v-if="form.collection_type === 'single'" class="m-field">
      <span class="m-field-label">
        {{ market === 'HK' ? '港股代码（5位数字）' : '股票代码' }} <em class="m-req">*</em>
      </span>
      <input
        v-model="form.stock_code"
        type="text"
        inputmode="numeric"
        class="m-input m-code"
        :placeholder="market === 'HK' ? '例如：00700' : '例如：000001'"
      />
    </label>

    <div v-else class="m-info-box">
      {{ market === 'HK' ? '将采集并更新全部港股实时行情数据。' : '将采集并更新全部A股实时行情数据。' }}
    </div>

    <div class="m-form-actions">
      <button type="button" class="m-btn m-action-reset" @click="resetForm">重置</button>
      <button
        type="submit"
        class="m-btn m-btn--primary m-action-submit"
        :disabled="currentTaskIsRunning || loading"
      >
        {{ loading ? '启动中...' : currentTaskIsRunning ? '等待当前任务完成' : '开始采集' }}
      </button>
    </div>
  </form>
</template>

<style scoped>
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

.m-input {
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
