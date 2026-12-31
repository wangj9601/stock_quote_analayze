<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  scheduledJobsService,
  type BuiltinHandlerMeta,
  type ScheduledJob,
} from '@/services/scheduledJobs.service'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'

export interface JobEditSeed {
  mode: 'create' | 'edit' | 'handler' | 'script'
  job?: ScheduledJob
  handler?: BuiltinHandlerMeta
  scriptPath?: string
}

interface Props {
  modelValue: boolean
  seed: JobEditSeed | null
  builtinHandlers: BuiltinHandlerMeta[]
  whitelistedScripts: string[]
  categoryLabels: Record<string, string>
}

const props = defineProps<Props>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'saved'): void
}>()

const saving = ref(false)
const testingAlert = ref(false)
const editingId = ref<number | null>(null)
const editingJobMode = ref<string>('scheduled')

const isReadonlyMode = computed(
  () => editingJobMode.value === 'daemon' || editingJobMode.value === 'external_sync'
)

const sheetTitle = computed(() => (editingId.value ? '编辑定时任务' : '新建定时任务'))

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

const cronForm = reactive({
  month: '',
  day: '',
  day_of_week: 'mon-fri',
  hour: '16',
  minute: '30',
})

const scriptArgsText = ref('')
const paramsJsonText = ref('{}')
const wechatUsersText = ref('')
const emailsText = ref('')

function resetForm(): void {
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
  Object.assign(cronForm, {
    month: '',
    day: '',
    day_of_week: 'mon-fri',
    hour: '16',
    minute: '30',
  })
  scriptArgsText.value = ''
  paramsJsonText.value = '{}'
  wechatUsersText.value = ''
  emailsText.value = ''
}

function applySeed(seed: JobEditSeed | null): void {
  resetForm()
  if (!seed) return

  if (seed.mode === 'edit' && seed.job) {
    const row = seed.job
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
    return
  }

  if (seed.mode === 'handler' && seed.handler) {
    const h = seed.handler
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
    return
  }

  if (seed.mode === 'script' && seed.scriptPath) {
    form.handler_type = 'script'
    form.handler_target = seed.scriptPath
    form.category = 'script'
    const base = seed.scriptPath.split('/').pop()?.replace(/\.py$/i, '') || 'script'
    form.job_key = `script_${base}`
    form.name = base
  }
}

function buildCronExpr(): Record<string, any> {
  const out: Record<string, any> = {}
  if (cronForm.month.trim()) out.month = cronForm.month.trim()
  if (cronForm.day.trim()) out.day = cronForm.day.trim()
  if (cronForm.day_of_week.trim()) out.day_of_week = cronForm.day_of_week.trim()
  if (cronForm.hour.trim()) out.hour = cronForm.hour.trim()
  if (cronForm.minute.trim()) out.minute = cronForm.minute.trim()
  return out
}

async function saveJob(): Promise<void> {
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
    if (!form.name.trim()) {
      ElMessage.warning('请填写任务名称')
      return
    }
    if (!editingId.value && !form.job_key.trim()) {
      ElMessage.warning('请填写任务 key')
      return
    }
    if (!form.handler_target.trim()) {
      ElMessage.warning('请选择或填写执行体')
      return
    }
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
    emit('update:modelValue', false)
    emit('saved')
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '保存失败')
  } finally {
    saving.value = false
  }
}

async function sendTestAlert(): Promise<void> {
  if (!editingId.value) return
  testingAlert.value = true
  try {
    const res = await scheduledJobsService.testAlert(editingId.value)
    ElMessage.info(`测试完成：企微=${res.wechat ?? '跳过'}，邮件=${res.email ?? '跳过'}`)
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '测试告警失败')
  } finally {
    testingAlert.value = false
  }
}

watch(
  () => [props.modelValue, props.seed] as const,
  ([open, seed]) => {
    if (open) applySeed(seed)
  },
  { immediate: true }
)
</script>

