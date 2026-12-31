<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  scheduledJobsService,
  type BuiltinHandlerMeta,
  type JobSummary,
  type ScheduledJob,
  type ScheduledJobRun,
  type SchedulerNode,
} from '@/services/scheduledJobs.service'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import MobileCardList from '@/mobile/components/MobileCardList.vue'
import MobileFilterBar, { type MobileFilterQuickItem } from '@/mobile/components/MobileFilterBar.vue'
import MobileStatStrip, { type MobileStatItem } from '@/mobile/components/MobileStatStrip.vue'
import MobileJobEditSheet, { type JobEditSeed } from '@/mobile/views/scheduled-jobs/MobileJobEditSheet.vue'
import MobileJobRunLogSheet from '@/mobile/views/scheduled-jobs/MobileJobRunLogSheet.vue'

type MainTab = 'jobs' | 'runs' | 'handlers'

const CATEGORY_LABEL: Record<string, string> = {
  market: '行情',
  kline: 'K线',
  strategy: '策略',
  news: '资讯',
  notify: '推送',
  maintain: '维护',
  script: '脚本',
  daemon: '常驻',
}

const STATUS_LABEL: Record<string, string> = {
  pending: '待执行',
  running: '运行中',
  completed: '成功',
  failed: '失败',
  cancelled: '已终止',
  timeout: '超时',
  skipped: '已跳过',
}

const QUICK_FILTERS: MobileFilterQuickItem[] = [
  { value: 'all', label: '全部' },
  { value: 'running', label: '运行中' },
  { value: 'enabled', label: '已启用' },
  { value: 'conflict', label: '流程冲突' },
]

const PAGE_SIZE = 20

const activeTab = ref<MainTab>('jobs')
const loadingOverview = ref(false)
const overviewError = ref('')
const loadingJobs = ref(false)
const jobsError = ref('')
const loadingRuns = ref(false)
const runsError = ref('')
const loadingHandlers = ref(false)
const handlersError = ref('')

const summary = ref<JobSummary>({
  nodes_total: 0,
  nodes_online: 0,
  nodes_offline: 0,
  jobs_total: 0,
  jobs_enabled: 0,
  running_count: 0,
  today_completed: 0,
  today_failed: 0,
  today_skipped: 0,
  workflow_conflict_count: 0,
})
const nodes = ref<SchedulerNode[]>([])
const jobs = ref<ScheduledJob[]>([])
const runs = ref<ScheduledJobRun[]>([])
const builtinHandlers = ref<BuiltinHandlerMeta[]>([])
const whitelistedScripts = ref<string[]>([])
const whitelistDirs = ref<string[]>([])

const runningOnly = ref(false)
const jobPage = ref(1)
const runPage = ref(1)
const filterSheetOpen = ref(false)

const jobFilter = reactive<{
  owner_node: string
  category: string
  enabled: '' | 'true' | 'false'
  conflict_only: boolean
  keyword: string
}>({
  owner_node: '',
  category: '',
  enabled: '',
  conflict_only: false,
  keyword: '',
})

const runFilter = reactive<{
  job_id: number | ''
  status: string
  trigger_source: string
}>({
  job_id: '',
  status: '',
  trigger_source: '',
})

const editSheetOpen = ref(false)
const editSeed = ref<JobEditSeed | null>(null)
const logSheetOpen = ref(false)
const logRunId = ref('')
const resolvingLogJobId = ref<number | null>(null)

let pollTimer: number | null = null

const hasActiveRun = computed(
  () =>
    summary.value.running_count > 0 ||
    jobs.value.some((j) => Boolean(j.active_run)) ||
    runs.value.some((r) => r.status === 'pending' || r.status === 'running')
)

const nodeOptions = computed(() => {
  const set = new Set(['core-scheduler', 'notify-scheduler', 'api-daemon'])
  nodes.value.forEach((n) => set.add(n.node_code))
  return Array.from(set)
})

