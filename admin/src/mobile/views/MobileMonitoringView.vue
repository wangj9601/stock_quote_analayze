<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import * as echarts from 'echarts'
import { ElMessage, ElMessageBox } from 'element-plus'
import { systemMonitoringApi } from '@/services/systemMonitoring'
import { useMobileTheme } from '@/mobile/composables/useMobileTheme'
import MobileCardList from '@/mobile/components/MobileCardList.vue'
import MobileStatStrip, { type MobileStatItem } from '@/mobile/components/MobileStatStrip.vue'

interface AlertItem {
  id: number
  level: string
  title: string
  message: string
  source?: string
  timestamp?: string
  acknowledged?: boolean
}

const ALERT_PAGE_SIZE = 15

const { isDark } = useMobileTheme()

const autoRefresh = ref(false)
const lastUpdated = ref('')
const refreshingAll = ref(false)

const overviewLoading = ref(false)
const overviewError = ref('')
const overviewData = reactive({
  status: 'unknown',
  alerts: { total_24h: 0, critical_24h: 0 },
  performance: { uptime: 0, process_count: 0 },
})

const healthLoading = ref(false)
const healthError = ref('')
const systemHealth = reactive({
  cpu_usage: 0,
  memory_usage: 0,
  disk_usage: 0,
  services: {} as Record<string, string>,
})

const metricsTimeRange = ref<'1h' | '6h' | '12h' | '1d'>('1h')
const metricsLoading = ref(false)
const metricsError = ref('')
const metricsData = ref<{
  timestamps?: string[]
  cpuUsage?: number[]
  memoryUsage?: number[]
  diskUsage?: number[]
} | null>(null)

const alertsLoading = ref(false)
const alertsError = ref('')
const alerts = ref<AlertItem[]>([])
const alertPage = ref(1)
const alertFilter = reactive<{
  level: string
  acknowledged: '' | 'false' | 'true'
}>({
  level: '',
  acknowledged: '',
})

const chartElRef = ref<HTMLDivElement | null>(null)
let metricsChart: echarts.ECharts | null = null
let resizeObserver: ResizeObserver | null = null
let pollTimer: number | null = null

const overviewStats = computed<MobileStatItem[]>(() => {
  const status = String(overviewData.status || 'unknown')
  const statusTone =
    status === 'healthy'
      ? 'fall'
      : status === 'degraded' || status === 'warning'
        ? 'warn'
        : status === 'unhealthy' || status === 'critical'
          ? 'rise'
          : 'neutral'
  const alerts24h = Number(overviewData.alerts?.total_24h ?? 0)
  const uptime = Number(overviewData.performance?.uptime ?? 0)
  const processCount = Number(overviewData.performance?.process_count ?? 0)

  return [
    { key: 'status', label: '系统状态', value: status, tone: statusTone, clickable: false },
    {
      key: 'alerts',
      label: '24h 告警',
      value: alerts24h,
      tone: alerts24h > 0 ? 'warn' : 'neutral',
      clickable: false,
    },
    { key: 'uptime', label: '运行时间', value: `${uptime.toFixed(1)}h`, tone: 'brand', clickable: false },
    { key: 'proc', label: '进程数量', value: processCount, tone: 'neutral', clickable: false },
  ]
})

const serviceEntries = computed(() =>
  Object.entries(systemHealth.services || {}).map(([key, status]) => ({
    key,
    label: getServiceDisplayName(key),
    status,
  }))
)

const pagedAlerts = computed(() => {
  const start = (alertPage.value - 1) * ALERT_PAGE_SIZE
  return alerts.value.slice(start, start + ALERT_PAGE_SIZE)
})

function getServiceDisplayName(service: string): string {
  const names: Record<string, string> = {
    database: '数据库',
    api_server: 'API服务器',
    scheduler: '调度器',
  }
  return names[service] || service
}

function getServiceStatusType(status: string): 'primary' | 'success' | 'warning' | 'info' | 'danger' {
  const types: Record<string, 'primary' | 'success' | 'warning' | 'info' | 'danger'> = {
    healthy: 'success',
    degraded: 'warning',
    unhealthy: 'danger',
    unknown: 'info',
  }
  return types[status] || 'info'
}

