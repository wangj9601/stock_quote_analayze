<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Moon, Sunny } from '@element-plus/icons-vue'
import '@/mobile/styles/m-tokens.css'
import '@/mobile/styles/m-shell.css'
import { useAuthStore } from '@/stores/auth'
import { sanitizeAdminRedirect, setStoredUiMode } from '@/utils/viewportRouter'
import { useMobileTheme } from '@/mobile/composables/useMobileTheme'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
const { isDark, toggleTheme, applyForRoute } = useMobileTheme()

applyForRoute(true)
onMounted(() => {
  applyForRoute(true)
})

const form = reactive({
  username: '',
  password: '',
})

const loading = ref(false)
const error = ref('')

function handleSwitchDesktop(): void {
  setStoredUiMode('desktop')
  void router.replace({
    path: '/login',
    query: route.query,
  })
}

async function handleLogin(): Promise<void> {
  if (!form.username || !form.password) {
    error.value = '请输入用户名和密码'
    return
  }

  loading.value = true
  error.value = ''

  try {
    await authStore.login({
      username: form.username,
      password: form.password,
    })

    const rawRedirect = Array.isArray(route.query.redirect)
      ? route.query.redirect[0]
      : (route.query.redirect as string | undefined)
    const target = sanitizeAdminRedirect(rawRedirect, {
      mobile: true,
      baseUrl: import.meta.env.BASE_URL,
    })
    await router.replace(target)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '登录失败'
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="m-login-shell">
    <header class="m-login-bar">
      <div class="m-login-bar-actions">
        <button
          type="button"
          class="m-login-tool-btn"
          :aria-label="isDark ? '切换浅色主题' : '切换深色主题'"
          :title="isDark ? '切换浅色主题' : '切换深色主题'"
          @click="toggleTheme"
        >
          <el-icon :size="18">
            <Sunny v-if="isDark" />
            <Moon v-else />
          </el-icon>
        </button>

        <button
          type="button"
          class="m-login-tool-btn m-login-desktop-btn"
          @click="handleSwitchDesktop"
        >
          桌面版
        </button>
      </div>
    </header>

    <main class="m-login-stage">
      <section class="m-login-card" aria-label="管理员登录">
        <header class="m-login-mast">
          <span class="m-login-badge">管理端 · 移动版</span>
          <h1 class="m-login-brand">冰枫堂</h1>
          <p class="m-login-sub">量化分析与任务运维控制台</p>
        </header>

        <form class="m-login-form" novalidate @submit.prevent="handleLogin">
          <div class="m-login-field-group">
            <label for="m-username" class="m-login-label">用户名</label>
            <input
              id="m-username"
              v-model="form.username"
              name="username"
              type="text"
              required
              autocomplete="username"
              spellcheck="false"
              class="m-login-input"
              :class="{ 'is-invalid': Boolean(error) }"
              placeholder="请输入管理员用户名"
              :aria-invalid="error ? 'true' : undefined"
              :aria-describedby="error ? 'm-login-error' : undefined"
            />
          </div>

          <div class="m-login-field-group">
            <label for="m-password" class="m-login-label">密码</label>
            <input
              id="m-password"
              v-model="form.password"
              name="password"
              type="password"
              required
              autocomplete="current-password"
              class="m-login-input"
              :class="{ 'is-invalid': Boolean(error) }"
              placeholder="请输入密码"
              :aria-invalid="error ? 'true' : undefined"
              :aria-describedby="error ? 'm-login-error' : undefined"
            />
          </div>

          <p
            v-if="error"
            id="m-login-error"
            role="alert"
            data-testid="login-error"
            class="m-login-error"
          >
            {{ error }}
          </p>

          <button
            type="submit"
            class="m-login-submit"
            :disabled="loading"
            :aria-busy="loading"
          >
            <svg
              v-if="loading"
              class="m-login-spinner"
              xmlns="http://www.w3.org/2000/svg"
              fill="none"
              viewBox="0 0 24 24"
              aria-hidden="true"
            >
              <circle cx="12" cy="12" r="9" stroke="currentColor" stroke-width="2" opacity="0.35" />
              <path
                d="M12 3a9 9 0 0 1 9 9"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
              />
            </svg>
            <span>{{ loading ? '登录中…' : '登录' }}</span>
          </button>
        </form>
      </section>
    </main>

    <footer class="m-login-footer">
      <a href="https://beian.miit.gov.cn/" target="_blank" rel="noopener noreferrer">
        京ICP备18061239号-1
      </a>
    </footer>
  </div>
</template>

<style scoped>
.m-login-shell {
  min-height: 100dvh;
  display: flex;
  flex-direction: column;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
  background: var(--m-bg, #f3f1ec);
  color: var(--m-ink, #1a2332);
  padding-top: var(--m-safe-top, env(safe-area-inset-top, 0px));
  padding-left: var(--m-safe-left, env(safe-area-inset-left, 0px));
  padding-right: var(--m-safe-right, env(safe-area-inset-right, 0px));
  padding-bottom: var(--m-safe-bottom, env(safe-area-inset-bottom, 0px));
}

.m-login-bar {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  padding: 10px 14px 4px;
  flex-shrink: 0;
}

.m-login-bar-actions {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.m-login-tool-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 44px;
  min-height: 44px;
  padding: 0 12px;
  border-radius: var(--m-radius-sm, 6px);
  border: 1px solid var(--m-border, #d8d2c7);
  background: var(--m-surface, #ffffff);
  color: var(--m-ink, #1a2332);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.m-login-tool-btn:active {
  background: var(--m-surface-2, #f7f4ee);
}

.m-login-stage {
  flex: 1 1 auto;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px 16px 24px;
}

.m-login-card {
  width: min(100%, 400px);
  padding: 28px 20px;
  border-radius: var(--m-radius-lg, 14px);
  border: 1px solid var(--m-border, #d8d2c7);
  background: var(--m-surface, #ffffff);
  box-shadow: var(--m-shadow-md, 0 8px 24px rgba(26, 35, 50, 0.14));
}

.m-login-mast {
  text-align: center;
  margin-bottom: 24px;
}

.m-login-badge {
  display: inline-flex;
  align-items: center;
  padding: 3px 10px;
  border-radius: var(--m-radius-pill, 999px);
  background: var(--m-accent-soft, rgba(215, 181, 109, 0.2));
  color: var(--m-brand, #234e70);
  font-size: 12px;
  font-weight: 600;
  margin-bottom: 10px;
}

.m-login-brand {
  margin: 0;
  font-size: 28px;
  font-weight: 700;
  line-height: 1.2;
  letter-spacing: 0.12em;
  color: var(--m-brand, #234e70);
}

.m-login-sub {
  margin: 8px 0 0;
  font-size: 13px;
  line-height: 1.4;
  color: var(--m-muted, #4b5866);
}

.m-login-form {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.m-login-field-group {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.m-login-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--m-ink, #1a2332);
}

.m-login-input {
  display: block;
  width: 100%;
  box-sizing: border-box;
  min-height: 48px;
  padding: 12px 14px;
  border-radius: var(--m-radius-sm, 6px);
  border: 1px solid var(--m-border, #d8d2c7);
  background: var(--m-surface-2, #f7f4ee);
  color: var(--m-ink, #1a2332);
  font-size: 16px;
  line-height: 1.4;
  outline: none;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.m-login-input:focus {
  border-color: var(--m-brand, #234e70);
  background: var(--m-surface, #ffffff);
  box-shadow: 0 0 0 2px var(--m-brand-soft, rgba(35, 78, 112, 0.14));
}

.m-login-input.is-invalid {
  border-color: var(--m-rise, #c23b3b);
}

.m-login-error {
  margin: 0;
  padding: 10px 12px;
  border-radius: var(--m-radius-sm, 6px);
  background: var(--m-rise-soft, rgba(194, 59, 59, 0.12));
  color: var(--m-rise, #c23b3b);
  font-size: 13px;
  line-height: 1.45;
  text-align: center;
  overflow-wrap: anywhere;
}

.m-login-submit {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  width: 100%;
  min-height: 48px;
  padding: 0 16px;
  border-radius: var(--m-radius-sm, 6px);
  border: 1px solid var(--m-brand, #234e70);
  background: var(--m-brand, #234e70);
  color: #ffffff;
  font-size: 16px;
  font-weight: 600;
  letter-spacing: 0.08em;
  cursor: pointer;
}

.m-login-submit:disabled {
  opacity: 0.65;
  cursor: wait;
}

.m-login-spinner {
  width: 18px;
  height: 18px;
  animation: m-login-spin 0.7s linear infinite;
}

@keyframes m-login-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (prefers-reduced-motion: reduce) {
  .m-login-spinner {
    animation: none;
  }
}

.m-login-footer {
  padding: 12px 16px 18px;
  text-align: center;
  flex-shrink: 0;
}

.m-login-footer a {
  color: var(--m-muted, #4b5866);
  font-size: 12px;
  text-decoration: none;
}
</style>