<template>
  <MobileBottomSheet
    :model-value="modelValue"
    :title="sheetTitle"
    full-height
    @update:model-value="(val) => emit('update:modelValue', val)"
  >
    <div class="m-job-form">
      <div class="m-job-sec-title">基础信息</div>

      <label class="m-job-field">
        <span>任务 key *</span>
        <input
          v-model="form.job_key"
          class="m-job-input"
          :disabled="Boolean(editingId)"
          placeholder="如 daily_check"
        />
      </label>

      <label class="m-job-field">
        <span>任务名称 *</span>
        <input v-model="form.name" class="m-job-input" :disabled="isReadonlyMode" />
      </label>

      <div class="m-job-row-2">
        <label class="m-job-field">
          <span>分类</span>
          <select v-model="form.category" class="m-job-input" :disabled="isReadonlyMode">
            <option v-for="(label, k) in categoryLabels" :key="k" :value="k">{{ label }}</option>
          </select>
        </label>
        <label class="m-job-field">
          <span>归属节点</span>
          <input v-model="form.owner_node" class="m-job-input" :disabled="Boolean(editingId)" />
        </label>
      </div>

      <label class="m-job-field">
        <span>描述</span>
        <textarea v-model="form.description" rows="2" class="m-job-textarea" />
      </label>

      <template v-if="!isReadonlyMode">
        <div class="m-job-sec-title">执行体与参数</div>

        <div class="m-job-row-2">
          <label class="m-job-field">
            <span>执行体类型</span>
            <select
              v-model="form.handler_type"
              class="m-job-input"
              :disabled="Boolean(editingId && form.is_builtin)"
            >
              <option value="builtin">内置处理器</option>
              <option value="script">白名单脚本</option>
            </select>
          </label>
          <label class="m-job-field">
            <span>执行隔离</span>
            <select
              v-model="form.execution_mode"
              class="m-job-input"
              :disabled="form.handler_type === 'script'"
            >
              <option value="subprocess">子进程(可强杀)</option>
              <option value="thread">线程(轻量)</option>
            </select>
          </label>
        </div>

        <label class="m-job-field">
          <span>{{ form.handler_type === 'script' ? '白名单脚本 *' : '内置处理器 *' }}</span>
          <select
            v-if="form.handler_type === 'builtin'"
            v-model="form.handler_target"
            class="m-job-input"
            :disabled="Boolean(editingId && form.is_builtin)"
          >
            <option value="">请选择内置处理器</option>
            <option v-for="h in builtinHandlers" :key="h.key" :value="h.key">
              {{ h.name }} ({{ h.key }})
            </option>
          </select>
          <template v-else>
            <select v-model="form.handler_target" class="m-job-input">
              <option value="">选择白名单脚本或下方手动输入</option>
              <option v-for="s in whitelistedScripts" :key="s" :value="s">{{ s }}</option>
            </select>
            <input
              v-model="form.handler_target"
              class="m-job-input"
              placeholder="脚本路径或 module:xxx"
            />
          </template>
        </label>

        <label v-if="form.handler_type === 'script'" class="m-job-field">
          <span>脚本参数</span>
          <input v-model="scriptArgsText" class="m-job-input" placeholder="空格分隔，如 --dry-run" />
        </label>
        <label v-else class="m-job-field">
          <span>参数 JSON</span>
          <textarea v-model="paramsJsonText" rows="2" class="m-job-textarea m-code" placeholder="{}" />
        </label>

        <div class="m-job-sec-title">调度与运行治理</div>

        <div class="m-job-row-2">
          <label class="m-job-field">
            <span>触发方式</span>
            <select v-model="form.trigger_type" class="m-job-input">
              <option value="cron">Cron</option>
              <option value="interval">间隔</option>
              <option value="manual">手动</option>
            </select>
          </label>
          <label class="m-job-field">
            <span>休市跳过</span>
            <select v-model="form.skip_on_holiday" class="m-job-input">
              <option value="NONE">不跳过</option>
              <option value="CN">A股休市跳过</option>
              <option value="HK">港股休市跳过</option>
              <option value="BOTH">双边均休市跳过</option>
            </select>
          </label>
        </div>

        <div v-if="form.trigger_type === 'cron'" class="m-job-cron-grid">
          <label class="m-job-field">
            <span>月</span>
            <input v-model="cronForm.month" class="m-job-input" placeholder="*" />
          </label>
          <label class="m-job-field">
            <span>日</span>
            <input v-model="cronForm.day" class="m-job-input" placeholder="*" />
          </label>
          <label class="m-job-field">
            <span>周</span>
            <input v-model="cronForm.day_of_week" class="m-job-input" placeholder="mon-fri" />
          </label>
          <label class="m-job-field">
            <span>时</span>
            <input v-model="cronForm.hour" class="m-job-input" placeholder="16" />
          </label>
          <label class="m-job-field">
            <span>分</span>
            <input v-model="cronForm.minute" class="m-job-input" placeholder="30" />
          </label>
        </div>

        <label v-if="form.trigger_type === 'interval'" class="m-job-field">
          <span>间隔秒数（>= 30）</span>
          <input v-model.number="form.interval_seconds" type="number" min="30" step="60" class="m-job-input" />
        </label>

        <div class="m-job-row-2">
          <label class="m-job-field">
            <span>超时(秒)</span>
            <input v-model.number="form.timeout_seconds" type="number" min="0" step="300" class="m-job-input" />
          </label>
          <label class="m-job-field">
            <span>最大并发</span>
            <input v-model.number="form.max_instances" type="number" min="1" max="10" class="m-job-input" />
          </label>
        </div>

        <label class="m-job-field">
          <span>互斥键(可选)</span>
          <input v-model="form.mutex_key" class="m-job-input" placeholder="如 collection_global" />
        </label>
      </template>

      <div class="m-job-sec-title">失败 / 超时告警</div>

      <div class="m-job-switch-row">
        <span>启用告警</span>
        <el-switch v-model="form.alert_enabled" />
      </div>

      <div class="m-job-checks">
        <label class="m-job-check">
          <input v-model="form.alert_channels" type="checkbox" value="wechat" />
          <span>企业微信</span>
        </label>
        <label class="m-job-check">
          <input v-model="form.alert_channels" type="checkbox" value="email" />
          <span>邮件</span>
        </label>
      </div>

      <label class="m-job-field">
        <span>企微接收人</span>
        <input v-model="wechatUsersText" class="m-job-input" placeholder="逗号分隔，留空走全局默认" />
      </label>

      <label class="m-job-field">
        <span>邮件接收人</span>
        <input v-model="emailsText" class="m-job-input" placeholder="逗号分隔，留空走全局默认" />
      </label>
    </div>

    <template #footer>
      <div class="m-job-footer">
        <button
          v-if="editingId"
          type="button"
          class="m-btn"
          :disabled="testingAlert || saving"
          @click="sendTestAlert"
        >
          {{ testingAlert ? '测试中…' : '测试告警' }}
        </button>
        <button type="button" class="m-btn" @click="emit('update:modelValue', false)">取消</button>
        <button type="button" class="m-btn m-btn--primary" :disabled="saving" @click="saveJob">
          {{ saving ? '保存中…' : '保存' }}
        </button>
      </div>
    </template>
  </MobileBottomSheet>
</template>

<style scoped>
.m-job-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-job-sec-title {
  margin-top: 6px;
  padding-bottom: 4px;
  border-bottom: 1px solid var(--m-divider);
  font-size: 13px;
  font-weight: 600;
  color: var(--m-brand);
}

.m-job-row-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.m-job-cron-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.m-job-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--m-muted);
}

.m-job-input,
.m-job-textarea {
  width: 100%;
  box-sizing: border-box;
  font-size: 16px;
  padding: 8px 10px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-sm);
  background: var(--m-surface);
  color: var(--m-ink);
}

.m-job-input {
  min-height: 44px;
}

.m-job-input:disabled,
.m-job-textarea:disabled {
  opacity: 0.6;
  background: var(--m-surface-2);
}

.m-job-switch-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 44px;
  font-size: 14px;
}

.m-job-checks {
  display: flex;
  gap: 16px;
}

.m-job-check {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 44px;
  font-size: 14px;
}

.m-job-check input {
  width: 20px;
  height: 20px;
}

.m-job-footer {
  display: flex;
  align-items: center;
  gap: 8px;
}

.m-job-footer .m-btn {
  flex: 1 1 0;
}
</style>
