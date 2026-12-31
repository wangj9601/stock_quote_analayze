<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  collectionWorkflowService,
  type WorkflowNodeRun,
  type WorkflowRun,
} from '@/services/collectionWorkflow.service'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'

interface Props {
  modelValue: boolean
  runId: string
}

const props = defineProps<Props>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'updated'): void
}>()

const STATUS_LABEL: Record<string, string> = {
  pending: '待执行',
  running: '运行中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
  skipped: '已跳过',
}

const loading = ref(false)
const error = ref('')
const detail = ref<WorkflowRun | null>(null)
const actionKey = ref<string | null>(null)

const sortedNodeRuns = computed<WorkflowNodeRun[]>(() => {
  const list = detail.value?.node_runs || []
  return [...list].sort((a, b) => a.order_index - b.order_index)
})

const isRunActive = computed(() => {
  const st = detail.value?.status
  return st === 'running' || st === 'pending'
})

const isRunFailedOrCancelled = computed(() => {
  const st = detail.value?.status
  return st === 'failed' || st === 'cancelled'
})

function statusTag(status?: string | null): 'success' | 'warning' | 'danger' | 'info' {
  if (status === 'completed' || status === 'skipped') return 'success'
  if (status === 'running' || status === 'pending') return 'warning'
  if (status === 'failed' || status === 'cancelled') return 'danger'
  return 'info'
}

function formatTime(v?: string | null): string {
  if (!v) return '—'
  return v.replace('T', ' ').slice(0, 19)
}

function extractError(e: any, fallback: string): string {
  return e?.response?.data?.detail || e?.message || fallback
}

function canRestartNode(run: WorkflowRun, nr: WorkflowNodeRun): boolean {
  if (run.status === 'running' || run.status === 'pending') {
    return nr.status === 'running' || run.current_node_index === nr.order_index
  }
  return false
}

function canRerunNode(run: WorkflowRun, nr: WorkflowNodeRun): boolean {
  return (run.status === 'failed' || run.status === 'cancelled') && nr.status === 'failed'
}

async function loadDetail(): Promise<void> {
  if (!props.runId) return
  loading.value = true
  error.value = ''
  try {
    const res = await collectionWorkflowService.getRun(props.runId)
    detail.value = res.data || null
  } catch (e: any) {
    error.value = extractError(e, '加载运行详情失败')
  } finally {
    loading.value = false
  }
}

async function handleCancelRun(): Promise<void> {
  const run = detail.value
  if (!run) return
  try {
    await ElMessageBox.confirm(
      '确认取消本次采集流程运行？正在执行的节点将被终止。',
      '取消运行',
      { type: 'warning', confirmButtonText: '确认取消', cancelButtonText: '返回' }
    )
  } catch {
    return
  }

  actionKey.value = 'cancel'
  try {
    await collectionWorkflowService.cancelRun(run.run_id)
    ElMessage.success('已请求取消')
    emit('updated')
    await loadDetail()
  } catch (e: any) {
    ElMessage.error(extractError(e, '取消失败'))
  } finally {
    actionKey.value = null
  }
}

