<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { pushService, type UserPushConfigResponse } from '@/services/push.service'
import { usersService } from '@/services/users.service'
import type { User } from '@/types/users.types'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'
import MobileCardList from '@/mobile/components/MobileCardList.vue'

const REPORT_TYPE_OPTIONS = [
  { value: 'gms_daily', label: '自选股GSM策略指标信号列表' },
  { value: 'urt_daily', label: '自选股上升趋势策略信号列表' },
  { value: 'csb_daily', label: '自选股通道突破策略信号列表' },
  { value: 'volume_aberration', label: '成交量异动榜' },
  { value: 'triple_volume_observe_scan', label: '3倍量观察-爆量扫描' },
  { value: 'triple_volume_observe_eval', label: '3倍量观察-策略复核' },
]

const REPORT_TYPE_LABELS: Record<string, string> = {
  summary: '汇总报告',
  detailed: '详细报告',
  ...Object.fromEntries(REPORT_TYPE_OPTIONS.map((o) => [o.value, o.label])),
}

const PUSH_TIME_OPTIONS = (() => {
  const opts: string[] = []
  for (let h = 0; h < 24; h++) {
    opts.push(`${String(h).padStart(2, '0')}:00`)
    opts.push(`${String(h).padStart(2, '0')}:30`)
  }
  return opts
})()

const PAGE_SIZE = 20

interface EnrichedPushConfig extends UserPushConfigResponse {
  username: string
  email: string
  report_type_label: string
}

const loading = ref(false)
const error = ref('')
const saving = ref(false)
const togglingId = ref<number | null>(null)
const triggeringId = ref<number | null>(null)

const configs = ref<UserPushConfigResponse[]>([])
const users = ref<User[]>([])
const page = ref(1)

const sheetOpen = ref(false)
const isEditing = ref(false)
const form = reactive({
  config_id: 0,
  user_id: 0,
  username: '',
  enabled: true,
  channels: ['email'] as string[],
  push_times: ['09:00', '15:00'] as string[],
  report_type: 'gms_daily',
  wechat_notify_text: '',
  wechat_app_profile: '',
})

const userMap = computed(() => {
  const map: Record<number, User> = {}
  for (const u of users.value) map[u.id] = u
  return map
})

const displayList = computed<EnrichedPushConfig[]>(() =>
  configs.value.map((c) => {
    const u = userMap.value[c.user_id]
    return {
      ...c,
      username: u?.username ?? `用户${c.user_id}`,
      email: u?.email ?? '—',
      report_type_label: REPORT_TYPE_LABELS[c.report_type] ?? c.report_type,
    }
  })
)

const pagedList = computed(() => {
  const start = (page.value - 1) * PAGE_SIZE
  return displayList.value.slice(start, start + PAGE_SIZE)
})

function channelSummary(channels?: string[]): string {
  if (!channels?.length) return '未设置'
  return channels.map((c) => (c === 'email' ? '邮件' : c === 'wechat' ? '微信' : c)).join(' / ')
}

function parseUserIds(raw: string): string[] {
  return Array.from(
    new Set(
      raw
        .replace(/[，；;]/g, ',')
        .split(/[\s,]+/)
        .map((s) => s.trim())
        .filter(Boolean)
    )
  )
}

async function loadConfigs(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const [configList, userRes] = await Promise.all([
      pushService.getAllPushConfigs(500, 0),
      usersService.getUsers(1, 500),
    ])
    configs.value = Array.isArray(configList) ? configList : []
    users.value = userRes.data ?? []
  } catch (e: any) {
    error.value = e?.response?.data?.detail || e?.message || '加载推送配置失败'
    configs.value = []
  } finally {
    loading.value = false
  }
}

function openCreateSheet(): void {
  isEditing.value = false
  form.config_id = 0
  form.user_id = users.value[0]?.id ?? 0
  form.username = ''
  form.enabled = true
  form.channels = ['email']
  form.push_times = ['09:00', '15:00']
  form.report_type = 'gms_daily'
  form.wechat_notify_text = ''
  form.wechat_app_profile = ''
  sheetOpen.value = true
}