const statItems = computed<MobileStatItem[]>(() => [
  {
    key: 'running',
    label: '运行中',
    value: summary.value.running_count,
    tone: summary.value.running_count > 0 ? 'warn' : 'neutral',
    active: runningOnly.value,
    clickable: true,
  },
  {
    key: 'enabled',
    label: '已启用/总数',
    value: `${summary.value.jobs_enabled}/${summary.value.jobs_total}`,
    tone: 'brand',
    clickable: false,
  },
  {
    key: 'nodes',
    label: '在线节点',
    value: `${summary.value.nodes_online}/${summary.value.nodes_total}`,
    tone: summary.value.nodes_offline > 0 ? 'warn' : 'fall',
    clickable: false,
  },
  {
    key: 'conflicts',
    label: '流程冲突',
    value: summary.value.workflow_conflict_count,
    tone: summary.value.workflow_conflict_count > 0 ? 'rise' : 'neutral',
    active: jobFilter.conflict_only,
    clickable: true,
  },
])

const quickFilterValue = computed(() => {
  if (runningOnly.value) return 'running'
  if (jobFilter.conflict_only) return 'conflict'
  if (jobFilter.enabled === 'true') return 'enabled'
  return 'all'
})

const activeFilterCount = computed(() => {
  let count = 0
  if (jobFilter.owner_node) count += 1
  if (jobFilter.category) count += 1
  if (jobFilter.enabled !== '') count += 1
  if (jobFilter.conflict_only) count += 1
  if (runningOnly.value) count += 1
  return count
})

const visibleJobs = computed(() => {
  const base = runningOnly.value ? jobs.value.filter((j) => Boolean(j.active_run)) : jobs.value
  return base
})

const pagedJobs = computed(() => {
  const start = (jobPage.value - 1) * PAGE_SIZE
  return visibleJobs.value.slice(start, start + PAGE_SIZE)
})

const pagedRuns = computed(() => {
  const start = (runPage.value - 1) * PAGE_SIZE
  return runs.value.slice(start, start + PAGE_SIZE)
})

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

async function loadOverview(): Promise<void> {
  loadingOverview.value = true
  overviewError.value = ''
  try {
    const [s, n] = await Promise.all([scheduledJobsService.getSummary(), scheduledJobsService.getNodes()])
    summary.value = s
    nodes.value = n.items || []
  } catch (e: any) {
    overviewError.value = e?.response?.data?.detail || e?.message || '加载节点概览失败'
  } finally {
    loadingOverview.value = false
  }
}

async function loadJobs(): Promise<void> {
  loadingJobs.value = true
  jobsError.value = ''
  try {
    const enabledVal =
      jobFilter.enabled === 'true' ? true : jobFilter.enabled === 'false' ? false : undefined
    const res = await scheduledJobsService.listJobs({
      owner_node: jobFilter.owner_node || undefined,
      category: jobFilter.category || undefined,
      enabled: enabledVal,
      conflict_only: jobFilter.conflict_only || undefined,
      keyword: jobFilter.keyword.trim() || undefined,
    })
    jobs.value = res.items || []
    jobPage.value = 1
  } catch (e: any) {
    jobsError.value = e?.response?.data?.detail || e?.message || '加载任务列表失败'
  } finally {
    loadingJobs.value = false
  }
}

async function loadRuns(): Promise<void> {
  loadingRuns.value = true
  runsError.value = ''
  try {
    const res = await scheduledJobsService.listRuns({
      job_id: runFilter.job_id === '' ? undefined : Number(runFilter.job_id),
      status: runFilter.status || undefined,
      trigger_source: runFilter.trigger_source || undefined,
      limit: 100,
    })
    runs.value = res.items || []
    runPage.value = 1
  } catch (e: any) {
    runsError.value = e?.response?.data?.detail || e?.message || '加载执行历史失败'
  } finally {
    loadingRuns.value = false
  }
}

async function loadHandlers(): Promise<void> {
  loadingHandlers.value = true
  handlersError.value = ''
  try {
    const res = await scheduledJobsService.getHandlers()
    builtinHandlers.value = res.builtin_handlers || []
    whitelistedScripts.value = res.whitelisted_scripts || []
    whitelistDirs.value = res.whitelist_dirs || []
  } catch (e: any) {
    handlersError.value = e?.response?.data?.detail || e?.message || '加载处理器目录失败'
  } finally {
    loadingHandlers.value = false
  }
}

async function refreshAll(): Promise<void> {
  await Promise.all([
    loadOverview(),
    loadJobs(),
    activeTab.value === 'runs' ? loadRuns() : Promise.resolve(),
  ])
  schedulePoll()
}

