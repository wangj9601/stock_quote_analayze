<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { pushService, type EmailSendLogResponse } from '@/services/push.service'
import { usersService } from '@/services/users.service'
import type { User } from '@/types/users.types'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import MobileCardList from '@/mobile/components/MobileCardList.vue'
import MobileFilterBar, { type MobileFilterQuickItem } from '@/mobile/components/MobileFilterBar.vue'

const REPORT_TYPE_LABELS: Record<string, string> = {
  summary: '汇总报告',
  detailed: '详细报告',
  gms_daily: '自选股GSM策略指标信号列表',
  urt_daily: '自选股上升趋势策略信号列表',
  csb_daily: '自选股通道突破策略信号列表',
  volume_aberration: '成交量异动榜',
  triple_volume_observe_scan: '3倍量观察-爆量扫描',
  triple_volume_observe_eval: '3倍量观察-策略复核',
}

const QUICK_ITEMS: MobileFilterQuickItem[] = [
  { value: 'all', label: '全部' },
  { value: 'true', label: '成功' },
  { value: 'false', label: '失败' },
]

const PAGE_SIZE = 20

const router = useRouter()

const loading = ref(false)
const error = ref('')
const logs = ref<EmailSendLogResponse[]>([])
const userOptions = ref<User[]>([])
const page = ref(1)
const total = ref(0)

const filters = reactive<{
  user_id: number | ''
  start_date: string
  end_date: string
  success: 'all' | 'true' | 'false'
}>({
  user_id: '',
  start_date: '',
  end_date: '',
  success: 'all',
})

const filterSheetOpen = ref(false)
const draftFilter = reactive<{
  user_id: number | ''
  start_date: string
  end_date: string
  success: 'all' | 'true' | 'false'
}>({
  user_id: '',
  start_date: '',
  end_date: '',
  success: 'all',
})

const detailSheetOpen = ref(false)
const selectedLog = ref<EmailSendLogResponse | null>(null)

const activeFilterCount = computed(() => {
  let count = 0
  if (filters.user_id !== '') count += 1
  if (filters.start_date) count += 1
  if (filters.end_date) count += 1
  if (filters.success !== 'all') count += 1
  return count
})

function formatTime(raw?: string | null): string {
  if (!raw) return '—'
  return raw.replace('T', ' ').slice(0, 19)
}

function reportTypeLabel(type?: string): string {
  if (!type) return '—'
  return REPORT_TYPE_LABELS[type] ?? type
}

async function loadUserOptions(): Promise<void> {
  try {
    const res = await usersService.getUsers(1, 500)
    userOptions.value = res.data ?? []
  } catch {
    userOptions.value = []
  }
}