function openEditSheet(item: EnrichedPushConfig): void {
  isEditing.value = true
  form.config_id = item.id
  form.user_id = item.user_id
  form.username = item.username
  form.enabled = item.enabled
  form.channels = Array.isArray(item.channels) ? [...item.channels] : []
  form.push_times = Array.isArray(item.push_times) ? [...item.push_times] : []
  form.report_type = item.report_type || 'gms_daily'
  form.wechat_notify_text = Array.isArray(item.wechat_notify_userids)
    ? item.wechat_notify_userids.join(', ')
    : ''
  form.wechat_app_profile = item.wechat_app_profile ?? ''
  sheetOpen.value = true
}

function toggleChannel(ch: string): void {
  if (form.channels.includes(ch)) {
    form.channels = form.channels.filter((x) => x !== ch)
  } else {
    form.channels = [...form.channels, ch]
  }
}

function togglePushTime(t: string): void {
  if (form.push_times.includes(t)) {
    form.push_times = form.push_times.filter((x) => x !== t)
  } else {
    form.push_times = [...form.push_times, t].sort()
  }
}

async function submitSheet(): Promise<void> {
  saving.value = true
  try {
    const notifyIds = parseUserIds(form.wechat_notify_text)
    const profile = form.wechat_app_profile.trim()

    if (isEditing.value) {
      await pushService.adminUpdatePushConfigByConfigId(form.config_id, {
        enabled: form.enabled,
        channels: form.channels,
        push_times: form.push_times,
        report_type: form.report_type,
        wechat_notify_userids: notifyIds,
        wechat_app_profile: profile,
      })
      ElMessage.success('推送配置已保存')
    } else {
      if (!form.user_id) {
        ElMessage.warning('请选择用户')
        saving.value = false
        return
      }
      await pushService.createPushConfig(form.user_id, {
        enabled: form.enabled,
        channels: form.channels,
        push_times: form.push_times,
        report_type: form.report_type,
        wechat_notify_userids: notifyIds.length ? notifyIds : undefined,
        wechat_app_profile: profile || undefined,
      })
      ElMessage.success('已添加推送任务')
    }
    sheetOpen.value = false
    await loadConfigs()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '保存失败')
  } finally {
    saving.value = false
  }
}

async function toggleEnabled(item: EnrichedPushConfig, nextEnabled: boolean): Promise<void> {
  togglingId.value = item.id
  try {
    await pushService.adminUpdatePushConfigByConfigId(item.id, { enabled: nextEnabled })
    const target = configs.value.find((c) => c.id === item.id)
    if (target) {
      target.enabled = nextEnabled
    }
    ElMessage.success(nextEnabled ? '已启用推送' : '已停用推送')
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '状态更新失败')
  } finally {
    togglingId.value = null
  }
}