function schedulePoll(): void {
  if (pollTimer) {
    window.clearTimeout(pollTimer)
    pollTimer = null
  }
  const delay = hasActiveRun.value ? 5000 : 30000
  pollTimer = window.setTimeout(() => {
    void refreshAll()
  }, delay)
}

function switchTab(tab: MainTab): void {
  activeTab.value = tab
  if (tab === 'runs') void loadRuns()
  if (tab === 'handlers' && !builtinHandlers.value.length && !whitelistedScripts.value.length) {
    void loadHandlers()
  }
}

function handleStatSelect(key: string): void {
  if (key === 'running') {
    activeTab.value = 'jobs'
    runningOnly.value = !runningOnly.value
    const needReload = runningOnly.value && jobFilter.conflict_only
    if (runningOnly.value) jobFilter.conflict_only = false
    jobPage.value = 1
    if (needReload) void loadJobs()
  } else if (key === 'conflicts') {
    activeTab.value = 'jobs'
    jobFilter.conflict_only = !jobFilter.conflict_only
    if (jobFilter.conflict_only) runningOnly.value = false
    void loadJobs()
  }
}

function handleQuickFilter(val: string): void {
  runningOnly.value = val === 'running'
  jobFilter.conflict_only = val === 'conflict'
  jobFilter.enabled = val === 'enabled' ? 'true' : ''
  void loadJobs()
}

function resetJobFilters(): void {
  runningOnly.value = false
  jobFilter.owner_node = ''
  jobFilter.category = ''
  jobFilter.enabled = ''
  jobFilter.conflict_only = false
  jobFilter.keyword = ''
  filterSheetOpen.value = false
  void loadJobs()
}

function applyJobFilters(): void {
  filterSheetOpen.value = false
  void loadJobs()
}

function ensureHandlersLoaded(): void {
  if (!builtinHandlers.value.length && !whitelistedScripts.value.length) {
    void loadHandlers()
  }
}

function openCreate(): void {
  ensureHandlersLoaded()
  editSeed.value = { mode: 'create' }
  editSheetOpen.value = true
}

function openEdit(row: ScheduledJob): void {
  ensureHandlersLoaded()
  editSeed.value = { mode: 'edit', job: row }
  editSheetOpen.value = true
}

function openCreateFromHandler(handler: BuiltinHandlerMeta): void {
  editSeed.value = { mode: 'handler', handler }
  editSheetOpen.value = true
}

function openCreateFromScript(scriptPath: string): void {
  editSeed.value = { mode: 'script', scriptPath }
  editSheetOpen.value = true
}

async function toggleJob(row: ScheduledJob, enabled: boolean): Promise<void> {
  try {
    await scheduledJobsService.toggleJob(row.id, enabled)
    ElMessage.success(enabled ? '已启用' : '已禁用')
    await refreshAll()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '操作失败')
  }
}

async function runNow(row: ScheduledJob): Promise<void> {
  try {
    const res = await scheduledJobsService.runJob(row.id)
    ElMessage.success(`已下发执行指令（${res.run_id.slice(0, 8)}）`)
    await refreshAll()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '触发失败')
  }
}

async function cancelRun(runId: string): Promise<void> {
  try {
    await ElMessageBox.confirm('确认请求强制终止该次任务执行？', '强制终止', { type: 'warning' })
    await scheduledJobsService.cancelRun(runId)
    ElMessage.success('已发送终止指令')
    await refreshAll()
  } catch (e: any) {
    if (e !== 'cancel') {
      ElMessage.error(e?.response?.data?.detail || e?.message || '终止失败')
    }
  }
}

async function removeJob(row: ScheduledJob): Promise<void> {
  try {
    await ElMessageBox.confirm(`确认删除任务「${row.name}」及其执行历史？`, '删除确认', { type: 'warning' })
    await scheduledJobsService.deleteJob(row.id)
    ElMessage.success('已删除')
    await refreshAll()
  } catch (e: any) {
    if (e !== 'cancel') {
      ElMessage.error(e?.response?.data?.detail || e?.message || '删除失败')
    }
  }
}

function viewJobHistory(row: ScheduledJob): void {
  runFilter.job_id = row.id
  activeTab.value = 'runs'
  void loadRuns()
}

function openRunLog(runId: string): void {
  logRunId.value = runId
  logSheetOpen.value = true
}

