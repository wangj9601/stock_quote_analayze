<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { loginLogsService, type LoginLogItem } from '@/services/loginLogs.service'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import MobileCardList from '@/mobile/components/MobileCardList.vue'
import MobileFilterBar, { type MobileFilterQuickItem } from '@/mobile/components/MobileFilterBar.vue'

const QUICK_ITEMS: MobileFilterQuickItem[] = [
  { value: 'all', label: '全部' },
  { value: 'true', label: '成功' },
  { value: 'false', label: '失败' },
]

const PAGE_SIZE = 20

const loading = ref(false)
const error = ref('')
const logs = ref<LoginLogItem[]>([])
const total = ref(0)
const page = ref(1)

const filters = reactive<{
  channel: string
  username: string
  start_date: string
  end_date: string
  success: 'all' | 'true' | 'false'
}>({
  channel: '',
  username: '',
  start_date: '',
  end_date: '',
  success: 'all',
})

const filterSheetOpen = ref(false)
const draftFilter = reactive({
  channel: '',
  username: '',
  start_date: '',
  end_date: '',
  success: 'all' as 'all' | 'true' | 'false',
})

const detailSheetOpen = ref(false)
const selectedLog = ref<LoginLogItem | null>(null)

const activeFilterCount = computed(() => {
  let count = 0
  if (filters.channel) count += 1
  if (filters.username.trim()) count += 1
  if (filters.start_date) count += 1
  if (filters.end_date) count += 1
  if (filters.success !== 'all') count += 1
  return count
})

function formatTime(v?: string | null): string {
  if (!v) return '—'
  return v.replace('T', ' ').slice(0, 19)
}

function channelLabel(ch?: string): string {
  return ch === 'admin' ? '管理端' : '网站用户'
}

