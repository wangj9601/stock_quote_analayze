<template>
  <div class="scheduled-jobs-view">
    <div class="header-row">
      <div>
        <h2 class="page-title">定时任务与节点管理</h2>
        <p class="page-desc">
          管理后端各进程独立运行的定时任务、推送调度与常驻监控节点；多步骤串行编排的流水线请在「采集 → 采集流程」中管理。
        </p>
      </div>
      <div class="header-actions">
        <el-tag v-if="hasActiveRun" type="warning" effect="plain">运行中（5s 自动刷新）</el-tag>
        <el-button @click="refreshAll">刷新</el-button>
        <el-button type="primary" @click="openCreate()">+ 新建任务</el-button>
      </div>
    </div>

    <!-- 节点健康条 & KPI -->
    <div class="top-grid">
      <div class="nodes-row">
        <el-card v-for="n in nodes" :key="n.node_code" shadow="never" class="node-card">
          <div class="node-head">
            <span class="status-dot" :class="n.is_online ? 'online' : 'offline'" />
            <span class="node-name">{{ n.display_name }}</span>
            <el-tag size="small" :type="n.is_online ? 'success' : 'danger'">
              {{ n.is_online ? '在线' : '离线' }}
            </el-tag>
          </div>
          <div class="node-meta">
            <span>节点: {{ n.node_code }}</span>
            <span>PID: {{ n.pid ?? '—' }}</span>
            <span>心跳: {{ formatAge(n.heartbeat_age_seconds) }}</span>
            <span>运行中: {{ n.running_count }}</span>
          </div>
        </el-card>
        <el-card v-if="!nodes.length" shadow="never" class="node-card empty-node">
          暂无节点心跳记录（启动后端服务后自动上报）
        </el-card>
      </div>

      <div class="kpi-row">
        <div class="kpi-card">
          <div class="kpi-val">{{ summary.jobs_enabled }} / {{ summary.jobs_total }}</div>
          <div class="kpi-lbl">启用 / 总任务</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-val text-primary">{{ summary.running_count }}</div>
          <div class="kpi-lbl">运行中</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-val text-success">{{ summary.today_completed }}</div>
          <div class="kpi-lbl">今日成功</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-val text-danger">{{ summary.today_failed }}</div>
          <div class="kpi-lbl">今日失败/超时</div>
        </div>
        <div class="kpi-card clickable" @click="filterConflicts">
          <div class="kpi-val text-warning">{{ summary.workflow_conflict_count }}</div>
          <div class="kpi-lbl">流程冲突提醒</div>
        </div>
      </div>
    </div>

    <el-tabs v-model="activeTab" @tab-change="onTabChange">
      <!-- Tab 1: 任务列表 -->
      <el-tab-pane label="任务列表" name="jobs">
        <div class="filter-bar">
          <el-select v-model="jobFilter.owner_node" placeholder="全部节点" clearable style="width: 165px" @change="loadJobs">
            <el-option label="core-scheduler" value="core-scheduler" />
            <el-option label="notify-scheduler" value="notify-scheduler" />
            <el-option label="api-daemon" value="api-daemon" />
          </el-select>
          <el-select v-model="jobFilter.category" placeholder="全部分类" clearable style="width: 130px" @change="loadJobs">
            <el-option v-for="(label, k) in CATEGORY_LABEL" :key="k" :label="label" :value="k" />
          </el-select>
          <el-select v-model="jobFilter.enabled" placeholder="启停状态" clearable style="width: 115px" @change="loadJobs">
            <el-option label="已启用" :value="true" />
            <el-option label="已禁用" :value="false" />
          </el-select>
          <el-checkbox v-model="jobFilter.conflict_only" @change="loadJobs">仅看流程冲突</el-checkbox>
          <el-input
            v-model="jobFilter.keyword"
            placeholder="搜索名称 / job_key"
            clearable
            style="width: 220px"
            @keyup.enter="loadJobs"
            @clear="loadJobs"
          />
          <el-button @click="loadJobs">查询</el-button>
        </div>

        <el-table :data="jobs" v-loading="loadingJobs" stripe size="small">
          <el-table-column label="任务" min-width="210">
            <template #default="{ row }">
              <div class="job-title">
                <span>{{ row.name }}</span>
                <el-tag size="small" type="info" class="ml-1">{{ CATEGORY_LABEL[row.category] || row.category }}</el-tag>
                <el-tag v-if="row.is_builtin" size="small" effect="plain" class="ml-1">内置</el-tag>
                <el-tag v-else-if="row.handler_type === 'script'" size="small" type="warning" effect="plain" class="ml-1">脚本</el-tag>
              </div>
              <div class="muted small">{{ row.job_key }}</div>
            </template>
          </el-table-column>

          <el-table-column prop="owner_node" label="归属节点" width="145" />

          <el-table-column label="触发规则" min-width="175">
            <template #default="{ row }">
              <div>{{ row.schedule_text }}</div>
              <div class="muted small">
                <span v-if="row.skip_on_holiday && row.skip_on_holiday !== 'NONE'">休市跳过: {{ row.skip_on_holiday }}</span>
                <span v-if="row.mutex_key" class="ml-1">互斥: {{ row.mutex_key }}</span>
              </div>
            </template>
          </el-table-column>

          <el-table-column label="采集流程引用" width="140">
            <template #default="{ row }">
              <el-tooltip
                v-if="row.referenced_by_workflows?.length"
                :content="row.referenced_by_workflows.map((w: any) => `${w.name}(${w.enabled ? w.trigger_type : '禁用'})`).join('、')"
              >
                <el-tag size="small" :type="row.has_workflow_conflict ? 'warning' : 'info'">
                  {{ row.has_workflow_conflict ? '存在冲突' : `引用 ${row.referenced_by_workflows.length}` }}
                </el-tag>
              </el-tooltip>
              <span v-else class="muted">—</span>
            </template>
          </el-table-column>

          <el-table-column label="启用" width="70">
            <template #default="{ row }">
              <el-switch
                :model-value="row.enabled"
                :disabled="row.job_mode === 'daemon'"
                @change="(v: any) => toggleJob(row, Boolean(v))"
              />
            </template>
          </el-table-column>

          <el-table-column label="下次运行" width="150">
            <template #default="{ row }">{{ row.next_run_at || '—' }}</template>
          </el-table-column>

          <el-table-column label="最近状态" width="165">
            <template #default="{ row }">
              <template v-if="row.active_run">
                <el-tag size="small" type="warning">{{ STATUS_LABEL[row.active_run.status] || row.active_run.status }}</el-tag>
                <el-button link type="primary" size="small" @click="openRunDrawer(row.active_run.run_id)">日志</el-button>
              </template>
              <template v-else-if="row.last_status">
                <el-tag size="small" :type="statusTag(row.last_status)">
                  {{ STATUS_LABEL[row.last_status] || row.last_status }}
                </el-tag>
                <span class="muted small ml-1">{{ formatDuration(row.last_duration_ms) }}</span>
                <div class="muted small">{{ row.last_run_at || '' }}</div>
              </template>
              <span v-else class="muted">未运行</span>
            </template>
          </el-table-column>

          <el-table-column label="操作" width="240" fixed="right">
            <template #default="{ row }">
              <template v-if="row.active_run">
                <el-button link type="danger" @click="cancelRun(row.active_run.run_id)">强制终止</el-button>
              </template>
              <template v-else-if="row.job_mode !== 'daemon'">
                <el-button link type="success" @click="runNow(row)">立即执行</el-button>
              </template>
              <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
              <el-button link @click="viewJobHistory(row)">历史</el-button>
              <el-button v-if="!row.is_builtin" link type="danger" @click="removeJob(row)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <!-- Tab 2: 执行历史 -->
      <el-tab-pane label="执行历史" name="runs">
        <div class="filter-bar">
          <el-select v-model="runFilter.job_id" placeholder="全部任务" clearable filterable style="width: 210px" @change="loadRuns">
            <el-option v-for="j in jobs" :key="j.id" :label="`${j.name} (${j.job_key})`" :value="j.id" />
          </el-select>
          <el-select v-model="runFilter.status" placeholder="全部状态" clearable style="width: 130px" @change="loadRuns">
            <el-option v-for="(label, k) in STATUS_LABEL" :key="k" :label="label" :value="k" />
          </el-select>
          <el-select v-model="runFilter.trigger_source" placeholder="触发来源" clearable style="width: 120px" @change="loadRuns">
            <el-option label="定时 cron" value="cron" />
            <el-option label="间隔 interval" value="interval" />
            <el-option label="手动 manual" value="manual" />
          </el-select>
          <el-button @click="loadRuns">查询</el-button>
        </div>

        <el-table :data="runs" v-loading="loadingRuns" stripe size="small">
          <el-table-column prop="job_name" label="任务" min-width="170" />
          <el-table-column prop="owner_node" label="节点" width="140" />
          <el-table-column prop="trigger_source" label="来源" width="85" />
          <el-table-column label="状态" width="95">
            <template #default="{ row }">
              <el-tag size="small" :type="statusTag(row.status)">{{ STATUS_LABEL[row.status] || row.status }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="worker_pid" label="PID" width="80" />
          <el-table-column prop="started_at" label="开始时间" width="155" />
          <el-table-column label="耗时" width="80">
            <template #default="{ row }">{{ formatDuration(row.duration_ms) }}</template>
          </el-table-column>
          <el-table-column label="告警" width="70">
            <template #default="{ row }">{{ row.alert_sent ? '已发' : '—' }}</template>
          </el-table-column>
          <el-table-column prop="summary" label="摘要 / 错误" min-width="200" show-overflow-tooltip>
            <template #default="{ row }">{{ row.error_message || row.summary || '—' }}</template>
          </el-table-column>
          <el-table-column label="操作" width="140" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openRunDrawer(row.run_id)">日志详情</el-button>
              <el-button
                v-if="row.status === 'pending' || row.status === 'running'"
                link
                type="danger"
                @click="cancelRun(row.run_id)"
              >终止</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <!-- Tab 3: 处理器与脚本目录 -->
      <el-tab-pane label="处理器与脚本目录" name="handlers">
        <h4>内置处理器（{{ builtinHandlers.length }}）</h4>
        <el-table :data="builtinHandlers" stripe size="small" class="mb-4">
          <el-table-column prop="key" label="处理器 key" min-width="210" />
          <el-table-column prop="name" label="名称" min-width="180" />
          <el-table-column label="分类" width="90">
            <template #default="{ row }">{{ CATEGORY_LABEL[row.category] || row.category }}</template>
          </el-table-column>
          <el-table-column prop="workflow_node_key" label="关联流程节点" width="170" />
          <el-table-column label="操作" width="110">
            <template #default="{ row }">
              <el-button link type="primary" @click="openCreateFromHandler(row)">创建任务</el-button>
            </template>
          </el-table-column>
        </el-table>

        <h4>白名单脚本（目录：{{ whitelistDirs.join(', ') }}）</h4>
        <el-table :data="whitelistedScripts.map((p) => ({ path: p }))" stripe size="small">
          <el-table-column prop="path" label="脚本路径" min-width="320" />
          <el-table-column label="操作" width="120">
            <template #default="{ row }">
              <el-button link type="primary" @click="openCreateFromScript(row.path)">创建任务</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>
    </el-tabs>

    <!-- 新建 / 编辑弹窗 -->
    <el-dialog v-model="dialogVisible" :title="editingId ? '编辑定时任务' : '新建定时任务'" width="720px" destroy-on-close>
      <el-form :model="form" label-width="115px" size="default">
        <el-divider content-position="left">基础信息</el-divider>
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="任务 key" required>
              <el-input v-model="form.job_key" :disabled="Boolean(editingId)" placeholder="如 daily_check" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="任务名称" required>
              <el-input v-model="form.name" :disabled="isReadonlyMode" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="分类">
              <el-select v-model="form.category" :disabled="isReadonlyMode" style="width: 100%">
                <el-option v-for="(label, k) in CATEGORY_LABEL" :key="k" :label="label" :value="k" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="归属节点">
              <el-input v-model="form.owner_node" :disabled="Boolean(editingId)" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="描述">
          <el-input v-model="form.description" type="textarea" :rows="2" />
        </el-form-item>

        <template v-if="!isReadonlyMode">
          <el-divider content-position="left">执行体与参数</el-divider>
          <el-row :gutter="12">
            <el-col :span="8">
              <el-form-item label="执行体类型">
                <el-radio-group v-model="form.handler_type" :disabled="Boolean(editingId && form.is_builtin)">
                  <el-radio value="builtin">内置</el-radio>
                  <el-radio value="script">脚本</el-radio>
                </el-radio-group>
              </el-form-item>
            </el-col>
            <el-col :span="16">
              <el-form-item :label="form.handler_type === 'script' ? '白名单脚本' : '内置处理器'" required>
                <el-select
                  v-if="form.handler_type === 'builtin'"
                  v-model="form.handler_target"
                  filterable
                  style="width: 100%"
                  :disabled="Boolean(editingId && form.is_builtin)"
                >
                  <el-option v-for="h in builtinHandlers" :key="h.key" :label="`${h.name} (${h.key})`" :value="h.key" />
                </el-select>
                <el-select
                  v-else
                  v-model="form.handler_target"
                  filterable
                  allow-create
                  default-first-option
                  style="width: 100%"
                  placeholder="选择脚本路径或输入 module:xxx"
                >
                  <el-option v-for="s in whitelistedScripts" :key="s" :label="s" :value="s" />
                </el-select>
              </el-form-item>
            </el-col>
          </el-row>
          <el-form-item v-if="form.handler_type === 'script'" label="脚本参数">
            <el-input v-model="scriptArgsText" placeholder="每行一个参数，或空格分隔，如 --dry-run" />
          </el-form-item>
          <el-form-item v-else label="参数 JSON">
            <el-input v-model="paramsJsonText" type="textarea" :rows="2" placeholder="{}" />
          </el-form-item>

          <el-divider content-position="left">调度规则</el-divider>
          <el-row :gutter="12">
            <el-col :span="10">
              <el-form-item label="触发方式">
                <el-radio-group v-model="form.trigger_type">
                  <el-radio value="cron">Cron</el-radio>
                  <el-radio value="interval">间隔</el-radio>
                  <el-radio value="manual">手动</el-radio>
                </el-radio-group>
              </el-form-item>
            </el-col>
            <el-col :span="14">
              <el-form-item label="休市跳过">
                <el-select v-model="form.skip_on_holiday" style="width: 100%">
                  <el-option label="不跳过" value="NONE" />
                  <el-option label="A股休市跳过" value="CN" />
                  <el-option label="港股休市跳过" value="HK" />
                  <el-option label="双边均休市跳过" value="BOTH" />
                </el-select>
              </el-form-item>
            </el-col>
          </el-row>
          <el-row v-if="form.trigger_type === 'cron'" :gutter="12">
            <el-col :span="6"><el-form-item label="月" label-width="45px"><el-input v-model="cronForm.month" placeholder="*" /></el-form-item></el-col>
            <el-col :span="6"><el-form-item label="日" label-width="45px"><el-input v-model="cronForm.day" placeholder="*" /></el-form-item></el-col>
            <el-col :span="6"><el-form-item label="周" label-width="45px"><el-input v-model="cronForm.day_of_week" placeholder="mon-fri" /></el-form-item></el-col>
            <el-col :span="3"><el-form-item label="时" label-width="30px"><el-input v-model="cronForm.hour" placeholder="16" /></el-form-item></el-col>
            <el-col :span="3"><el-form-item label="分" label-width="30px"><el-input v-model="cronForm.minute" placeholder="30" /></el-form-item></el-col>
          </el-row>
          <el-form-item v-if="form.trigger_type === 'interval'" label="间隔秒数">
            <el-input-number v-model="form.interval_seconds" :min="30" :step="60" />
          </el-form-item>

          <el-divider content-position="left">运行治理</el-divider>
          <el-row :gutter="12">
            <el-col :span="8">
              <el-form-item label="执行隔离">
                <el-select v-model="form.execution_mode" :disabled="form.handler_type === 'script'" style="width: 100%">
                  <el-option label="子进程(可强杀)" value="subprocess" />
                  <el-option label="线程(轻量)" value="thread" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :span="8">
              <el-form-item label="超时(秒)">
                <el-input-number v-model="form.timeout_seconds" :min="0" :step="300" style="width: 100%" />
              </el-form-item>
            </el-col>
            <el-col :span="8">
              <el-form-item label="最大并发">
                <el-input-number v-model="form.max_instances" :min="1" :max="10" style="width: 100%" />
              </el-form-item>
            </el-col>
          </el-row>
          <el-form-item label="互斥键(可选)">
            <el-input v-model="form.mutex_key" placeholder="如 collection_global（与采集流程互斥）" />
          </el-form-item>
        </template>

        <el-divider content-position="left">失败 / 超时告警</el-divider>
        <el-row :gutter="12">
          <el-col :span="8">
            <el-form-item label="启用告警">
              <el-switch v-model="form.alert_enabled" />
            </el-form-item>
          </el-col>
          <el-col :span="16">
            <el-form-item label="告警通道">
              <el-checkbox-group v-model="form.alert_channels">
                <el-checkbox value="wechat">企业微信</el-checkbox>
                <el-checkbox value="email">邮件</el-checkbox>
              </el-checkbox-group>
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="企微接收人">
              <el-input v-model="wechatUsersText" placeholder="逗号分隔，留空走全局默认" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="邮件接收人">
              <el-input v-model="emailsText" placeholder="逗号分隔，留空走全局默认" />
            </el-form-item>
          </el-col>
        </el-row>
      </el-form>

      <template #footer>
        <el-button v-if="editingId" @click="sendTestAlert">测试告警</el-button>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveJob">保存</el-button>
      </template>
    </el-dialog>

    <!-- 日志详情抽屉 -->
    <el-drawer v-model="drawerVisible" title="执行记录详情" size="56%">
      <template v-if="activeRunDetail">
        <el-descriptions :column="2" border size="small" class="mb-3">
          <el-descriptions-item label="Run ID">{{ activeRunDetail.run_id }}</el-descriptions-item>
          <el-descriptions-item label="任务">{{ activeRunDetail.job_name }} ({{ activeRunDetail.job_key }})</el-descriptions-item>
          <el-descriptions-item label="节点">{{ activeRunDetail.owner_node }}</el-descriptions-item>
          <el-descriptions-item label="状态">
            <el-tag size="small" :type="statusTag(activeRunDetail.status)">
              {{ STATUS_LABEL[activeRunDetail.status] || activeRunDetail.status }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="触发来源">{{ activeRunDetail.trigger_source }}</el-descriptions-item>
          <el-descriptions-item label="子进程 PID">{{ activeRunDetail.worker_pid ?? '—' }}</el-descriptions-item>
          <el-descriptions-item label="开始时间">{{ activeRunDetail.started_at || '—' }}</el-descriptions-item>
          <el-descriptions-item label="耗时">{{ formatDuration(activeRunDetail.duration_ms) }}</el-descriptions-item>
          <el-descriptions-item label="摘要 / 错误" :span="2">
            {{ activeRunDetail.error_message || activeRunDetail.summary || '—' }}
          </el-descriptions-item>
        </el-descriptions>

        <div v-if="activeRunDetail.status === 'pending' || activeRunDetail.status === 'running'" class="mb-3">
          <el-button type="danger" @click="cancelRun(activeRunDetail.run_id)">强制终止</el-button>
          <el-button @click="reloadDrawer">刷新日志</el-button>
        </div>

        <h4 class="mb-1">参数快照</h4>
        <pre class="log-box small-box">{{ JSON.stringify(activeRunDetail.params_snapshot || {}, null, 2) }}</pre>

        <h4 class="mt-3 mb-1">尾部日志（最多 32KB）</h4>
        <pre class="log-box">{{ activeRunDetail.log_tail || '暂无日志输出' }}</pre>
      </template>
    </el-drawer>
  </div>
</template>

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

const activeTab = ref('jobs')
const loadingJobs = ref(false)
const loadingRuns = ref(false)
const saving = ref(false)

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

const jobFilter = reactive<{
  owner_node?: string
  category?: string
  enabled?: boolean
  conflict_only: boolean
  keyword: string
}>({
  owner_node: undefined,
  category: undefined,
  enabled: undefined,
  conflict_only: false,
  keyword: '',
})

const runFilter = reactive<{
  job_id?: number
  status?: string
  trigger_source?: string
}>({})

const hasActiveRun = computed(
  () =>
    summary.value.running_count > 0 ||
    jobs.value.some((j) => Boolean(j.active_run)) ||
    runs.value.some((r) => r.status === 'pending' || r.status === 'running')
)

// 弹窗状态
const dialogVisible = ref(false)
const editingId = ref<number | null>(null)
const editingJobMode = ref<string>('scheduled')
const isReadonlyMode = computed(() => editingJobMode.value === 'daemon' || editingJobMode.value === 'external_sync')

const form = reactive({
  job_key: '',
  name: '',
  category: 'script',
  description: '',
  owner_node: 'core-scheduler',
  handler_type: 'script',
  handler_target: '',
  execution_mode: 'subprocess',
  enabled: true,
  is_builtin: false,
  trigger_type: 'cron',
  interval_seconds: 1800,
  skip_on_holiday: 'NONE',
  timeout_seconds: 3600,
  max_instances: 1,
  mutex_key: '',
  alert_enabled: false,
  alert_channels: [] as string[],
})
const cronForm = reactive({ month: '', day: '', day_of_week: 'mon-fri', hour: '16', minute: '30' })
const scriptArgsText = ref('')
const paramsJsonText = ref('{}')
const wechatUsersText = ref('')
const emailsText = ref('')

// 日志抽屉
const drawerVisible = ref(false)
const activeRunDetail = ref<ScheduledJobRun | null>(null)

let pollTimer: number | null = null

function statusTag(status?: string | null) {
  if (status === 'completed') return 'success'
  if (status === 'failed' || status === 'timeout') return 'danger'
  if (status === 'running' || status === 'pending') return 'warning'
  return 'info'
}

function formatAge(sec?: number | null) {
  if (sec === null || sec === undefined) return '—'
  if (sec < 60) return `${sec}s 前`
  return `${Math.floor(sec / 60)}m 前`
}

function formatDuration(ms?: number | null) {
  if (ms === null || ms === undefined) return '—'
  if (ms < 1000) return `${ms}ms`
  return `${(ms / 1000).toFixed(1)}s`
}

async function loadOverview() {
  try {
    const [s, n] = await Promise.all([scheduledJobsService.getSummary(), scheduledJobsService.getNodes()])
    summary.value = s
    nodes.value = n.items || []
  } catch (e: any) {
    ElMessage.error(e?.message || '加载节点概览失败')
  }
}

async function loadJobs() {
  loadingJobs.value = true
  try {
    const res = await scheduledJobsService.listJobs({
      owner_node: jobFilter.owner_node || undefined,
      category: jobFilter.category || undefined,
      enabled: jobFilter.enabled,
      conflict_only: jobFilter.conflict_only || undefined,
      keyword: jobFilter.keyword || undefined,
    })
    jobs.value = res.items || []
  } finally {
    loadingJobs.value = false
  }
}

async function loadRuns() {
  loadingRuns.value = true
  try {
    const res = await scheduledJobsService.listRuns({
      job_id: runFilter.job_id,
      status: runFilter.status || undefined,
      trigger_source: runFilter.trigger_source || undefined,
      limit: 100,
    })
    runs.value = res.items || []
  } finally {
    loadingRuns.value = false
  }
}

async function loadHandlers() {
  const res = await scheduledJobsService.getHandlers()
  builtinHandlers.value = res.builtin_handlers || []
  whitelistedScripts.value = res.whitelisted_scripts || []
  whitelistDirs.value = res.whitelist_dirs || []
}

async function refreshAll() {
  await Promise.all([loadOverview(), loadJobs(), activeTab.value === 'runs' ? loadRuns() : Promise.resolve()])
  if (drawerVisible.value && activeRunDetail.value && (activeRunDetail.value.status === 'pending' || activeRunDetail.value.status === 'running')) {
    await reloadDrawer()
  }
  schedulePoll()
}

function schedulePoll() {
  if (pollTimer) {
    window.clearTimeout(pollTimer)
    pollTimer = null
  }
  const delay = hasActiveRun.value ? 5000 : 30000
  pollTimer = window.setTimeout(refreshAll, delay)
}

function onTabChange(name: string | number) {
  if (name === 'runs') loadRuns()
  if (name === 'handlers') loadHandlers()
}

function filterConflicts() {
  activeTab.value = 'jobs'
  jobFilter.conflict_only = true
  loadJobs()
}

function resetForm() {
  editingId.value = null
  editingJobMode.value = 'scheduled'
  Object.assign(form, {
    job_key: '',
    name: '',
    category: 'script',
    description: '',
    owner_node: 'core-scheduler',
    handler_type: 'script',
    handler_target: '',
    execution_mode: 'subprocess',
    enabled: true,
    is_builtin: false,
    trigger_type: 'cron',
    interval_seconds: 1800,
    skip_on_holiday: 'NONE',
    timeout_seconds: 3600,
    max_instances: 1,
    mutex_key: '',
    alert_enabled: false,
    alert_channels: [],
  })
  Object.assign(cronForm, { month: '', day: '', day_of_week: 'mon-fri', hour: '16', minute: '30' })
  scriptArgsText.value = ''
  paramsJsonText.value = '{}'
  wechatUsersText.value = ''
  emailsText.value = ''
}

function openCreate() {
  resetForm()
  loadHandlers()
  dialogVisible.value = true
}

function openCreateFromHandler(h: BuiltinHandlerMeta) {
  resetForm()
  form.handler_type = 'builtin'
  form.handler_target = h.key
  form.category = h.category
  form.name = `${h.name}（自定义）`
  form.job_key = `${h.key}_custom`
  paramsJsonText.value = JSON.stringify(h.default_params || {}, null, 2)
  if (h.default_cron) {
    form.trigger_type = 'cron'
    Object.assign(cronForm, {
      month: String(h.default_cron.month ?? ''),
      day: String(h.default_cron.day ?? ''),
      day_of_week: String(h.default_cron.day_of_week ?? ''),
      hour: String(h.default_cron.hour ?? ''),
      minute: String(h.default_cron.minute ?? '0'),
    })
  } else if (h.interval_seconds) {
    form.trigger_type = 'interval'
    form.interval_seconds = h.interval_seconds
  }
  dialogVisible.value = true
}

function openCreateFromScript(path: string) {
  resetForm()
  form.handler_type = 'script'
  form.handler_target = path
  form.category = 'script'
  const base = path.split('/').pop()?.replace(/\.py$/i, '') || 'script'
  form.job_key = `script_${base}`
  form.name = base
  dialogVisible.value = true
}

function openEdit(row: ScheduledJob) {
  resetForm()
  loadHandlers()
  editingId.value = row.id
  editingJobMode.value = row.job_mode
  Object.assign(form, {
    job_key: row.job_key,
    name: row.name,
    category: row.category,
    description: row.description || '',
    owner_node: row.owner_node,
    handler_type: row.handler_type,
    handler_target: row.handler_target || '',
    execution_mode: row.execution_mode,
    enabled: row.enabled,
    is_builtin: row.is_builtin,
    trigger_type: row.trigger_type,
    interval_seconds: row.interval_seconds || 1800,
    skip_on_holiday: row.skip_on_holiday || 'NONE',
    timeout_seconds: row.timeout_seconds,
    max_instances: row.max_instances,
    mutex_key: row.mutex_key || '',
    alert_enabled: row.alert_enabled,
    alert_channels: [...(row.alert_channels || [])],
  })
  const c = row.cron_expr || {}
  Object.assign(cronForm, {
    month: c.month != null ? String(c.month) : '',
    day: c.day != null ? String(c.day) : '',
    day_of_week: c.day_of_week != null ? String(c.day_of_week) : '',
    hour: c.hour != null ? String(c.hour) : '',
    minute: c.minute != null ? String(c.minute) : '',
  })
  if (row.handler_type === 'script') {
    scriptArgsText.value = ((row.params?.args || []) as string[]).join(' ')
  } else {
    paramsJsonText.value = JSON.stringify(row.params || {}, null, 2)
  }
  wechatUsersText.value = ((row.alert_config?.wechat_users || []) as string[]).join(', ')
  emailsText.value = ((row.alert_config?.emails || []) as string[]).join(', ')
  dialogVisible.value = true
}

function buildCronExpr() {
  const out: Record<string, any> = {}
  if (cronForm.month.trim()) out.month = cronForm.month.trim()
  if (cronForm.day.trim()) out.day = cronForm.day.trim()
  if (cronForm.day_of_week.trim()) out.day_of_week = cronForm.day_of_week.trim()
  if (cronForm.hour.trim()) out.hour = cronForm.hour.trim()
  if (cronForm.minute.trim()) out.minute = cronForm.minute.trim()
  return out
}

async function saveJob() {
  const alertConfig: Record<string, any> = {}
  const w = wechatUsersText.value.split(',').map((s) => s.trim()).filter(Boolean)
  const em = emailsText.value.split(',').map((s) => s.trim()).filter(Boolean)
  if (w.length) alertConfig.wechat_users = w
  if (em.length) alertConfig.emails = em

  let payload: Record<string, any>
  if (isReadonlyMode.value) {
    payload = {
      description: form.description,
      alert_enabled: form.alert_enabled,
      alert_channels: form.alert_channels,
      alert_config: alertConfig,
    }
    if (editingJobMode.value === 'external_sync') payload.enabled = form.enabled
  } else {
    let params: Record<string, any> = {}
    if (form.handler_type === 'script') {
      const args = scriptArgsText.value.trim() ? scriptArgsText.value.trim().split(/\s+/) : []
      params = { args }
    } else {
      try {
        params = JSON.parse(paramsJsonText.value || '{}')
      } catch {
        ElMessage.error('参数 JSON 格式非法')
        return
      }
    }
    payload = {
      name: form.name,
      category: form.category,
      description: form.description,
      handler_type: form.handler_type,
      handler_target: form.handler_target,
      params,
      execution_mode: form.handler_type === 'script' ? 'subprocess' : form.execution_mode,
      enabled: form.enabled,
      trigger_type: form.trigger_type,
      cron_expr: form.trigger_type === 'cron' ? buildCronExpr() : null,
      interval_seconds: form.trigger_type === 'interval' ? form.interval_seconds : null,
      skip_on_holiday: form.skip_on_holiday,
      timeout_seconds: form.timeout_seconds,
      max_instances: form.max_instances,
      mutex_key: form.mutex_key || null,
      alert_enabled: form.alert_enabled,
      alert_channels: form.alert_channels,
      alert_config: alertConfig,
    }
    if (!editingId.value) {
      payload.job_key = form.job_key
      payload.owner_node = form.owner_node
    }
  }

  saving.value = true
  try {
    if (editingId.value) {
      await scheduledJobsService.updateJob(editingId.value, payload)
      ElMessage.success('已更新（约 15 秒内热同步生效）')
    } else {
      await scheduledJobsService.createJob(payload)
      ElMessage.success('已创建')
    }
    dialogVisible.value = false
    await refreshAll()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '保存失败')
  } finally {
    saving.value = false
  }
}

async function sendTestAlert() {
  if (!editingId.value) return
  try {
    const res = await scheduledJobsService.testAlert(editingId.value)
    ElMessage.info(`测试完成：企微=${res.wechat ?? '跳过'}，邮件=${res.email ?? '跳过'}`)
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '测试告警失败')
  }
}