function getAlertLevelType(level: string): 'primary' | 'success' | 'warning' | 'info' | 'danger' {
  const types: Record<string, 'primary' | 'success' | 'warning' | 'info' | 'danger'> = {
    CRITICAL: 'danger',
    HIGH: 'warning',
    MEDIUM: 'info',
    LOW: 'success',
  }
  return types[level] || 'info'
}

function getProgressStatus(pct: number): '' | 'success' | 'warning' | 'exception' {
  if (pct >= 90) return 'exception'
  if (pct >= 70) return 'warning'
  return 'success'
}

function formatDateTime(ts?: string): string {
  if (!ts) return '—'
  const d = new Date(ts)
  return Number.isNaN(d.getTime()) ? ts : d.toLocaleString('zh-CN')
}

function markUpdated(): void {
  const now = new Date()
  lastUpdated.value = now.toLocaleTimeString('zh-CN', { hour12: false })
}

function cssVar(name: string, fallback: string): string {
  if (typeof window === 'undefined') return fallback
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback
}

function paintChart(): void {
  const el = chartElRef.value
  const data = metricsData.value
  if (!el || !data || metricsError.value) return

  if (!metricsChart) {
    metricsChart = echarts.init(el)
  }

  const muted = cssVar('--m-muted', '#4b5866')
  const divider = cssVar('--m-divider', '#e7e2d9')
  const brand = cssVar('--m-brand', '#234e70')
  const rise = cssVar('--m-rise', '#c23b3b')
  const fall = cssVar('--m-fall', '#2f9e6b')

  metricsChart.setOption(
    {
      tooltip: { trigger: 'axis', confine: true },
      legend: {
        data: ['CPU', '内存', '磁盘'],
        top: 0,
        textStyle: { color: muted, fontSize: 11 },
      },
      grid: { left: 40, right: 12, top: 32, bottom: 26 },
      xAxis: {
        type: 'category',
        data: data.timestamps || [],
        axisLabel: { color: muted, fontSize: 10 },
      },
      yAxis: {
        type: 'value',
        max: 100,
        axisLabel: { color: muted, fontSize: 10, formatter: '{value}%' },
        splitLine: { lineStyle: { type: 'dashed', color: divider } },
      },
      series: [
        {
          name: 'CPU',
          type: 'line',
          smooth: true,
          showSymbol: false,
          itemStyle: { color: brand },
          data: (data.cpuUsage || []).map((v) => Number((v * 100).toFixed(1))),
        },
        {
          name: '内存',
          type: 'line',
          smooth: true,
          showSymbol: false,
          itemStyle: { color: rise },
          data: (data.memoryUsage || []).map((v) => Number((v * 100).toFixed(1))),
        },
        {
          name: '磁盘',
          type: 'line',
          smooth: true,
          showSymbol: false,
          itemStyle: { color: fall },
          data: (data.diskUsage || []).map((v) => Number((v * 100).toFixed(1))),
        },
      ],
    },
    true
  )
  metricsChart.resize()
}

async function refreshOverview(): Promise<void> {
  overviewLoading.value = true
  overviewError.value = ''
  try {
    const res = (await systemMonitoringApi.getOverview()) as { data?: Record<string, unknown> }
    Object.assign(overviewData, res?.data ?? {})
  } catch (e: any) {
    overviewError.value = e?.response?.data?.detail || e?.message || '获取监控概览失败'
  } finally {
    overviewLoading.value = false
  }
}

async function refreshSystemHealth(): Promise<void> {
  healthLoading.value = true
  healthError.value = ''
  try {
    const res = (await systemMonitoringApi.getSystemHealth()) as { data?: Record<string, unknown> }
    Object.assign(systemHealth, res?.data ?? {})
  } catch (e: any) {
    healthError.value = e?.response?.data?.detail || e?.message || '获取系统健康状态失败'
  } finally {
    healthLoading.value = false
  }
}

async function refreshMetrics(): Promise<void> {
  metricsLoading.value = true
  metricsError.value = ''
  try {
    const res = (await systemMonitoringApi.getMetrics(metricsTimeRange.value)) as { data?: any }
    metricsData.value = res?.data ?? {}
    await nextTick()
    paintChart()
  } catch (e: any) {
    metricsError.value = e?.response?.data?.detail || e?.message || '获取性能指标失败'
  } finally {
    metricsLoading.value = false
  }
}