async function queryLogs(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const successParam =
      filters.success === 'true' ? true : filters.success === 'false' ? false : undefined
    const res = await loginLogsService.query({
      channel: filters.channel || undefined,
      username: filters.username.trim() || undefined,
      start_date: filters.start_date || undefined,
      end_date: filters.end_date || undefined,
      success: successParam,
      page: page.value,
      page_size: PAGE_SIZE,
    })
    logs.value = res.items ?? []
    total.value = res.total ?? 0
  } catch (e: any) {
    error.value = e?.response?.data?.detail || e?.message || '查询登录日志失败'
    logs.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

function handleQuickSuccessChange(val: string): void {
  if (val === 'true' || val === 'false' || val === 'all') {
    filters.success = val
    page.value = 1
    void queryLogs()
  }
}

function openFilterSheet(): void {
  draftFilter.channel = filters.channel
  draftFilter.username = filters.username
  draftFilter.start_date = filters.start_date
  draftFilter.end_date = filters.end_date
  draftFilter.success = filters.success
  filterSheetOpen.value = true
}

function applyFilter(): void {
  filters.channel = draftFilter.channel
  filters.username = draftFilter.username
  filters.start_date = draftFilter.start_date
  filters.end_date = draftFilter.end_date
  filters.success = draftFilter.success
  filterSheetOpen.value = false
  page.value = 1
  void queryLogs()
}

function resetFilter(): void {
  draftFilter.channel = ''
  draftFilter.username = ''
  draftFilter.start_date = ''
  draftFilter.end_date = ''
  draftFilter.success = 'all'
  filters.channel = ''
  filters.username = ''
  filters.start_date = ''
  filters.end_date = ''
  filters.success = 'all'
  filterSheetOpen.value = false
  page.value = 1
  void queryLogs()
}

function handlePageChange(nextPage: number): void {
  page.value = nextPage
  void queryLogs()
}

function openDetail(item: LoginLogItem): void {
  selectedLog.value = item
  detailSheetOpen.value = true
}

onMounted(() => {
  void queryLogs()
})
</script>

<template>
  <div class="m-login-logs-pane">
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
      empty-text="暂无登录日志"
      :page="page"
      :page-size="PAGE_SIZE"
      :total="total"
      @retry="queryLogs"
      @page-change="handlePageChange"
    >
      <button
        v-for="item in logs"
        :key="item.id"
        type="button"
        class="m-card m-log-card"
        @click="openDetail(item)"
      >
        <div class="m-log-top">
          <div class="m-log-user">
            <span class="m-log-username">{{ item.username || '—' }}</span>
            <el-tag size="small" effect="plain">{{ channelLabel(item.channel) }}</el-tag>
          </div>
          <el-tag :type="item.success ? 'success' : 'danger'" size="small">
            {{ item.success ? '成功' : '失败' }}
          </el-tag>
        </div>

        <div class="m-log-meta">
          <span class="m-code">IP: {{ item.ip || '—' }}</span>
          <span class="m-num">{{ formatTime(item.created_at) }}</span>
        </div>

        <p v-if="!item.success && item.failure_reason" class="m-log-reason">
          失败原因：{{ item.failure_reason }}
        </p>
      </button>
    </MobileCardList>

    <!-- 筛选抽屉 -->
    <MobileBottomSheet v-model="filterSheetOpen" title="筛选登录日志">
      <div class="m-sheet-form">
        <label class="m-field">
          <span class="m-field-label">用户名（模糊匹配）</span>
          <input
            v-model="draftFilter.username"
            type="text"
            class="m-input"
            placeholder="输入用户名"
          />
        </label>
        <label class="m-field">
          <span class="m-field-label">登录渠道</span>
          <select v-model="draftFilter.channel" class="m-input">
            <option value="">全部渠道</option>
            <option value="user">网站用户</option>
            <option value="admin">管理端</option>
          </select>
        </label>
        <label class="m-field">
          <span class="m-field-label">登录结果</span>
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
    <MobileBottomSheet v-model="detailSheetOpen" title="登录日志详情">
      <dl v-if="selectedLog" class="m-detail-list">
        <div class="m-detail-row">
          <dt>用户名</dt>
          <dd>{{ selectedLog.username || '—' }}</dd>
        </div>
        <div class="m-detail-row">
          <dt>用户 ID</dt>
          <dd class="m-num">{{ selectedLog.user_id ?? '—' }}</dd>
        </div>
        <div class="m-detail-row">
          <dt>渠道</dt>
          <dd>{{ channelLabel(selectedLog.channel) }}</dd>
        </div>
        <div class="m-detail-row">
          <dt>状态</dt>
          <dd>
            <el-tag :type="selectedLog.success ? 'success' : 'danger'" size="small">
              {{ selectedLog.success ? '成功' : '失败' }}
            </el-tag>
          </dd>
        </div>
        <div class="m-detail-row">
          <dt>登录时间</dt>
          <dd class="m-num">{{ formatTime(selectedLog.created_at) }}</dd>
        </div>
        <div class="m-detail-row">
          <dt>IP 地址</dt>
          <dd class="m-code">{{ selectedLog.ip || '—' }}</dd>
        </div>
        <div v-if="selectedLog.failure_reason" class="m-detail-row is-block">
          <dt>失败原因</dt>
          <dd class="m-tone-rise">{{ selectedLog.failure_reason }}</dd>
        </div>
        <div class="m-detail-row is-block">
          <dt>User-Agent</dt>
          <dd class="m-ua">{{ selectedLog.user_agent || '—' }}</dd>
        </div>
      </dl>
    </MobileBottomSheet>
  </div>
</template>

<style scoped>
.m-login-logs-pane {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-log-card {
  width: 100%;
  text-align: left;
  display: flex;
  flex-direction: column;
  gap: 6px;
  cursor: pointer;
}

.m-log-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-log-user {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.m-log-username {
  font-size: 15px;
  font-weight: 600;
  color: var(--m-ink);
  word-break: break-all;
}

.m-log-meta {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: var(--m-muted);
}

.m-log-reason {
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

.m-ua {
  font-size: 12px;
  color: var(--m-muted);
  line-height: 1.5;
}
</style>