async function loadLogs(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const successParam =
      filters.success === 'true' ? true : filters.success === 'false' ? false : undefined
    const baseParams = {
      user_id: filters.user_id === '' ? undefined : Number(filters.user_id),
      start_date: filters.start_date || undefined,
      end_date: filters.end_date || undefined,
      success: successParam,
      limit: PAGE_SIZE,
    }
    const list = await pushService.getEmailLogs({
      ...baseParams,
      offset: (page.value - 1) * PAGE_SIZE,
    })
    const fetched = Array.isArray(list) ? list : []
    if (page.value > 1 && fetched.length === 0) {
      page.value -= 1
      total.value = page.value * PAGE_SIZE
      ElMessage.info('已是最后一页')
      if (logs.value.length === 0) {
        const prevList = await pushService.getEmailLogs({
          ...baseParams,
          offset: (page.value - 1) * PAGE_SIZE,
        })
        logs.value = Array.isArray(prevList) ? prevList : []
      }
      return
    }
    logs.value = fetched
    if (logs.value.length < PAGE_SIZE) {
      total.value = (page.value - 1) * PAGE_SIZE + logs.value.length
    } else {
      total.value = page.value * PAGE_SIZE + 1
    }
  } catch (e: any) {
    error.value = e?.response?.data?.detail || e?.message || '查询报告发送日志失败'
    logs.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

function handleQuickSuccessChange(val: string): void {
  if (val === 'all' || val === 'true' || val === 'false') {
    filters.success = val
    page.value = 1
    void loadLogs()
  }
}

function openFilterSheet(): void {
  draftFilter.user_id = filters.user_id
  draftFilter.start_date = filters.start_date
  draftFilter.end_date = filters.end_date
  draftFilter.success = filters.success
  filterSheetOpen.value = true
}

function applyFilter(): void {
  filters.user_id = draftFilter.user_id
  filters.start_date = draftFilter.start_date
  filters.end_date = draftFilter.end_date
  filters.success = draftFilter.success
  filterSheetOpen.value = false
  page.value = 1
  void loadLogs()
}

function resetFilter(): void {
  draftFilter.user_id = ''
  draftFilter.start_date = ''
  draftFilter.end_date = ''
  draftFilter.success = 'all'
  filters.user_id = ''
  filters.start_date = ''
  filters.end_date = ''
  filters.success = 'all'
  filterSheetOpen.value = false
  page.value = 1
  void loadLogs()
}

function handlePageChange(nextPage: number): void {
  page.value = nextPage
  void loadLogs()
}

function openDetail(item: EmailSendLogResponse): void {
  selectedLog.value = item
  detailSheetOpen.value = true
}

function goReportDetail(recordId: number): void {
  detailSheetOpen.value = false
  void router.push(`/m/reports/${recordId}`)
}

onMounted(() => {
  void loadUserOptions()
  void loadLogs()
})
</script>

<template>
  <div class="m-report-logs-pane">
    <MobileFilterBar
      :quick-items="QUICK_ITEMS"
      :model-value="filters.success"
      :filter-count="activeFilterCount"
      @update:model-value="handleQuickSuccessChange"
      @open-filter="openFilterSheet"
    />

    <MobileCardList
      :loading="loading"
      :error="error"
      :empty="logs.length === 0"
      empty-text="暂无报告发送日志"
      :page="page"
      :page-size="PAGE_SIZE"
      :total="total"
      @retry="loadLogs"
      @page-change="handlePageChange"
    >
      <button
        v-for="item in logs"
        :key="item.id"
        type="button"
        class="m-card m-rlog-card"
        @click="openDetail(item)"
      >
        <div class="m-rlog-top">
          <div class="m-rlog-recipient">
            <span class="m-rlog-user">{{ item.username || `用户#${item.user_id}` }}</span>
            <span class="m-rlog-email">{{ item.to_email || '—' }}</span>
          </div>
          <el-tag :type="item.success ? 'success' : 'danger'" size="small">
            {{ item.success ? '成功' : '失败' }}
          </el-tag>
        </div>

        <p class="m-rlog-subject">{{ item.subject || '无主题' }}</p>

        <div class="m-rlog-meta">
          <span class="m-rlog-type">{{ reportTypeLabel(item.report_type) }}</span>
          <span class="m-num">{{ formatTime(item.sent_at) }}</span>
        </div>

        <p v-if="!item.success && item.error_message" class="m-rlog-err">
          {{ item.error_message }}
        </p>
      </button>
    </MobileCardList>

    <!-- 筛选抽屉 -->
    <MobileBottomSheet v-model="filterSheetOpen" title="筛选发送日志">
      <div class="m-sheet-form">
        <label class="m-field">
          <span class="m-field-label">用户</span>
          <select v-model="draftFilter.user_id" class="m-input">
            <option value="">全部用户</option>
            <option v-for="u in userOptions" :key="u.id" :value="u.id">
              {{ u.username }} ({{ u.email }})
            </option>
          </select>
        </label>
        <label class="m-field">
          <span class="m-field-label">发送结果</span>
          <select v-model="draftFilter.success" class="m-input">
            <option value="all">全部</option>
            <option value="true">成功</option>
            <option value="false">失败</option>
          </select>
        </label>
        <label class="m-field">
          <span class="m-field-label">开始日期</span>
          <input v-model="draftFilter.start_date" type="date" class="m-input" />
        </label>
        <label class="m-field">
          <span class="m-field-label">结束日期</span>
          <input v-model="draftFilter.end_date" type="date" class="m-input" />
        </label>
      </div>
      <template #footer>
        <div class="m-sheet-footer-row">
          <button type="button" class="m-btn" @click="resetFilter">重置</button>
          <button type="button" class="m-btn m-btn--primary" @click="applyFilter">查询</button>
        </div>
      </template>
    </MobileBottomSheet>

    <!-- 详情抽屉 -->
    <MobileBottomSheet v-model="detailSheetOpen" title="发送日志详情">
      <dl v-if="selectedLog" class="m-detail-list">
        <div class="m-detail-row">
          <dt>用户</dt>
          <dd>{{ selectedLog.username || `用户#${selectedLog.user_id}` }}</dd>
        </div>
        <div class="m-detail-row">
          <dt>收件人</dt>
          <dd>{{ selectedLog.to_email || '—' }}</dd>
        </div>
        <div class="m-detail-row">
          <dt>报告类型</dt>
          <dd>{{ reportTypeLabel(selectedLog.report_type) }}</dd>
        </div>
        <div class="m-detail-row">
          <dt>发送结果</dt>
          <dd>
            <el-tag :type="selectedLog.success ? 'success' : 'danger'" size="small">
              {{ selectedLog.success ? '成功' : '失败' }}
            </el-tag>
          </dd>
        </div>
        <div class="m-detail-row">
          <dt>发送时间</dt>
          <dd class="m-num">{{ formatTime(selectedLog.sent_at) }}</dd>
        </div>
        <div class="m-detail-row is-block">
          <dt>邮件主题</dt>
          <dd>{{ selectedLog.subject || '—' }}</dd>
        </div>
        <div v-if="selectedLog.error_message" class="m-detail-row is-block">
          <dt>失败原因</dt>
          <dd class="m-tone-rise">{{ selectedLog.error_message }}</dd>
        </div>
      </dl>
      <template v-if="selectedLog?.push_record_id" #footer>
        <button
          type="button"
          class="m-btn m-btn--primary m-full-btn"
          @click="goReportDetail(selectedLog.push_record_id!)"
        >
          查看报告详情 (#{{ selectedLog.push_record_id }})
        </button>
      </template>
    </MobileBottomSheet>
  </div>
</template>

<style scoped>
.m-report-logs-pane {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-rlog-card {
  width: 100%;
  text-align: left;
  display: flex;
  flex-direction: column;
  gap: 6px;
  cursor: pointer;
}

.m-rlog-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.m-rlog-recipient {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.m-rlog-user {
  font-size: 14px;
  font-weight: 600;
  color: var(--m-ink);
}

.m-rlog-email {
  font-size: 12px;
  color: var(--m-muted);
  word-break: break-all;
}

.m-rlog-subject {
  margin: 0;
  font-size: 13px;
  color: var(--m-ink);
  line-height: 1.45;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.m-rlog-meta {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--m-muted);
}

.m-rlog-type {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-rlog-err {
  margin: 0;
  font-size: 12px;
  color: var(--m-rise);
  line-height: 1.4;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.m-sheet-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.m-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.m-field-label {
  font-size: 13px;
  font-weight: 500;
  color: var(--m-muted);
}

.m-input {
  width: 100%;
  min-height: 44px;
  padding: 8px 12px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface);
  color: var(--m-ink);
  font-size: 16px;
  box-sizing: border-box;
}

.m-sheet-footer-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.m-detail-list {
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-detail-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--m-divider);
}

.m-detail-row.is-block {
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}

.m-detail-row dt {
  font-size: 12px;
  color: var(--m-muted);
  flex-shrink: 0;
}

.m-detail-row dd {
  margin: 0;
  font-size: 14px;
  color: var(--m-ink);
  word-break: break-all;
}

.m-full-btn {
  width: 100%;
}
</style>
