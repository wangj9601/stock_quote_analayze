<script setup lang="ts">
import { inject, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  collectionWorkflowService,
  type CollectionWorkflow,
  type WorkflowRun,
} from '@/services/collectionWorkflow.service'
import { setStoredUiMode, toDesktopAppPath } from '@/utils/viewportRouter'
import MobileCardList from '@/mobile/components/MobileCardList.vue'
import MobileWorkflowRunSheet from '@/mobile/views/workflows/MobileWorkflowRunSheet.vue'

type SegmentTab = 'list' | 'runs'

const RUN_POLL_INTERVAL_MS = 30_000

const route = useRoute()
const router = useRouter()
const injectedSwitchToDesktop = inject<(() => void) | undefined>('mobileSwitchToDesktop', undefined)

const hintDismissed = ref(false)
const activeTab = ref<SegmentTab>('list')

const loadingList = ref(false)
const listError = ref('')
const workflows = ref<CollectionWorkflow[]>([])
const togglingId = ref<number | null>(null)
const runningId = ref<number | null>(null)
const duplicatingId = ref<number | null>(null)
const deletingId = ref<number | null>(null)

const loadingRuns = ref(false)
const runsError = ref('')
const runs = ref<WorkflowRun[]>([])
const runFilterWf = ref<number | undefined>(undefined)

const sheetOpen = ref(false)
const sheetRunId = ref('')
const runSheetRef = ref<InstanceType<typeof MobileWorkflowRunSheet> | null>(null)

let pollTimer: number | null = null

function handleSwitchDesktop(): void {
  if (injectedSwitchToDesktop) {
    injectedSwitchToDesktop()
    return
  }
  setStoredUiMode('desktop')
  void router.replace({
    path: toDesktopAppPath(route.path),
    query: route.query,
    hash: route.hash,
  })
}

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

function cronSummary(wf: CollectionWorkflow): string {
  if (wf.trigger_type !== 'cron') return '手动触发'
  const dow = wf.cron_dow || '*'
  const hour = wf.cron_hour ?? '*'
  const minute = String(wf.cron_minute ?? 0).padStart(2, '0')
  return `定时 ${dow} ${hour}:${minute}`
}

function extractError(e: any, fallback: string): string {
  return e?.response?.data?.detail || e?.message || fallback
}

async function loadWorkflows(): Promise<void> {
  loadingList.value = true
  listError.value = ''
  try {
    const res = await collectionWorkflowService.listWorkflows()
    workflows.value = res.data || []
  } catch (e: any) {
    listError.value = extractError(e, '加载流程失败')
  } finally {
    loadingList.value = false
  }
}

async function loadRuns(silent = false): Promise<void> {
  if (!silent) {
    loadingRuns.value = true
    runsError.value = ''
  }
  try {
    const res = await collectionWorkflowService.listRuns(runFilterWf.value)
    runs.value = res.data || []
    if (silent) {
      runsError.value = ''
    }
  } catch (e: any) {
    if (!silent || !runs.value.length) {
      runsError.value = extractError(e, '加载运行记录失败')
    }
  } finally {
    if (!silent) {
      loadingRuns.value = false
    }
  }
}

async function refreshCurrent(): Promise<void> {
  if (activeTab.value === 'list') {
    await loadWorkflows()
  } else {
    await loadRuns()
  }
}

function switchTab(tab: SegmentTab): void {
  activeTab.value = tab
  if (tab === 'runs') {
    void loadRuns()
  }
}

async function toggleEnabled(wf: CollectionWorkflow, nextVal: boolean): Promise<void> {
  togglingId.value = wf.id
  try {
    await collectionWorkflowService.updateWorkflow(wf.id, { enabled: nextVal })
    wf.enabled = nextVal
    ElMessage.success(nextVal ? '已启用' : '已停用')
  } catch (e: any) {
    ElMessage.error(extractError(e, '更新启用状态失败'))
  } finally {
    togglingId.value = null
  }
}