async function handleRerunFailed(orderIndex?: number): Promise<void> {
  const run = detail.value
  if (!run) return
  const msg =
    orderIndex == null
      ? '确认只重新执行失败节点？不会继续执行其他采集节点。'
      : `确认只重新执行第 ${orderIndex + 1} 个失败节点？不会继续执行其他采集节点。`
  try {
    await ElMessageBox.confirm(msg, '重跑失败节点', {
      type: 'warning',
      confirmButtonText: '重跑',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }

  actionKey.value = orderIndex == null ? 'rerun' : `rerun:${orderIndex}`
  try {
    await collectionWorkflowService.rerunFailedNode(run.run_id, orderIndex)
    ElMessage.success('已开始单独重跑失败节点')
    emit('updated')
    await loadDetail()
  } catch (e: any) {
    ElMessage.error(extractError(e, '重跑失败'))
  } finally {
    actionKey.value = null
  }
}

async function handleRestartNode(orderIndex: number): Promise<void> {
  const run = detail.value
  if (!run) return
  try {
    await ElMessageBox.confirm(
      `确认强制停止并重跑第 ${orderIndex + 1} 个环节？将立即终止当前节点进程，然后重新执行该节点并继续后续环节。`,
      '重启节点',
      { type: 'warning', confirmButtonText: '强制重启', cancelButtonText: '取消' }
    )
  } catch {
    return
  }

  actionKey.value = `restart:${orderIndex}`
  try {
    await collectionWorkflowService.restartNode(run.run_id, orderIndex)
    ElMessage.success('已强制停止该环节，即将重跑')
    emit('updated')
    await loadDetail()
  } catch (e: any) {
    ElMessage.error(extractError(e, '重启节点失败'))
  } finally {
    actionKey.value = null
  }
}

watch(
  () => [props.modelValue, props.runId] as const,
  ([open, id]) => {
    if (open && id) {
      detail.value = null
      void loadDetail()
    } else if (!open) {
      error.value = ''
    }
  },
  { immediate: true }
)

defineExpose({ loadDetail })
</script>

<template>
  <MobileBottomSheet
    :model-value="modelValue"
    title="运行详情"
    full-height
    @update:model-value="(val) => emit('update:modelValue', val)"
  >
    <div v-if="loading && !detail" class="m-wf-sheet-state" aria-busy="true">
      <div class="m-skeleton m-wf-sk" />
      <div class="m-skeleton m-wf-sk is-tall" />
    </div>

    <div v-else-if="error && !detail" class="m-wf-sheet-error" role="alert">
      <p class="m-wf-sheet-error-title">加载运行详情失败</p>
      <p class="m-wf-sheet-error-msg">{{ error }}</p>
      <button type="button" class="m-btn m-btn--primary" @click="loadDetail">重新加载</button>
    </div>

    <div v-else-if="detail" class="m-wf-sheet-body">
      <div v-if="error" class="m-wf-inline-error" role="alert">
        <span>{{ error }}</span>
        <button type="button" class="m-btn m-btn--ghost" @click="loadDetail">重试</button>
      </div>

      <div class="m-wf-sheet-toolbar">
        <button type="button" class="m-btn" :disabled="loading" @click="loadDetail">
          {{ loading ? '刷新中…' : '手动刷新' }}
        </button>
      </div>

      <section class="m-wf-detail-meta">
        <div class="m-wf-detail-head">
          <strong class="m-wf-detail-name">{{ detail.workflow_name || '未命名流程' }}</strong>
          <el-tag size="small" :type="statusTag(detail.status)">
            {{ STATUS_LABEL[detail.status] || detail.status }}
          </el-tag>
        </div>
        <p class="m-wf-meta-line m-code">Run ID: {{ detail.run_id }}</p>
        <p class="m-wf-meta-line m-num">
          来源：{{ detail.trigger_source }} · {{ formatTime(detail.started_at) }}
          <template v-if="detail.finished_at"> → {{ formatTime(detail.finished_at) }}</template>
        </p>
        <p v-if="detail.error_message" class="m-wf-error-text">{{ detail.error_message }}</p>
      </section>

      <section class="m-wf-timeline-sec" aria-label="节点执行时间线">
        <h3 class="m-wf-sec-title">节点执行时间线</h3>
        <div v-if="sortedNodeRuns.length" class="m-wf-timeline">
          <article
            v-for="nr in sortedNodeRuns"
            :key="nr.id ?? `${nr.node_key}-${nr.order_index}`"
            class="m-wf-tl-item"
          >
            <span class="m-wf-tl-dot" :class="`is-${statusTag(nr.status)}`" aria-hidden="true" />
            <div class="m-wf-tl-card">
              <div class="m-wf-tl-head">
                <div class="m-wf-tl-title">
                  <span class="m-wf-tl-ord m-num">#{{ nr.order_index + 1 }}</span>
                  <span class="m-wf-tl-key m-code">{{ nr.node_key }}</span>
                </div>
                <div class="m-wf-tl-badges">
                  <span class="m-wf-tl-pct m-num">{{ nr.progress ?? 0 }}%</span>
                  <el-tag size="small" :type="statusTag(nr.status)">
                    {{ STATUS_LABEL[nr.status] || nr.status }}
                  </el-tag>
                </div>
              </div>

              <div class="m-wf-tl-time m-num">
                开始 {{ formatTime(nr.started_at) }}
                <template v-if="nr.finished_at"> · 结束 {{ formatTime(nr.finished_at) }}</template>
              </div>

              <p v-if="nr.message" class="m-wf-tl-msg">{{ nr.message }}</p>
              <p v-if="nr.error" class="m-wf-error-text">{{ nr.error }}</p>

              <div
                v-if="canRestartNode(detail, nr) || canRerunNode(detail, nr)"
                class="m-wf-tl-actions"
              >
                <button
                  v-if="canRestartNode(detail, nr)"
                  type="button"
                  class="m-btn m-wf-node-btn"
                  :disabled="actionKey !== null"
                  @click="handleRestartNode(nr.order_index)"
                >
                  {{ actionKey === `restart:${nr.order_index}` ? '重启中…' : '重启节点' }}
                </button>
                <button
                  v-if="canRerunNode(detail, nr)"
                  type="button"
                  class="m-btn m-wf-node-btn"
                  :disabled="actionKey !== null"
                  @click="handleRerunFailed(nr.order_index)"
                >
                  {{ actionKey === `rerun:${nr.order_index}` ? '重跑中…' : '重跑失败节点' }}
                </button>
              </div>
            </div>
          </article>
        </div>
        <p v-else class="m-wf-empty-tl">暂无节点执行记录</p>
      </section>
    </div>

    <template v-if="detail && (isRunActive || isRunFailedOrCancelled)" #footer>
      <div class="m-wf-sheet-footer">
        <button
          v-if="isRunActive"
          type="button"
          class="m-btn m-btn--danger"
          :disabled="actionKey !== null"
          @click="handleCancelRun"
        >
          {{ actionKey === 'cancel' ? '取消中…' : '取消运行' }}
        </button>
        <button
          v-if="isRunFailedOrCancelled"
          type="button"
          class="m-btn m-btn--primary"
          :disabled="actionKey !== null"
          @click="handleRerunFailed()"
        >
          {{ actionKey === 'rerun' ? '重跑中…' : '重跑失败节点' }}
        </button>
      </div>
    </template>
  </MobileBottomSheet>
</template>

<style scoped>
.m-wf-sheet-state,
.m-wf-sheet-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.m-wf-sk {
  height: 88px;
}

.m-wf-sk.is-tall {
  height: 240px;
}

.m-wf-sheet-error {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 24px 12px;
  border-radius: var(--m-radius-md);
  border: 1px solid var(--m-rise);
  background: var(--m-rise-soft);
  text-align: center;
}

.m-wf-sheet-error-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--m-rise);
}