async function handleTrigger(item: EnrichedPushConfig): Promise<void> {
  const label = `${item.username} - ${item.report_type_label}`
  const tip = item.enabled
    ? `确定立即向该用户推送「${label}」吗？将按当前配置渠道发送，不受定时时间限制。`
    : `该推送任务当前未启用，确定仍要强制立即推送「${label}」吗？`
  try {
    await ElMessageBox.confirm(tip, '立即推送确认', {
      type: item.enabled ? 'warning' : 'error',
      confirmButtonText: '立即推送',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }

  triggeringId.value = item.id
  try {
    const res = await pushService.triggerPushConfigById(item.id, { force: !item.enabled })
    if (res.success) {
      if (!res.record_id) {
        ElMessage.warning(res.message || '当日没有可推送内容，未发送')
      } else {
        ElMessage.success(res.message || '推送成功')
      }
    } else {
      ElMessage.error(res.message || '推送失败')
    }
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '立即推送失败')
  } finally {
    triggeringId.value = null
  }
}

async function handleDelete(item: EnrichedPushConfig): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除推送任务「${item.username} - ${item.report_type_label}」吗？`,
      '确认删除',
      {
        type: 'warning',
        confirmButtonText: '确认删除',
        cancelButtonText: '取消',
      }
    )
  } catch {
    return
  }

  try {
    await pushService.deletePushConfigByConfigId(item.id)
    ElMessage.success('已删除该推送任务')
    await loadConfigs()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '删除失败')
  }
}

onMounted(() => {
  void loadConfigs()
})
</script>

<template>
  <div class="m-push-pane">
    <div class="m-pane-toolbar">
      <button type="button" class="m-btn m-btn--primary m-grow-btn" @click="openCreateSheet">
        + 添加推送任务
      </button>
      <button type="button" class="m-btn" :disabled="loading" @click="loadConfigs">
        刷新
      </button>
    </div>

    <MobileCardList
      :loading="loading"
      :error="error"
      :empty="pagedList.length === 0"
      empty-text="暂无推送配置"
      :page="page"
      :page-size="PAGE_SIZE"
      :total="displayList.length"
      @retry="loadConfigs"
      @page-change="(p) => (page = p)"
    >
      <article v-for="item in pagedList" :key="item.id" class="m-card m-push-card">
        <div class="m-push-top" @click="openEditSheet(item)">
          <div class="m-push-user-wrap">
            <span class="m-push-user">{{ item.username }}</span>
            <span class="m-push-email">{{ item.email }}</span>
          </div>
          <div class="m-push-switch-wrap" @click.stop>
            <el-switch
              :model-value="item.enabled"
              :loading="togglingId === item.id"
              @change="(val: string | number | boolean) => toggleEnabled(item, Boolean(val))"
            />
          </div>
        </div>

        <div class="m-push-summary" @click="openEditSheet(item)">
          <div class="m-push-row">
            <span class="m-push-k">报告类型</span>
            <span class="m-push-v">{{ item.report_type_label }}</span>
          </div>
          <div class="m-push-row">
            <span class="m-push-k">推送渠道</span>
            <span class="m-push-v">{{ channelSummary(item.channels) }}</span>
          </div>
          <div class="m-push-row">
            <span class="m-push-k">推送时间</span>
            <span class="m-push-v m-num">
              {{ item.push_times?.length ? item.push_times.join('、') : '未设置' }}
            </span>
          </div>
        </div>

        <div class="m-push-actions">
          <button
            type="button"
            class="m-action-btn is-warn"
            :disabled="triggeringId === item.id"
            @click="handleTrigger(item)"
          >
            {{ triggeringId === item.id ? '推送中...' : '立即推送' }}
          </button>
          <button type="button" class="m-action-btn is-brand" @click="openEditSheet(item)">
            编辑配置
          </button>
          <button type="button" class="m-action-btn is-danger" @click="handleDelete(item)">
            删除
          </button>
        </div>
      </article>
    </MobileCardList>

    <!-- 新增/编辑推送配置 -->
    <MobileBottomSheet
      v-model="sheetOpen"
      :title="isEditing ? `编辑推送：${form.username}` : '添加推送任务'"
      full-height
    >
      <div class="m-sheet-form">
        <label v-if="!isEditing" class="m-field">
          <span class="m-field-label">选择用户 *</span>
          <select v-model="form.user_id" class="m-input">
            <option v-for="u in users" :key="u.id" :value="u.id">
              {{ u.username }} ({{ u.email }})
            </option>
          </select>
        </label>

        <div class="m-switch-row">
          <span class="m-field-label">启用推送</span>
          <el-switch v-model="form.enabled" />
        </div>

        <div class="m-field">
          <span class="m-field-label">推送渠道</span>
          <div class="m-chip-row">
            <button
              type="button"
              class="m-chip"
              :class="{ 'is-active': form.channels.includes('email') }"
              @click="toggleChannel('email')"
            >
              邮件 (email)
            </button>
            <button
              type="button"
              class="m-chip"
              :class="{ 'is-active': form.channels.includes('wechat') }"
              @click="toggleChannel('wechat')"
            >
              微信 (wechat)
            </button>
          </div>
        </div>

        <label class="m-field">
          <span class="m-field-label">报告类型</span>
          <select v-model="form.report_type" class="m-input">
            <option v-for="opt in REPORT_TYPE_OPTIONS" :key="opt.value" :value="opt.value">
              {{ opt.label }}
            </option>
          </select>
        </label>

        <div class="m-field">
          <span class="m-field-label">
            推送时间（已选 <span class="m-num">{{ form.push_times.length }}</span> 个）
          </span>
          <div class="m-time-grid">
            <button
              v-for="t in PUSH_TIME_OPTIONS"
              :key="t"
              type="button"
              class="m-time-chip m-num"
              :class="{ 'is-active': form.push_times.includes(t) }"
              @click="togglePushTime(t)"
            >
              {{ t }}
            </button>
          </div>
        </div>

        <label class="m-field">
          <span class="m-field-label">企微接收人覆盖（可选，逗号或空格分隔）</span>
          <input
            v-model="form.wechat_notify_text"
            type="text"
            class="m-input"
            placeholder="留空则使用账号默认绑定"
          />
        </label>

        <label class="m-field">
          <span class="m-field-label">企微应用 profile（可选）</span>
          <input
            v-model="form.wechat_app_profile"
            type="text"
            class="m-input"
            placeholder="留空=默认；填 B 则使用 WECHAT_B_* 配置"
          />
        </label>
      </div>
      <template #footer>
        <div class="m-sheet-footer-row">
          <button type="button" class="m-btn" @click="sheetOpen = false">取消</button>
          <button type="button" class="m-btn m-btn--primary" :disabled="saving" @click="submitSheet">
            {{ saving ? '保存中...' : '确定保存' }}
          </button>
        </div>
      </template>
    </MobileBottomSheet>
  </div>
</template>

<style scoped>
.m-push-pane {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-pane-toolbar {
  display: flex;
  gap: 8px;
}

.m-grow-btn {
  flex: 1 1 auto;
}

.m-push-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.m-push-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  cursor: pointer;
}

.m-push-user-wrap {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.m-push-user {
  font-size: 15px;
  font-weight: 600;
  color: var(--m-ink);
}

.m-push-email {
  font-size: 12px;
  color: var(--m-muted);
  word-break: break-all;
}

.m-push-switch-wrap {
  min-width: 44px;
  min-height: 44px;
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
}

.m-push-summary {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border-radius: var(--m-radius-sm);
  background: var(--m-surface-2);
  cursor: pointer;
}

.m-push-row {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 10px;
  font-size: 12px;
}

.m-push-k {
  color: var(--m-muted);
  flex-shrink: 0;
}

.m-push-v {
  color: var(--m-ink);
  text-align: right;
  word-break: break-word;
}

.m-push-actions {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
  padding-top: 4px;
}

.m-action-btn {
  min-height: 44px;
  min-width: 44px;
  padding: 0 8px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
  color: var(--m-ink);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}

.m-action-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.m-action-btn.is-brand {
  border-color: var(--m-brand);
  background: var(--m-brand-soft);
  color: var(--m-brand);
}

.m-action-btn.is-warn {
  border-color: var(--m-warn);
  background: var(--m-warn-soft);
  color: var(--m-warn);
}

.m-action-btn.is-danger {
  border-color: var(--m-rise);
  background: var(--m-rise-soft);
  color: var(--m-rise);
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

.m-switch-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 44px;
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

.m-chip-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.m-chip {
  min-height: 44px;
  padding: 0 12px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
  color: var(--m-ink);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}

.m-chip.is-active {
  border-color: var(--m-brand);
  background: var(--m-brand-soft);
  color: var(--m-brand);
  font-weight: 600;
}

.m-time-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
}

.m-time-chip {
  min-height: 44px;
  padding: 0 4px;
  border-radius: var(--m-radius-sm);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
  color: var(--m-muted);
  font-size: 12px;
  cursor: pointer;
}

.m-time-chip.is-active {
  border-color: var(--m-brand);
  background: var(--m-brand);
  color: #ffffff;
  font-weight: 600;
}

.m-sheet-footer-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}
</style>