async function handleRunWorkflow(wf: CollectionWorkflow): Promise<void> {
  runningId.value = wf.id
  try {
    const res = await collectionWorkflowService.runWorkflow(wf.id)
    const runId = res.data.run_id
    ElMessage.success(`已启动：${runId}`)
    runFilterWf.value = wf.id
    activeTab.value = 'runs'
    await loadRuns()
    openRunDetail(runId)
    startPolling()
  } catch (e: any) {
    ElMessage.error(extractError(e, '启动失败'))
  } finally {
    runningId.value = null
  }
}

async function handleDuplicateWorkflow(wf: CollectionWorkflow): Promise<void> {
  duplicatingId.value = wf.id
  try {
    await collectionWorkflowService.duplicateWorkflow(wf.id)
    ElMessage.success('已复制')
    await loadWorkflows()
  } catch (e: any) {
    ElMessage.error(extractError(e, '复制失败'))
  } finally {
    duplicatingId.value = null
  }
}

async function handleDeleteWorkflow(wf: CollectionWorkflow): Promise<void> {
  try {
    await ElMessageBox.confirm(`确认删除流程「${wf.name}」？`, '删除确认', {
      type: 'warning',
      confirmButtonText: '确认删除',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }

  deletingId.value = wf.id
  try {
    await collectionWorkflowService.deleteWorkflow(wf.id)
    ElMessage.success('已删除')
    await loadWorkflows()
  } catch (e: any) {
    ElMessage.error(extractError(e, '删除失败'))
  } finally {
    deletingId.value = null
  }
}

function jumpToWorkflowRuns(wf: CollectionWorkflow): void {
  runFilterWf.value = wf.id
  activeTab.value = 'runs'
  void loadRuns()
}

function openRunDetail(runId: string): void {
  sheetRunId.value = runId
  sheetOpen.value = true
}

function startPolling(): void {
  stopPolling()
  pollTimer = window.setInterval(async () => {
    if (activeTab.value !== 'runs') return
    const targetRunId = sheetOpen.value ? sheetRunId.value : ''
    const prevStatus = targetRunId
      ? runs.value.find((r) => r.run_id === targetRunId)?.status
      : undefined
    await loadRuns(true)
    if (targetRunId) {
      const nextStatus = runs.value.find((r) => r.run_id === targetRunId)?.status
      const wasActive = prevStatus === 'running' || prevStatus === 'pending'
      const isNowActive = nextStatus === 'running' || nextStatus === 'pending'
      if (wasActive || isNowActive) {
        await runSheetRef.value?.loadDetail()
      }
    }
  }, RUN_POLL_INTERVAL_MS)
}

function stopPolling(): void {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
}

onMounted(async () => {
  await Promise.all([loadWorkflows(), loadRuns()])
  startPolling()
})

onUnmounted(() => {
  stopPolling()
})
</script>

<template>
  <div class="m-page m-workflows-page">
    <div v-if="!hintDismissed" class="m-wf-hint" role="note">
      <span class="m-wf-hint-text">复杂流程节点编排建议切换桌面版</span>
      <div class="m-wf-hint-actions">
        <button type="button" class="m-wf-hint-switch" @click="handleSwitchDesktop">
          切换桌面版
        </button>
        <button
          type="button"
          class="m-wf-hint-close"
          aria-label="关闭提示"
          @click="hintDismissed = true"
        >
          &times;
        </button>
      </div>
    </div>

    <div class="m-wf-toolbar">
      <div class="m-wf-seg" role="tablist" aria-label="采集流程视图切换">
        <button
          type="button"
          role="tab"
          class="m-wf-seg-btn"
          :class="{ 'is-active': activeTab === 'list' }"
          :aria-selected="activeTab === 'list'"
          @click="switchTab('list')"
        >
          流程列表
        </button>
        <button
          type="button"
          role="tab"
          class="m-wf-seg-btn"
          :class="{ 'is-active': activeTab === 'runs' }"
          :aria-selected="activeTab === 'runs'"
          @click="switchTab('runs')"
        >
          运行监控
        </button>
      </div>

      <button
        type="button"
        class="m-btn m-wf-refresh-btn"
        :disabled="activeTab === 'list' ? loadingList : loadingRuns"
        @click="refreshCurrent"
      >
        刷新
      </button>
    </div>

    <MobileCardList
      v-if="activeTab === 'list'"
      :loading="loadingList"
      :error="listError"
      :empty="!workflows.length"
      empty-text="暂无采集流程"
      @retry="loadWorkflows"
    >
      <article v-for="wf in workflows" :key="wf.id" class="m-card m-wf-card">
        <div class="m-wf-card-head">
          <div class="m-wf-card-title-wrap">
            <h3 class="m-wf-card-title">{{ wf.name }}</h3>
            <p class="m-wf-card-desc">{{ wf.description || '暂无流程说明' }}</p>
          </div>
          <el-tag
            size="small"
            :type="wf.trigger_type === 'cron' ? 'warning' : 'info'"
          >
            {{ wf.trigger_type === 'cron' ? '定时' : '手动' }}
          </el-tag>
        </div>

        <div class="m-wf-card-meta">
          <span class="m-wf-meta-chip m-num">{{ cronSummary(wf) }}</span>
          <span class="m-wf-meta-chip m-num">{{ wf.node_count ?? wf.nodes?.length ?? 0 }} 个节点</span>
          <span class="m-wf-meta-chip m-num">
            最近：
            <template v-if="wf.last_run">
              <el-tag size="small" :type="statusTag(wf.last_run.status)">
                {{ wf.last_run.status }}
              </el-tag>
            </template>
            <template v-else>暂无</template>
          </span>
        </div>

        <div class="m-wf-card-actions">
          <div class="m-wf-switch-wrap">
            <el-switch
              :model-value="wf.enabled"
              :loading="togglingId === wf.id"
              @change="(val: boolean) => toggleEnabled(wf, val)"
            />
            <span>{{ wf.enabled ? '已启用' : '已停用' }}</span>
          </div>

          <button
            type="button"
            class="m-btn m-btn--primary m-wf-action-btn"
            :disabled="runningId === wf.id"
            @click="handleRunWorkflow(wf)"
          >
            {{ runningId === wf.id ? '启动中…' : '立即运行' }}
          </button>

          <button
            type="button"
            class="m-btn m-wf-action-btn"
            :disabled="duplicatingId === wf.id"
            @click="handleDuplicateWorkflow(wf)"
          >
            复制
          </button>

          <button
            type="button"
            class="m-btn m-wf-action-btn"
            @click="jumpToWorkflowRuns(wf)"
          >
            运行记录
          </button>

          <button
            type="button"
            class="m-btn m-btn--danger m-wf-action-btn"
            :disabled="deletingId === wf.id"
            @click="handleDeleteWorkflow(wf)"
          >
            删除
          </button>
        </div>
      </article>
    </MobileCardList>

    <template v-else>
      <div class="m-wf-filter-row">
        <el-select
          v-model="runFilterWf"
          clearable
          placeholder="按流程筛选"
          class="m-wf-filter-select"
          @change="() => loadRuns()"
        >
          <el-option v-for="w in workflows" :key="w.id" :label="w.name" :value="w.id" />
        </el-select>
      </div>

      <MobileCardList
        :loading="loadingRuns"
        :error="runsError"
        :empty="!runs.length"
        empty-text="暂无运行记录"
        @retry="() => loadRuns()"
      >
        <div
          v-for="run in runs"
          :key="run.run_id"
          role="button"
          tabindex="0"
          class="m-card m-wf-run-card"
          @click="openRunDetail(run.run_id)"
          @keydown.enter.prevent="openRunDetail(run.run_id)"
          @keydown.space.prevent="openRunDetail(run.run_id)"
        >
          <div class="m-wf-card-head">
            <div class="m-wf-card-title-wrap">
              <h3 class="m-wf-card-title">{{ run.workflow_name || '未命名流程' }}</h3>
              <p class="m-wf-run-id m-code">{{ run.run_id }}</p>
            </div>
            <el-tag size="small" :type="statusTag(run.status)">{{ run.status }}</el-tag>
          </div>

          <div class="m-wf-run-meta m-num">
            <span>来源：{{ run.trigger_source }}</span>
            <span>开始：{{ formatTime(run.started_at) }}</span>
            <span v-if="run.finished_at">结束：{{ formatTime(run.finished_at) }}</span>
          </div>

          <p v-if="run.error_message" class="m-wf-run-error">{{ run.error_message }}</p>
        </div>
      </MobileCardList>
    </template>

    <MobileWorkflowRunSheet
      ref="runSheetRef"
      v-model="sheetOpen"
      :run-id="sheetRunId"
      @updated="() => loadRuns()"
    />
  </div>
</template>

<style scoped>
.m-workflows-page {
  gap: 10px;
  padding-bottom: 20px;
}

.m-wf-hint {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 4px 6px 4px 10px;
  border-radius: var(--m-radius-md);
  border: 1px solid var(--m-border);
  background: var(--m-accent-soft);
  color: var(--m-ink);
}

.m-wf-hint-text {
  flex: 1 1 auto;
  min-width: 0;
  font-size: 12px;
  line-height: 1.4;
}

.m-wf-hint-actions {
  display: flex;
  align-items: center;
  gap: 2px;
  flex-shrink: 0;
}

.m-wf-hint-switch {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 44px;
  padding: 0 10px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-brand);
  background: var(--m-surface);
  color: var(--m-brand);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
}

.m-wf-hint-close {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 44px;
  min-height: 44px;
  padding: 0;
  border: none;
  background: transparent;
  color: var(--m-muted);
  font-size: 20px;
  line-height: 1;
  cursor: pointer;
}

.m-wf-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
}

