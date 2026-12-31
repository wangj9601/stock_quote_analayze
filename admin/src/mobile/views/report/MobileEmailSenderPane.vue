<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { pushService, type EmailSenderConfigUpdateRequest } from '@/services/push.service'
import MobileBottomSheet from '@/mobile/components/MobileBottomSheet.vue'

const loading = ref(false)
const hasLoadedOnce = ref(false)
const error = ref('')
const saving = ref(false)
const testing = ref(false)
const testSheetOpen = ref(false)
const testToEmail = ref('')

const form = reactive({
  host: '',
  port: 587,
  username: '',
  password: '',
  from_email: '',
  from_name: '股票分析系统',
  use_tls: true,
  updated_at: '',
})

async function loadConfig(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const res = await pushService.getEmailSenderConfig()
    form.host = res.host ?? ''
    form.port = res.port ?? 587
    form.username = res.username ?? ''
    form.password = ''
    form.from_email = res.from_email ?? ''
    form.from_name = res.from_name ?? '股票分析系统'
    form.use_tls = res.use_tls ?? true
    form.updated_at = res.updated_at ?? ''
    hasLoadedOnce.value = true
  } catch (e: any) {
    error.value = e?.response?.data?.detail || e?.message || '加载发件邮箱配置失败'
  } finally {
    loading.value = false
  }
}

async function handleSave(): Promise<void> {
  saving.value = true
  try {
    const payload: EmailSenderConfigUpdateRequest = {
      host: form.host.trim() || undefined,
      port: Number(form.port) || 587,
      username: form.username.trim() || undefined,
      from_email: form.from_email.trim() || undefined,
      from_name: form.from_name.trim() || undefined,
      use_tls: form.use_tls,
    }
    if (form.password) {
      payload.password = form.password
    }
    await pushService.updateEmailSenderConfig(payload)
    ElMessage.success('发件邮箱配置已保存')
    form.password = ''
    await loadConfig()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '保存配置失败')
  } finally {
    saving.value = false
  }
}

async function handleTestSend(): Promise<void> {
  if (!testToEmail.value.trim()) {
    ElMessage.warning('请输入收件邮箱')
    return
  }
  testing.value = true
  try {
    const res = await pushService.testEmailSenderConfig(testToEmail.value.trim())
    if (res.success) {
      ElMessage.success('测试邮件已发送')
      testSheetOpen.value = false
      testToEmail.value = ''
    } else {
      ElMessage.error(res.message || '发送测试邮件失败')
    }
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '发送测试邮件失败')
  } finally {
    testing.value = false
  }
}

onMounted(() => {
  void loadConfig()
})
</script>

<template>
  <div class="m-sender-pane">
    <div v-if="error" class="m-error-banner" role="alert">
      <div class="m-error-text">
        <strong>加载失败</strong>
        <span>{{ error }}</span>
      </div>
      <button type="button" class="m-btn m-btn--primary" @click="loadConfig">
        重新加载
      </button>
    </div>

    <section v-if="loading" class="m-card m-sender-skeleton" aria-busy="true">
      <div class="m-skeleton m-sk-row" />
      <div class="m-skeleton m-sk-row" />
      <div class="m-skeleton m-sk-row" />
    </section>

    <section v-else-if="hasLoadedOnce && !error" class="m-card m-sender-card">
      <div class="m-card-head">
        <h3 class="m-section-title">SMTP 发件服务器</h3>
        <span v-if="form.updated_at" class="m-muted m-num m-updated-at">
          {{ form.updated_at.replace('T', ' ').slice(0, 16) }}
        </span>
      </div>

      <div class="m-form-col">
        <label class="m-field">
          <span class="m-field-label">SMTP 主机</span>
          <input v-model="form.host" type="text" class="m-input" placeholder="例如 smtp.qq.com" />
        </label>

        <label class="m-field">
          <span class="m-field-label">端口</span>
          <input
            v-model.number="form.port"
            type="number"
            min="1"
            max="65535"
            class="m-input m-num"
          />
        </label>

        <label class="m-field">
          <span class="m-field-label">SMTP 用户名</span>
          <input
            v-model="form.username"
            type="text"
            class="m-input"
            placeholder="SMTP 登录用户名"
            autocomplete="off"
          />
        </label>

        <label class="m-field">
          <span class="m-field-label">密码 / 授权码</span>
          <input
            v-model="form.password"
            type="password"
            class="m-input"
            placeholder="不修改请留空"
            autocomplete="new-password"
          />
        </label>

        <label class="m-field">
          <span class="m-field-label">发件人邮箱</span>
          <input
            v-model="form.from_email"
            type="email"
            class="m-input"
            placeholder="显示的发件人邮箱"
          />
        </label>

        <label class="m-field">
          <span class="m-field-label">发件人名称</span>
          <input
            v-model="form.from_name"
            type="text"
            class="m-input"
            placeholder="例如：股票分析系统"
          />
        </label>

        <div class="m-switch-row">
          <span class="m-field-label">启用 TLS 加密</span>
          <el-switch v-model="form.use_tls" />
        </div>

        <div class="m-sender-actions">
          <button type="button" class="m-btn m-btn--primary" :disabled="saving" @click="handleSave">
            {{ saving ? '保存中...' : '保存配置' }}
          </button>
          <button type="button" class="m-btn" :disabled="testing" @click="testSheetOpen = true">
            发送测试邮件
          </button>
        </div>
      </div>
    </section>

    <MobileBottomSheet v-model="testSheetOpen" title="发送测试邮件">
      <div class="m-form-col">
        <label class="m-field">
          <span class="m-field-label">收件邮箱 *</span>
          <input
            v-model="testToEmail"
            type="email"
            class="m-input"
            placeholder="请输入测试收件邮箱"
          />
        </label>
      </div>
      <template #footer>
        <div class="m-sheet-footer-row">
          <button type="button" class="m-btn" @click="testSheetOpen = false">取消</button>
          <button
            type="button"
            class="m-btn m-btn--primary"
            :disabled="testing || !testToEmail.trim()"
            @click="handleTestSend"
          >
            {{ testing ? '发送中...' : '发送测试' }}
          </button>
        </div>
      </template>
    </MobileBottomSheet>
  </div>
</template>

<style scoped>
.m-sender-pane {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-error-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px;
  border-radius: var(--m-radius-md);
  border: 1px solid var(--m-rise);
  background: var(--m-rise-soft);
}

.m-error-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 13px;
  color: var(--m-ink);
}

.m-error-text strong {
  color: var(--m-rise);
}

.m-sender-skeleton {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-sk-row {
  height: 44px;
}

.m-updated-at {
  font-size: 11px;
}

.m-form-col {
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

.m-switch-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 44px;
  padding-top: 2px;
}

.m-sender-actions {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  padding-top: 4px;
}

.m-sheet-footer-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}
</style>