async function toggleJob(row: ScheduledJob, enabled: boolean) {
  try {
    await scheduledJobsService.toggleJob(row.id, enabled)
    ElMessage.success(enabled ? '已启用' : '已禁用')
    await refreshAll()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '操作失败')
  }
}

async function runNow(row: ScheduledJob) {
  try {
    const res = await scheduledJobsService.runJob(row.id)
    ElMessage.success(`已下发执行指令（${res.run_id.slice(0, 8)}）`)
    await refreshAll()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '触发失败')
  }
}

async function cancelRun(runId: string) {
  try {
    await ElMessageBox.confirm('确认请求强制终止该次任务执行？', '强制终止', { type: 'warning' })
    await scheduledJobsService.cancelRun(runId)
    ElMessage.success('已发送终止指令')
    await refreshAll()
  } catch (e: any) {
    if (e !== 'cancel') ElMessage.error(e?.response?.data?.detail || e?.message || '终止失败')
  }
}

async function removeJob(row: ScheduledJob) {
  try {
    await ElMessageBox.confirm(`确认删除任务「${row.name}」及其执行历史？`, '删除确认', { type: 'warning' })
    await scheduledJobsService.deleteJob(row.id)
    ElMessage.success('已删除')
    await refreshAll()
  } catch (e: any) {
    if (e !== 'cancel') ElMessage.error(e?.response?.data?.detail || e?.message || '删除失败')
  }
}

