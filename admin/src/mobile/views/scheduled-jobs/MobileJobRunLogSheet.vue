<script setup lang="ts">
import { ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { scheduledJobsService, type ScheduledJobRun } from '@/services/scheduledJobs.service'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'

interface Props {
  modelValue: boolean
  runId: string
}

const props = defineProps<Props>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'cancelled'): void
}>()

const STATUS_LABEL: Record<string, string> = {
  pending: '待执行',
  running: '运行中',
  completed: '成功',
  failed: '失败',
  cancelled: '已终止',
  timeout: '超时',
  skipped: '已跳过',
}

const loading = ref(false)
const cancelling = ref(false)
const error = ref('')
const detail = ref<ScheduledJobRun | null>(null)

function statusTag(status?: string | null): 'success' | 'danger' | 'warning' | 'info' {
  if (status === 'completed') return 'success'
  if (status === 'failed' || status === 'timeout') return 'danger'
  if (status === 'running' || status === 'pending') return 'warning'
  return 'info'
}

function formatDuration(ms?: number | null): string {
  if (ms === null || ms === undefined) return '—'
  if (ms < 1000) return `${ms}ms`
  return `${(ms / 1000).toFixed(1)}s`
}

function isRunning(status?: string | null): boolean {
  return status === 'pending' || status === 'running'
}

async function loadDetail(): Promise<void> {
  if (!props.runId) return
  loading.value = true
  error.value = ''
  try {
    detail.value = await scheduledJobsService.getRun(props.runId)
  } catch (e: any) {
    error.value = e?.response?.data?.detail || e?.message || '加载执行日志失败'
  } finally {
    loading.value = false
  }
}

async function handleCancel(): Promise<void> {
  if (!detail.value) return
  try {
    await ElMessageBox.confirm('确认请求强制终止该次任务执行？', '强制终止', { type: 'warning' })
    cancelling.value = true
    await scheduledJobsService.cancelRun(detail.value.run_id)
    ElMessage.success('已发送终止指令')
    emit('cancelled')
    await loadDetail()
  } catch (e: any) {
    if (e !== 'cancel') {
      ElMessage.error(e?.response?.data?.detail || e?.message || '终止失败')
    }
  } finally {
    cancelling.value = false
  }
}

watch(
  () => [props.modelValue, props.runId] as const,
  ([open, id]) => {
    if (open && id) {
      void loadDetail()
    } else if (!open) {
      error.value = ''
    }
  },
  { immediate: true }
)
</script>

<template>
  <MobileBottomSheet
    :model-value="modelValue"
    title="执行日志详情"
    full-height
    @update:model-value="(val) => emit('update:modelValue', val)"
  >
    <div v-if="loading && !detail" class="m-log-state">
      <div class="m-skeleton m-log-sk" />
      <div class="m-skeleton m-log-sk is-tall" />
    </div>

    <div v-else-if="error && !detail" class="m-log-error" role="alert">
      <p class="m-log-error-msg">{{ error }}</p>
      <button type="button" class="m-btn m-btn--primary" @click="loadDetail">重新加载</button>
    </div>

    <div v-else-if="detail" class="m-log-content">
      <div class="m-log-toolbar">
        <button type="button" class="m-btn" :disabled="loading" @click="loadDetail">
          {{ loading ? '刷新中…' : '刷新日志' }}
        </button>
        <button
          v-if="isRunning(detail.status)"
          type="button"
          class="m-btn m-btn--danger"
          :disabled="cancelling"
          @click="handleCancel"
        >
          {{ cancelling ? '终止中…' : '强制终止' }}
        </button>
      </div>

      <dl class="m-log-kv">
        <dt>任务</dt>
        <dd>{{ detail.job_name || detail.job_key || detail.job_id }}</dd>
        <dt>Run ID</dt>
        <dd class="m-code">{{ detail.run_id }}</dd>
        <dt>状态</dt>
        <dd>
          <el-tag size="small" :type="statusTag(detail.status)">
            {{ STATUS_LABEL[detail.status] || detail.status }}
          </el-tag>
        </dd>
        <dt>节点 / PID</dt>
        <dd class="m-num">{{ detail.owner_node }} · {{ detail.worker_pid ?? '—' }}</dd>
        <dt>触发来源</dt>
        <dd>{{ detail.trigger_source }}</dd>
        <dt>开始时间</dt>
        <dd class="m-num">{{ detail.started_at || '—' }}</dd>
        <dt>耗时</dt>
        <dd class="m-num">{{ formatDuration(detail.duration_ms) }}</dd>
        <dt>摘要 / 错误</dt>
        <dd>{{ detail.error_message || detail.summary || '—' }}</dd>
      </dl>

      <div class="m-log-section">
        <h4 class="m-log-heading">参数快照</h4>
        <pre class="m-log-pre is-small">{{ JSON.stringify(detail.params_snapshot || {}, null, 2) }}</pre>
      </div>

      <div class="m-log-section">
        <h4 class="m-log-heading">尾部日志（最多 32KB）</h4>
        <pre class="m-log-pre">{{ detail.log_tail || '暂无日志输出' }}</pre>
      </div>
    </div>
  </MobileBottomSheet>
</template>

<style scoped>
.m-log-content,
.m-log-state {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.m-log-sk {
  height: 76px;
}

.m-log-sk.is-tall {
  height: 240px;
}

.m-log-error {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 24px 12px;
  border-radius: var(--m-radius-md);
  border: 1px solid var(--m-rise);
  background: var(--m-rise-soft);
  text-align: center;
}

.m-log-error-msg {
  margin: 0;
  font-size: 13px;
  color: var(--m-rise);
}

.m-log-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
}

.m-log-toolbar .m-btn {
  flex: 1 1 0;
}

.m-log-kv {
  display: grid;
  grid-template-columns: 82px 1fr;
  gap: 6px 10px;
  margin: 0;
  padding: 10px 12px;
  border-radius: var(--m-radius-md);
  border: 1px solid var(--m-divider);
  background: var(--m-surface-2);
  font-size: 13px;
}

.m-log-kv dt {
  color: var(--m-muted);
}

.m-log-kv dd {
  margin: 0;
  word-break: break-all;
}

.m-log-section {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.m-log-heading {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--m-ink);
}

.m-log-pre {
  margin: 0;
  padding: 10px 12px;
  border-radius: var(--m-radius-sm);
  background: #111827;
  color: #e5e7eb;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 320px;
  overflow: auto;
}

.m-log-pre.is-small {
  max-height: 130px;
}
</style>