async function refreshAlerts(): Promise<void> {
  alertsLoading.value = true
  alertsError.value = ''
  try {
    const ackParam =
      alertFilter.acknowledged === 'true'
        ? true
        : alertFilter.acknowledged === 'false'
          ? false
          : undefined
    const res = (await systemMonitoringApi.getAlerts({
      limit: 100,
      level: alertFilter.level || undefined,
      acknowledged: ackParam,
    })) as { data?: AlertItem[] }
    alerts.value = Array.isArray(res?.data) ? res.data : []
    alertPage.value = 1
  } catch (e: any) {
    alertsError.value = e?.response?.data?.detail || e?.message || '获取告警列表失败'
  } finally {
    alertsLoading.value = false
  }
}

async function refreshAll(): Promise<void> {
  refreshingAll.value = true
  try {
    await Promise.all([
      refreshOverview(),
      refreshSystemHealth(),
      refreshMetrics(),
      refreshAlerts(),
    ])
    markUpdated()
  } finally {
    refreshingAll.value = false
  }
}

async function acknowledgeAlert(alert: AlertItem): Promise<void> {
  try {
    await ElMessageBox.confirm(`确认标记告警「${alert.title}」为已确认？`, '确认告警', {
      type: 'warning',
    })
    await systemMonitoringApi.acknowledgeAlert(alert.id, { acknowledged_by: 'admin' })
    ElMessage.success('告警已确认')
    await refreshAlerts()
  } catch (e: any) {
    if (e !== 'cancel') {
      ElMessage.error(e?.response?.data?.detail || e?.message || '确认告警失败')
    }
  }
}

async function resolveAlert(alert: AlertItem): Promise<void> {
  try {
    await ElMessageBox.confirm(`确定要解决告警「${alert.title}」吗？`, '解决告警', {
      type: 'warning',
    })
    await systemMonitoringApi.resolveAlert(alert.id, 'admin')
    ElMessage.success('告警已解决')
    await Promise.all([refreshAlerts(), refreshOverview()])
  } catch (e: any) {
    if (e !== 'cancel') {
      ElMessage.error(e?.response?.data?.detail || e?.message || '解决告警失败')
    }
  }
}

function syncAutoRefreshTimer(): void {
  if (pollTimer) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
  if (autoRefresh.value) {
    pollTimer = window.setInterval(() => {
      void refreshAll()
    }, 30000)
  }
}

watch(autoRefresh, () => {
  syncAutoRefreshTimer()
})

watch(isDark, () => {
  paintChart()
})

onMounted(() => {
  if (typeof ResizeObserver !== 'undefined' && chartElRef.value) {
    resizeObserver = new ResizeObserver(() => {
      metricsChart?.resize()
    })
    resizeObserver.observe(chartElRef.value)
  }
  void refreshAll()
})

onBeforeUnmount(() => {
  if (pollTimer) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
  resizeObserver?.disconnect()
  resizeObserver = null
  metricsChart?.dispose()
  metricsChart = null
})
</script>