.m-wf-sheet-error-msg {
  margin: 0;
  font-size: 13px;
  color: var(--m-ink);
  word-break: break-word;
}

.m-wf-inline-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-rise);
  background: var(--m-rise-soft);
  color: var(--m-rise);
  font-size: 12px;
}

.m-wf-sheet-toolbar .m-btn {
  width: 100%;
}

.m-wf-detail-meta {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border-radius: var(--m-radius-md);
  border: 1px solid var(--m-divider);
  background: var(--m-surface-2);
}

.m-wf-detail-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-wf-detail-name {
  font-size: 15px;
  color: var(--m-ink);
  word-break: break-word;
}

.m-wf-meta-line {
  margin: 0;
  font-size: 12px;
  color: var(--m-muted);
  word-break: break-all;
}

.m-wf-error-text {
  margin: 0;
  font-size: 12px;
  line-height: 1.45;
  color: var(--m-rise);
  word-break: break-word;
}

.m-wf-timeline-sec {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.m-wf-sec-title {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--m-muted);
}

.m-wf-timeline {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-left: 18px;
}

.m-wf-timeline::before {
  content: '';
  position: absolute;
  left: 6px;
  top: 8px;
  bottom: 8px;
  width: 2px;
  background: var(--m-divider);
}

.m-wf-tl-item {
  position: relative;
}

.m-wf-tl-dot {
  position: absolute;
  left: -17px;
  top: 14px;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  border: 2px solid var(--m-surface);
  background: var(--m-muted);
}

.m-wf-tl-dot.is-success {
  background: var(--m-fall);
}

.m-wf-tl-dot.is-warning {
  background: var(--m-warn);
}

.m-wf-tl-dot.is-danger {
  background: var(--m-rise);
}

.m-wf-tl-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border-radius: var(--m-radius-md);
  border: 1px solid var(--m-border);
  background: var(--m-surface);
}

.m-wf-tl-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.m-wf-tl-title {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1 1 auto;
}

.m-wf-tl-ord {
  font-size: 12px;
  font-weight: 700;
  color: var(--m-brand);
  flex-shrink: 0;
}

.m-wf-tl-key {
  font-size: 13px;
  font-weight: 600;
  color: var(--m-ink);
  word-break: break-all;
}

.m-wf-tl-badges {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.m-wf-tl-pct {
  font-size: 12px;
  font-weight: 600;
  color: var(--m-muted);
}

.m-wf-tl-time {
  font-size: 12px;
  color: var(--m-muted);
}

.m-wf-tl-msg {
  margin: 0;
  font-size: 12px;
  line-height: 1.45;
  color: var(--m-ink);
  word-break: break-word;
}

.m-wf-tl-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding-top: 2px;
}

.m-wf-node-btn {
  min-height: 44px;
  padding: 0 12px;
  font-size: 13px;
  border-color: var(--m-warn);
  color: var(--m-warn);
  background: var(--m-warn-soft);
}

.m-wf-empty-tl {
  margin: 0;
  padding: 16px;
  text-align: center;
  font-size: 13px;
  color: var(--m-muted);
  border: 1px dashed var(--m-border);
  border-radius: var(--m-radius-md);
}

.m-wf-sheet-footer {
  display: flex;
  gap: 8px;
}

.m-wf-sheet-footer .m-btn {
  flex: 1 1 0;
}
</style>