async function openJobLog(row: ScheduledJob): Promise<void> {
  if (row.active_run?.run_id) {
    openRunLog(row.active_run.run_id)
    return
  }
  resolvingLogJobId.value = row.id
  try {
    const res = await scheduledJobsService.listRuns({ job_id: row.id, limit: 1 })
    const latest = res.items?.[0]
    if (latest?.run_id) {
      openRunLog(latest.run_id)
    } else {
      ElMessage.info('该任务暂无执行日志')
    }
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '获取最近日志失败')
  } finally {
    resolvingLogJobId.value = null
  }
}

onMounted(async () => {
  await Promise.all([loadOverview(), loadJobs()])
  schedulePoll()
})

onBeforeUnmount(() => {
  if (pollTimer) {
    window.clearTimeout(pollTimer)
    pollTimer = null
  }
})
</script>

<template>
  <div class="m-page m-sj-page">
    <div v-if="overviewError" class="m-card m-sj-err-banner" role="alert">
      <span class="m-sj-err-text">{{ overviewError }}</span>
      <button type="button" class="m-btn" @click="loadOverview">重试</button>
    </div>

    <MobileStatStrip
      :items="statItems"
      :loading="loadingOverview && !overviewError && !summary.jobs_total"
      :columns="4"
      @select="handleStatSelect"
    />

    <div class="m-sj-action-strip">
      <span class="m-sj-poll-hint">
        <span v-if="hasActiveRun" class="m-sj-live-dot" aria-hidden="true" />
        {{ hasActiveRun ? '运行中 · 5s 自动刷新' : '空闲 · 30s 刷新' }}
      </span>
      <div class="m-sj-action-btns">
        <button type="button" class="m-btn" @click="refreshAll">刷新</button>
        <button type="button" class="m-btn m-btn--primary" @click="openCreate">+ 新建任务</button>
      </div>
    </div>

    <div class="m-sj-seg" role="tablist" aria-label="定时任务视图切换">
      <button
        type="button"
        role="tab"
        class="m-sj-seg-btn"
        :class="{ 'is-active': activeTab === 'jobs' }"
        :aria-selected="activeTab === 'jobs'"
        @click="switchTab('jobs')"
      >
        任务列表
      </button>
      <button
        type="button"
        role="tab"
        class="m-sj-seg-btn"
        :class="{ 'is-active': activeTab === 'runs' }"
        :aria-selected="activeTab === 'runs'"
        @click="switchTab('runs')"
      >
        执行历史
      </button>
      <button
        type="button"
        role="tab"
        class="m-sj-seg-btn"
        :class="{ 'is-active': activeTab === 'handlers' }"
        :aria-selected="activeTab === 'handlers'"
        @click="switchTab('handlers')"
      >
        处理器目录
      </button>
    </div>

    <!-- Tab 1: 任务列表 -->
    <template v-if="activeTab === 'jobs'">
      <div class="m-sj-search-row">
        <input
          v-model="jobFilter.keyword"
          type="search"
          class="m-sj-input"
          placeholder="搜索任务名称 / job_key"
          aria-label="搜索任务名称或 job_key"
          @keyup.enter="loadJobs"
        />
        <button type="button" class="m-btn" @click="loadJobs">查询</button>
      </div>

      <MobileFilterBar
        :quick-items="QUICK_FILTERS"
        :model-value="quickFilterValue"
        :filter-count="activeFilterCount"
        @update:model-value="handleQuickFilter"
        @open-filter="filterSheetOpen = true"
      />

      <MobileCardList
        :loading="loadingJobs"
        :error="jobsError"
        :empty="!visibleJobs.length"
        empty-text="暂无匹配的定时任务"
        :page="jobPage"
        :page-size="PAGE_SIZE"
        :total="visibleJobs.length"
        @retry="loadJobs"
        @page-change="(p) => (jobPage = p)"
      >
        <article v-for="row in pagedJobs" :key="row.id" class="m-card m-sj-card">
          <div class="m-sj-card-head">
            <div class="m-sj-card-title-wrap">
              <div class="m-sj-card-title">{{ row.name }}</div>
              <div class="m-sj-card-key m-code">{{ row.job_key }}</div>
            </div>
            <div class="m-sj-badges">
              <el-tag v-if="row.has_workflow_conflict" size="small" type="warning">流程冲突</el-tag>
              <el-tag
                size="small"
                :type="row.active_run ? 'warning' : statusTag(row.last_status)"
              >
                {{
                  row.active_run
                    ? STATUS_LABEL[row.active_run.status] || row.active_run.status
                    : row.last_status
                      ? STATUS_LABEL[row.last_status] || row.last_status
                      : '未运行'
                }}
              </el-tag>
            </div>
          </div>

          <div class="m-sj-tags">
            <span class="m-sj-chip">{{ CATEGORY_LABEL[row.category] || row.category }}</span>
            <span class="m-sj-chip">{{ row.owner_node }}</span>
            <span v-if="row.is_builtin" class="m-sj-chip">内置</span>
            <span v-else-if="row.handler_type === 'script'" class="m-sj-chip">脚本</span>
          </div>

          <div class="m-sj-meta-grid">
            <div><span class="m-muted">规则：</span>{{ row.schedule_text }}</div>
            <div class="m-num"><span class="m-muted">下次：</span>{{ row.next_run_at || '—' }}</div>
          </div>

          <div class="m-sj-card-foot">
            <div class="m-sj-switch-wrap">
              <el-switch
                :model-value="row.enabled"
                :disabled="row.job_mode === 'daemon'"
                @change="(v: any) => toggleJob(row, Boolean(v))"
              />
            </div>

            <div class="m-sj-card-ops">
              <button
                v-if="row.active_run"
                type="button"
                class="m-sj-op-btn is-danger"
                @click="cancelRun(row.active_run.run_id)"
              >
                强制终止
              </button>
              <button
                v-else-if="row.job_mode !== 'daemon'"
                type="button"
                class="m-sj-op-btn is-primary"
                @click="runNow(row)"
              >
                立即执行
              </button>
              <button
                type="button"
                class="m-sj-op-btn"
                :disabled="resolvingLogJobId === row.id"
                @click="openJobLog(row)"
              >
                {{ resolvingLogJobId === row.id ? '加载…' : '日志' }}
              </button>
              <button type="button" class="m-sj-op-btn" @click="openEdit(row)">编辑</button>
              <button type="button" class="m-sj-op-btn" @click="viewJobHistory(row)">历史</button>
              <button
                v-if="!row.is_builtin"
                type="button"
                class="m-sj-op-btn is-danger"
                @click="removeJob(row)"
              >
                删除
              </button>
            </div>
          </div>
        </article>
      </MobileCardList>
    </template>

    <!-- Tab 2: 执行历史 -->
    <template v-else-if="activeTab === 'runs'">
      <div class="m-sj-runs-filter">
        <select v-model="runFilter.job_id" class="m-sj-input" aria-label="按任务筛选" @change="loadRuns">
          <option value="">全部任务</option>
          <option v-for="j in jobs" :key="j.id" :value="j.id">{{ j.name }}</option>
        </select>
        <div class="m-sj-runs-filter-row">
          <select v-model="runFilter.status" class="m-sj-input" aria-label="按状态筛选" @change="loadRuns">
            <option value="">全部状态</option>
            <option v-for="(label, k) in STATUS_LABEL" :key="k" :value="k">{{ label }}</option>
          </select>
          <select
            v-model="runFilter.trigger_source"
            class="m-sj-input"
            aria-label="按触发来源筛选"
            @change="loadRuns"
          >
            <option value="">全部来源</option>
            <option value="cron">定时 cron</option>
            <option value="interval">间隔 interval</option>
            <option value="manual">手动 manual</option>
          </select>
          <button type="button" class="m-btn" @click="loadRuns">查询</button>
        </div>
      </div>

      <MobileCardList
        :loading="loadingRuns"
        :error="runsError"
        :empty="!runs.length"
        empty-text="暂无执行记录"
        :page="runPage"
        :page-size="PAGE_SIZE"
        :total="runs.length"
        @retry="loadRuns"
        @page-change="(p) => (runPage = p)"
      >
        <article
          v-for="r in pagedRuns"
          :key="r.run_id"
          class="m-card m-sj-card is-clickable"
          @click="openRunLog(r.run_id)"
        >
          <div class="m-sj-card-head">
            <div class="m-sj-card-title-wrap">
              <div class="m-sj-card-title">{{ r.job_name || r.job_key || `任务 #${r.job_id}` }}</div>
              <div class="m-sj-card-key m-num">
                {{ r.owner_node }} · {{ r.trigger_source }} · {{ formatDuration(r.duration_ms) }}
              </div>
            </div>
            <el-tag size="small" :type="statusTag(r.status)">
              {{ STATUS_LABEL[r.status] || r.status }}
            </el-tag>
          </div>

          <div class="m-sj-meta-grid m-num">
            <div><span class="m-muted">开始：</span>{{ r.started_at || '—' }}</div>
            <div v-if="r.error_message || r.summary" class="m-sj-summary">
              {{ r.error_message || r.summary }}
            </div>
          </div>

          <div
            v-if="r.status === 'pending' || r.status === 'running'"
            class="m-sj-run-actions"
            @click.stop
          >
            <button type="button" class="m-sj-op-btn is-danger" @click="cancelRun(r.run_id)">
              强制终止
            </button>
          </div>
        </article>
      </MobileCardList>
    </template>

    <!-- Tab 3: 处理器目录 -->
    <template v-else>
      <div v-if="handlersError" class="m-card m-sj-err-banner" role="alert">
        <span class="m-sj-err-text">{{ handlersError }}</span>
        <button type="button" class="m-btn" @click="loadHandlers">重试</button>
      </div>

      <div v-else-if="loadingHandlers" class="m-card">
        <div class="m-skeleton m-sj-sk" />
      </div>

      <template v-else>
        <div class="m-sj-dir-title">内置处理器（{{ builtinHandlers.length }}）</div>
        <div class="m-sj-dir-list">
          <div v-for="h in builtinHandlers" :key="h.key" class="m-card m-sj-dir-card">
            <div class="m-sj-dir-info">
              <div class="m-sj-card-title">{{ h.name }}</div>
              <div class="m-sj-card-key m-code">{{ h.key }}</div>
              <div class="m-sj-tags">
                <span class="m-sj-chip">{{ CATEGORY_LABEL[h.category] || h.category }}</span>
                <span v-if="h.workflow_node_key" class="m-sj-chip">节点 {{ h.workflow_node_key }}</span>
              </div>
            </div>
            <button
              type="button"
              class="m-btn m-btn--primary"
              @click="openCreateFromHandler(h)"
            >
              创建任务
            </button>
          </div>
        </div>

        <div class="m-sj-dir-title">
          白名单脚本（{{ whitelistedScripts.length }}）
          <span v-if="whitelistDirs.length" class="m-muted m-sj-dir-sub">
            {{ whitelistDirs.join(', ') }}
          </span>
        </div>
        <div class="m-sj-dir-list">
          <div v-for="path in whitelistedScripts" :key="path" class="m-card m-sj-dir-card">
            <div class="m-sj-dir-info">
              <div class="m-sj-script-path m-code">{{ path }}</div>
            </div>
            <button
              type="button"
              class="m-btn m-btn--primary"
              @click="openCreateFromScript(path)"
            >
              创建任务
            </button>
          </div>
        </div>
      </template>
    </template>

    <!-- 筛选抽屉 -->
    <MobileBottomSheet v-model="filterSheetOpen" title="筛选定时任务">
      <div class="m-sj-filter-form">
        <label class="m-sj-field">
          <span>关键词（名称 / job_key）</span>
          <input v-model="jobFilter.keyword" class="m-sj-input" placeholder="输入关键词" />
        </label>
        <label class="m-sj-field">
          <span>归属节点</span>
          <select v-model="jobFilter.owner_node" class="m-sj-input">
            <option value="">全部节点</option>
            <option v-for="node in nodeOptions" :key="node" :value="node">{{ node }}</option>
          </select>
        </label>
        <label class="m-sj-field">
          <span>任务分类</span>
          <select v-model="jobFilter.category" class="m-sj-input">
            <option value="">全部分类</option>
            <option v-for="(label, k) in CATEGORY_LABEL" :key="k" :value="k">{{ label }}</option>
          </select>
        </label>
        <label class="m-sj-field">
          <span>启停状态</span>
          <select v-model="jobFilter.enabled" class="m-sj-input">
            <option value="">全部</option>
            <option value="true">已启用</option>
            <option value="false">已禁用</option>
          </select>
        </label>
        <label class="m-sj-check">
          <input v-model="jobFilter.conflict_only" type="checkbox" />
          <span>仅看流程冲突</span>
        </label>
        <label class="m-sj-check">
          <input v-model="runningOnly" type="checkbox" />
          <span>仅看运行中</span>
        </label>
      </div>
      <template #footer>
        <div class="m-sj-sheet-footer">
          <button type="button" class="m-btn" @click="resetJobFilters">重置</button>
          <button type="button" class="m-btn m-btn--primary" @click="applyJobFilters">应用筛选</button>
        </div>
      </template>
    </MobileBottomSheet>

    <MobileJobEditSheet
      v-model="editSheetOpen"
      :seed="editSeed"
      :builtin-handlers="builtinHandlers"
      :whitelisted-scripts="whitelistedScripts"
      :category-labels="CATEGORY_LABEL"
      @saved="refreshAll"
    />

    <MobileJobRunLogSheet
      v-model="logSheetOpen"
      :run-id="logRunId"
      @cancelled="refreshAll"
    />
  </div>