.m-wf-seg {
  flex: 1 1 auto;
  min-width: 0;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  padding: 3px;
  border-radius: var(--m-radius-md);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
}

.m-wf-seg-btn {
  min-height: 44px;
  border: none;
  border-radius: var(--m-radius-sm);
  background: transparent;
  color: var(--m-muted);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
}

.m-wf-seg-btn.is-active {
  background: var(--m-brand);
  color: #ffffff;
  font-weight: 600;
}

.m-wf-refresh-btn {
  flex-shrink: 0;
}

.m-wf-card,
.m-wf-run-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-wf-run-card {
  cursor: pointer;
}

.m-wf-run-card:active {
  background: var(--m-surface-2);
}

.m-wf-card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.m-wf-card-title-wrap {
  flex: 1 1 auto;
  min-width: 0;
}

.m-wf-card-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--m-ink);
  word-break: break-word;
}

.m-wf-card-desc,
.m-wf-run-id {
  margin: 4px 0 0;
  font-size: 12px;
  line-height: 1.4;
  color: var(--m-muted);
  word-break: break-word;
}

.m-wf-card-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.m-wf-meta-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 8px;
  border-radius: var(--m-radius-sm);
  background: var(--m-surface-2);
  border: 1px solid var(--m-divider);
  font-size: 12px;
  color: var(--m-muted);
}

.m-wf-card-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--m-divider);
}

.m-wf-switch-wrap {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 44px;
  padding: 0 8px 0 2px;
  font-size: 12px;
  color: var(--m-muted);
}

.m-wf-action-btn {
  min-height: 44px;
  padding: 0 12px;
  font-size: 13px;
}

.m-wf-filter-row {
  display: flex;
}

.m-wf-filter-select {
  width: 100%;
}

.m-wf-filter-select :deep(.el-select__wrapper) {
  min-height: 44px;
}

.m-wf-filter-select :deep(.el-select__placeholder),
.m-wf-filter-select :deep(.el-select__selected-item) {
  font-size: 16px;
}

.m-wf-run-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
  font-size: 12px;
  color: var(--m-muted);
}

.m-wf-run-error {
  margin: 0;
  padding: 6px 8px;
  border-radius: var(--m-radius-sm);
  background: var(--m-rise-soft);
  color: var(--m-rise);
  font-size: 12px;
  line-height: 1.45;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}
</style>