<template>
  <div class="m-page m-mon-page">
    <!-- 顶部刷新控制条 -->
    <div class="m-card m-mon-topbar">
      <div class="m-mon-topbar-left">
        <label class="m-mon-auto-label">
          <el-switch v-model="autoRefresh" />
          <span>自动刷新 (30s)</span>
        </label>
        <span class="m-mon-updated m-num">
          {{ lastUpdated ? `更新于 ${lastUpdated}` : '待加载' }}
        </span>
      </div>
      <button type="button" class="m-btn m-btn--primary" :disabled="refreshingAll" @click="refreshAll">
        {{ refreshingAll ? '刷新中…' : '刷新' }}
      </button>
    </div>

    <!-- 2x2 概览指标 -->
    <div v-if="overviewError" class="m-card m-mon-err" role="alert">
      <span class="m-mon-err-msg">{{ overviewError }}</span>
      <button type="button" class="m-btn" @click="refreshOverview">重试</button>
    </div>
    <MobileStatStrip v-else :items="overviewStats" :loading="overviewLoading && !lastUpdated" :columns="2" />

    <!-- 系统健康与服务状态网格 -->
    <section class="m-card m-mon-section">
      <div class="m-card-head">
        <h3 class="m-section-title">服务健康与资源</h3>
        <button type="button" class="m-mon-link-btn" @click="refreshSystemHealth">刷新</button>
      </div>

      <div v-if="healthError" class="m-mon-err-inline" role="alert">
        <span class="m-mon-err-msg">{{ healthError }}</span>
        <button type="button" class="m-btn" @click="refreshSystemHealth">重试</button>
      </div>

      <div v-else-if="healthLoading && !serviceEntries.length" class="m-skeleton m-mon-sk" />

      <template v-else>
        <div class="m-mon-bars">
          <div class="m-mon-bar-item">
            <div class="m-mon-bar-head">
              <span>CPU</span>
              <span class="m-num">{{ Number(systemHealth.cpu_usage || 0).toFixed(1) }}%</span>
            </div>
            <el-progress
              :percentage="Math.min(100, Number(systemHealth.cpu_usage || 0))"
              :status="getProgressStatus(Number(systemHealth.cpu_usage || 0))"
              :show-text="false"
            />
          </div>
          <div class="m-mon-bar-item">
            <div class="m-mon-bar-head">
              <span>内存</span>
              <span class="m-num">{{ Number(systemHealth.memory_usage || 0).toFixed(1) }}%</span>
            </div>
            <el-progress
              :percentage="Math.min(100, Number(systemHealth.memory_usage || 0))"
              :status="getProgressStatus(Number(systemHealth.memory_usage || 0))"
              :show-text="false"
            />
          </div>
          <div class="m-mon-bar-item">
            <div class="m-mon-bar-head">
              <span>磁盘</span>
              <span class="m-num">{{ Number(systemHealth.disk_usage || 0).toFixed(1) }}%</span>
            </div>
            <el-progress
              :percentage="Math.min(100, Number(systemHealth.disk_usage || 0))"
              :status="getProgressStatus(Number(systemHealth.disk_usage || 0))"
              :show-text="false"
            />
          </div>
        </div>

        <div v-if="serviceEntries.length" class="m-mon-svc-grid">
          <div v-for="svc in serviceEntries" :key="svc.key" class="m-mon-svc-card">
            <span class="m-mon-svc-name">{{ svc.label }}</span>
            <el-tag :type="getServiceStatusType(svc.status)" size="small">{{ svc.status }}</el-tag>
          </div>
        </div>
        <p v-else class="m-muted m-mon-empty-note">暂无服务健康状态</p>
      </template>
    </section>

    <!-- 性能趋势图表 -->
    <section class="m-card m-mon-section">
      <div class="m-card-head">
        <h3 class="m-section-title">性能趋势</h3>
        <div class="m-mon-range-group" role="group" aria-label="时间范围">
          <button
            v-for="opt in [
              { value: '1h', label: '1h' },
              { value: '6h', label: '6h' },
              { value: '1d', label: '24h' },
            ]"
            :key="opt.value"
            type="button"
            class="m-mon-range-btn"
            :class="{ 'is-active': metricsTimeRange === opt.value }"
            @click="
              metricsTimeRange = opt.value as '1h' | '6h' | '1d';
              refreshMetrics()
            "
          >
            {{ opt.label }}
          </button>
        </div>
      </div>

      <div v-if="metricsError" class="m-mon-err-inline" role="alert">
        <span class="m-mon-err-msg">{{ metricsError }}</span>
        <button type="button" class="m-btn" @click="refreshMetrics">重试</button>
      </div>
      <div v-show="!metricsError" ref="chartElRef" class="m-mon-chart" />
    </section>

    <!-- 活跃告警卡片流 -->
    <section class="m-mon-alerts-sec">
      <div class="m-card m-mon-alert-filter">
        <h3 class="m-section-title">活跃告警</h3>
        <div class="m-mon-filter-row">
          <select v-model="alertFilter.level" class="m-mon-select" aria-label="告警级别" @change="refreshAlerts">
            <option value="">全部级别</option>
            <option value="CRITICAL">严重</option>
            <option value="HIGH">高</option>
            <option value="MEDIUM">中</option>
            <option value="LOW">低</option>
          </select>
          <select
            v-model="alertFilter.acknowledged"
            class="m-mon-select"
            aria-label="确认状态"
            @change="refreshAlerts"
          >
            <option value="">全部状态</option>
            <option value="false">未确认</option>
            <option value="true">已确认</option>
          </select>
        </div>
      </div>

      <MobileCardList
        :loading="alertsLoading"
        :error="alertsError"
        :empty="!alerts.length"
        empty-text="暂无匹配告警"
        :page="alertPage"
        :page-size="ALERT_PAGE_SIZE"
        :total="alerts.length"
        @retry="refreshAlerts"
        @page-change="(p) => (alertPage = p)"
      >
        <article v-for="item in pagedAlerts" :key="item.id" class="m-card m-mon-alert-card">
          <div class="m-mon-alert-head">
            <div class="m-mon-alert-tags">
              <el-tag :type="getAlertLevelType(item.level)" size="small">{{ item.level }}</el-tag>
              <el-tag :type="item.acknowledged ? 'success' : 'warning'" size="small">
                {{ item.acknowledged ? '已确认' : '未确认' }}
              </el-tag>
            </div>
            <span class="m-muted m-mon-alert-time m-num">{{ formatDateTime(item.timestamp) }}</span>
          </div>

          <div class="m-mon-alert-title">{{ item.title }}</div>
          <div v-if="item.source" class="m-muted m-mon-alert-source">来源：{{ item.source }}</div>
          <p class="m-mon-alert-msg">{{ item.message }}</p>

          <div class="m-mon-alert-actions">
            <button
              v-if="!item.acknowledged"
              type="button"
              class="m-btn"
              @click="acknowledgeAlert(item)"
            >
              确认
            </button>
            <button type="button" class="m-btn m-btn--danger" @click="resolveAlert(item)">
              解决
            </button>
          </div>
        </article>
      </MobileCardList>
    </section>
  </div>