</template>

<style scoped>
.m-sj-page {
  gap: 10px;
}

.m-sj-err-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  border-color: var(--m-rise);
  background: var(--m-rise-soft);
}

.m-sj-err-text {
  font-size: 13px;
  color: var(--m-rise);
}

.m-sj-action-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-sj-poll-hint {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--m-muted);
}

.m-sj-live-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--m-warn);
}

.m-sj-action-btns {
  display: flex;
  align-items: center;
  gap: 8px;
}

.m-sj-seg {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 4px;
  padding: 4px;
  border-radius: var(--m-radius-md);
  border: 1px solid var(--m-border);
  background: var(--m-surface);
}

.m-sj-seg-btn {
  min-height: 44px;
  padding: 0 6px;
  border: none;
  border-radius: var(--m-radius-sm);
  background: transparent;
  color: var(--m-muted);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}

.m-sj-seg-btn.is-active {
  background: var(--m-brand);
  color: #ffffff;
  font-weight: 600;
}

.m-sj-search-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.m-sj-input {
  flex: 1 1 auto;
  min-width: 0;
  width: 100%;
  min-height: 44px;
  padding: 0 10px;
  box-sizing: border-box;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-sm);
  background: var(--m-surface);
  color: var(--m-ink);
  font-size: 16px;
}

