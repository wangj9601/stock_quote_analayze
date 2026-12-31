<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import MobileUsersPane from '@/mobile/views/access/MobileUsersPane.vue'
import MobileRolesPane from '@/mobile/views/access/MobileRolesPane.vue'
import MobilePermissionsPane from '@/mobile/views/access/MobilePermissionsPane.vue'
import MobileLoginLogsPane from '@/mobile/views/access/MobileLoginLogsPane.vue'

type AccessTab = 'users' | 'roles' | 'permissions' | 'login-logs'

const ACCESS_TABS: Array<{ key: AccessTab; label: string }> = [
  { key: 'users', label: '用户管理' },
  { key: 'roles', label: '角色管理' },
  { key: 'permissions', label: '权限资源' },
  { key: 'login-logs', label: '登录日志' },
]

const VALID_TABS = new Set<AccessTab>(['users', 'roles', 'permissions', 'login-logs'])

const route = useRoute()
const router = useRouter()

const activeTab = ref<AccessTab>('users')

watch(
  () => route.query.tab,
  (tab) => {
    const raw = Array.isArray(tab) ? tab[0] : tab
    activeTab.value =
      typeof raw === 'string' && VALID_TABS.has(raw as AccessTab) ? (raw as AccessTab) : 'users'
  },
  { immediate: true }
)

function switchTab(tab: AccessTab): void {
  if (activeTab.value === tab && route.query.tab === tab) return
  activeTab.value = tab
  void router
    .replace({
      path: '/m/access-management',
      query: { ...route.query, tab },
    })
    .catch(() => {})
}
</script>

<template>
  <div class="m-page m-access-page">
    <div class="m-tab-capsules m-scroll-x" role="tablist" aria-label="权限管理模块切换">
      <button
        v-for="item in ACCESS_TABS"
        :key="item.key"
        type="button"
        role="tab"
        class="m-tab-capsule"
        :class="{ 'is-active': activeTab === item.key }"
        :aria-selected="activeTab === item.key"
        @click="switchTab(item.key)"
      >
        {{ item.label }}
      </button>
    </div>

    <MobileUsersPane v-if="activeTab === 'users'" />
    <MobileRolesPane v-else-if="activeTab === 'roles'" />
    <MobilePermissionsPane v-else-if="activeTab === 'permissions'" />
    <MobileLoginLogsPane v-else />
  </div>
</template>

<style scoped>
.m-access-page {
  gap: 10px;
}

.m-tab-capsules {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 4px;
  border-radius: var(--m-radius-md);
  border: 1px solid var(--m-border);
  background: var(--m-surface-2);
}

.m-tab-capsule {
  flex: 1 0 auto;
  min-width: 44px;
  min-height: 44px;
  padding: 0 12px;
  border: none;
  border-radius: var(--m-radius-sm);
  background: transparent;
  color: var(--m-muted);
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 0.15s ease, color 0.15s ease;
}

.m-tab-capsule.is-active {
  background: var(--m-brand);
  color: #ffffff;
  font-weight: 600;
  box-shadow: var(--m-shadow-sm);
}
</style>