</template>

<style scoped>
.m-mon-page {
  gap: 10px;
}

.m-mon-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-mon-topbar-left {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.m-mon-auto-label {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 44px;
  font-size: 13px;
  font-weight: 500;
}

.m-mon-updated {
  font-size: 11px;
  color: var(--m-muted);
}

.m-mon-err,
.m-mon-err-inline {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-rise);
  background: var(--m-rise-soft);
}

.m-mon-err-msg {
  font-size: 13px;
  color: var(--m-rise);
}

.m-mon-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-mon-link-btn {
  min-width: 44px;
  min-height: 44px;
  padding: 0 8px;
  border: none;
  background: transparent;
  color: var(--m-brand);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.m-mon-sk {
  height: 110px;
}

.m-mon-bars {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.m-mon-bar-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.m-mon-bar-head {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: var(--m-muted);
}

.m-mon-svc-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.m-mon-svc-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 10px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-divider);
  background: var(--m-surface-2);
}

.m-mon-svc-name {
  font-size: 13px;
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-mon-empty-note {
  margin: 0;
  font-size: 12px;
}

.m-mon-range-group {
  display: inline-flex;
  gap: 4px;
}

.m-mon-range-btn {
  min-width: 44px;
  min-height: 44px;
  padding: 0 10px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
  color: var(--m-muted);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.m-mon-range-btn.is-active {
  border-color: var(--m-brand);
  background: var(--m-brand);
  color: #ffffff;
}

.m-mon-chart {
  width: 100%;
  height: 240px;
}

.m-mon-alerts-sec {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-mon-alert-filter {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.m-mon-filter-row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.m-mon-select {
  width: 100%;
  min-height: 44px;
  padding: 0 10px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface);
  color: var(--m-ink);
  font-size: 16px;
}

.m-mon-alert-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.m-mon-alert-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-mon-alert-tags {
  display: flex;
  align-items: center;
  gap: 6px;
}

.m-mon-alert-time {
  font-size: 11px;
}

.m-mon-alert-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--m-ink);
}

.m-mon-alert-source {
  font-size: 12px;
}

.m-mon-alert-msg {
  margin: 0;
  font-size: 13px;
  line-height: 1.45;
  color: var(--m-muted);
  word-break: break-word;
}

.m-mon-alert-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 6px;
  border-top: 1px solid var(--m-divider);
}
</style>