.m-sj-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.m-sj-card.is-clickable {
  cursor: pointer;
}

.m-sj-card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.m-sj-card-title-wrap {
  min-width: 0;
  flex: 1 1 auto;
}

.m-sj-card-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--m-ink);
  word-break: break-word;
}

.m-sj-card-key {
  font-size: 12px;
  color: var(--m-muted);
  margin-top: 2px;
  word-break: break-all;
}

.m-sj-badges {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.m-sj-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.m-sj-chip {
  padding: 2px 8px;
  border-radius: var(--m-radius-pill);
  background: var(--m-surface-2);
  color: var(--m-muted);
  font-size: 11px;
}

.m-sj-meta-grid {
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 12px;
  color: var(--m-ink);
}

.m-sj-summary {
  color: var(--m-muted);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.m-sj-card-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--m-divider);
}

.m-sj-switch-wrap {
  min-width: 44px;
  min-height: 44px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.m-sj-card-ops {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 6px;
}

.m-sj-op-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 44px;
  min-height: 44px;
  padding: 0 10px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
  color: var(--m-ink);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}

.m-sj-op-btn.is-primary {
  border-color: var(--m-brand);
  background: var(--m-brand-soft);
  color: var(--m-brand);
}

.m-sj-op-btn.is-danger {
  border-color: var(--m-rise);
  background: var(--m-rise-soft);
  color: var(--m-rise);
}

.m-sj-runs-filter {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.m-sj-runs-filter-row {
  display: grid;
  grid-template-columns: 1fr 1fr auto;
  gap: 8px;
}

.m-sj-run-actions {
  display: flex;
  justify-content: flex-end;
}

.m-sj-dir-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--m-ink);
}

.m-sj-dir-sub {
  font-size: 12px;
  font-weight: 400;
}

.m-sj-dir-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.m-sj-dir-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.m-sj-dir-info {
  min-width: 0;
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.m-sj-script-path {
  font-size: 13px;
  word-break: break-all;
}

.m-sj-sk {
  height: 120px;
}

.m-sj-filter-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.m-sj-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--m-muted);
}

.m-sj-check {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 44px;
  font-size: 14px;
}

.m-sj-check input {
  width: 20px;
  height: 20px;
}

.m-sj-sheet-footer {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}
</style>