function viewJobHistory(row: ScheduledJob) {
  runFilter.job_id = row.id
  activeTab.value = 'runs'
  loadRuns()
}

async function openRunDrawer(runId: string) {
  activeRunDetail.value = await scheduledJobsService.getRun(runId)
  drawerVisible.value = true
}

async function reloadDrawer() {
  if (!activeRunDetail.value) return
  activeRunDetail.value = await scheduledJobsService.getRun(activeRunDetail.value.run_id)
}

onMounted(async () => {
  await Promise.all([loadOverview(), loadJobs()])
  schedulePoll()
})

onBeforeUnmount(() => {
  if (pollTimer) window.clearTimeout(pollTimer)
})
</script>

<style scoped>
.scheduled-jobs-view {
  padding: 16px;
}
.header-row {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 16px;
  gap: 12px;
}
.page-title {
  margin: 0;
  font-size: 20px;
}
.page-desc {
  margin: 4px 0 0;
  color: #6b7280;
  font-size: 13px;
}
.header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
.top-grid {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-bottom: 14px;
}
.nodes-row {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 10px;
}
.node-card :deep(.el-card__body) {
  padding: 12px 14px;
}
.node-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}
.node-name {
  font-weight: 600;
  font-size: 13px;
  flex: 1;
}
.status-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
}
.status-dot.online {
  background: #22c55e;
}
.status-dot.offline {
  background: #ef4444;
}
.node-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 12px;
  color: #6b7280;
}
.empty-node {
  color: #9ca3af;
  font-size: 13px;
}
.kpi-row {
  display: grid;
  grid-template-columns: repeat(5, minmax(110px, 1fr));
  gap: 10px;
}
.kpi-card {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  padding: 10px 14px;
  background: var(--el-bg-color);
}
.kpi-card.clickable {
  cursor: pointer;
}
.kpi-val {
  font-size: 20px;
  font-weight: 600;
}
.kpi-lbl {
  font-size: 12px;
  color: #6b7280;
  margin-top: 2px;
}
.filter-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}
.job-title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}
.muted {
  color: #6b7280;
}
.small {
  font-size: 12px;
}
.ml-1 {
  margin-left: 4px;
}
.mb-1 {
  margin-bottom: 4px;
}
.mb-3 {
  margin-bottom: 12px;
}
.mb-4 {
  margin-bottom: 16px;
}
.mt-3 {
  margin-top: 12px;
}
.text-primary {
  color: var(--el-color-primary);
}
.text-success {
  color: var(--el-color-success);
}
.text-danger {
  color: var(--el-color-danger);
}
.text-warning {
  color: var(--el-color-warning);
}
.log-box {
  background: #111827;
  color: #e5e7eb;
  padding: 12px;
  border-radius: 6px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 460px;
  overflow: auto;
}
.small-box {
  max-height: 150px;
}
</style>
