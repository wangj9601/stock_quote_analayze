<script setup lang="ts">
import { computed, onMounted, provide, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ArrowLeft,
  DataAnalysis,
  DataBoard,
  Grid,
  Monitor,
  Moon,
  Search,
  Star,
  Sunny,
} from '@element-plus/icons-vue'
import '@/mobile/styles/m-tokens.css'
import '@/mobile/styles/m-shell.css'
import '@/mobile/styles/m-legacy.css'
import { useAuthStore } from '@/stores/auth'
import { archiveForPath } from '@/archive/catalog'
import { getAllAdminMenuEntries } from '@/navigation/adminMenu'
import { setStoredUiMode, toDesktopAppPath } from '@/utils/viewportRouter'
import { useMobileTheme } from '@/mobile/composables/useMobileTheme'
import AllModulesSheet from '@/mobile/components/AllModulesSheet.vue'
import MobileSubNavTabs, { type MobileSubNavTabItem } from '@/mobile/components/MobileSubNavTabs.vue'

const OPS_SUBNAV_PATHS = new Set(['/scheduled-jobs', '/monitoring', '/logs', '/agent-monitor'])
const ACCESS_MANAGEMENT_PATHS = new Set([
  '/access-management',
  '/users',
  '/roles',
  '/permissions',
  '/login-logs',
])

const OPS_SUBNAV_ITEMS: MobileSubNavTabItem[] = [
  { path: '/scheduled-jobs', label: '定时任务' },
  { path: '/monitoring', label: '系统监控' },
  { path: '/logs', label: '系统日志' },
  { path: '/agent-monitor', label: 'AI监控' },
]

const TODAY_BRIEF_SUBNAV_ITEMS: MobileSubNavTabItem[] = [
  { path: '/dashboard', label: '仪表板' },
  { path: '/recommend-brief', label: '策略推荐' },
]

const COLLECT_WORKFLOW_SUBNAV_ITEMS: MobileSubNavTabItem[] = [
  { path: '/datacollect', label: '数据采集' },
  { path: '/collection-workflows', label: '采集流程' },
]

const GMS_WATCHLIST_SUBNAV_ITEMS: MobileSubNavTabItem[] = [
  { path: '/selection-results', label: '选股管理' },
  { path: '/gms-watchlist', label: 'GMS版本' },
]

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
const { isDark, toggleTheme, applyForRoute } = useMobileTheme()

applyForRoute(true)
onMounted(() => {
  applyForRoute(true)
})

const allModulesOpen = ref(false)
const autoFocusSearch = ref(false)

const menuNameByPath = new Map(getAllAdminMenuEntries().map((entry) => [entry.path, entry.name]))

const desktopPath = computed(() => toDesktopAppPath(route.path))
const currentArchive = computed(() => archiveForPath(route.path))

const isRolePermissionsDetail = computed(() => /^\/roles\/[^/]+\/permissions$/.test(desktopPath.value))
const isUserPermissionsDetail = computed(() => /^\/users\/[^/]+\/permissions$/.test(desktopPath.value))
const isReportDetail = computed(() => /^\/reports\/[^/]+$/.test(desktopPath.value))

const isDetailRoute = computed(
  () => isRolePermissionsDetail.value || isUserPermissionsDetail.value || isReportDetail.value
)

const currentPageName = computed(() => {
  const path = desktopPath.value
  if (isUserPermissionsDetail.value) return '用户权限配置'
  if (isRolePermissionsDetail.value) return '角色权限配置'
  if (ACCESS_MANAGEMENT_PATHS.has(path)) {
    const tab = route.query.tab
    if (tab === 'roles') return '用户管理 · 角色管理'
    if (tab === 'permissions') return '用户管理 · 权限资源'
    if (tab === 'login-logs') return '用户管理 · 登录日志'
    return '用户管理'
  }
  if (path === '/selection-results') {
    const tab = route.query.tab
    if (tab === 'triple-volume') return '选股管理 · 3倍量观察股'
    return '选股管理 · 策略选股'
  }
  if (path === '/report-management') {
    const tab = route.query.tab
    if (tab === 'sender') return '报告管理 · 发送邮箱配置'
    if (tab === 'push') return '报告管理 · 报告推送配置'
    if (tab === 'logs') return '报告管理 · 报告发送日志'
    return '报告管理'
  }
  if (path === '/pvfrs-strategy') return 'PVFRS 交易策略'
  if (path === '/pvfrs-management') return 'PVFRS 策略管理'
  if (isReportDetail.value) return '报告详情'
  return menuNameByPath.get(path) || '冰枫堂'
})

const subNavItems = computed<MobileSubNavTabItem[]>(() => {
  if (isDetailRoute.value) return []
  const path = desktopPath.value
  if (OPS_SUBNAV_PATHS.has(path)) return OPS_SUBNAV_ITEMS
  if (path === '/recommend-brief') return TODAY_BRIEF_SUBNAV_ITEMS
  if (path === '/collection-workflows') return COLLECT_WORKFLOW_SUBNAV_ITEMS
  if (path === '/gms-watchlist') return GMS_WATCHLIST_SUBNAV_ITEMS
  return []
})

type MobileBottomTabKey = 'today' | 'ops' | 'collect' | 'strategy' | 'all'

const activeBottomTab = computed<MobileBottomTabKey>(() => {
  if (allModulesOpen.value) return 'all'
  const path = desktopPath.value
  if (path === '/dashboard' || path === '/recommend-brief') return 'today'
  if (OPS_SUBNAV_PATHS.has(path)) return 'ops'
  if (currentArchive.value.group === 'collect') return 'collect'
  if (currentArchive.value.group === 'strategy') return 'strategy'
  return 'all'
})

function openAllModules(focusSearch: boolean): void {
  autoFocusSearch.value = focusSearch
  allModulesOpen.value = true
}

function handleDetailBack(): void {
  if (typeof window !== 'undefined' && Boolean(window.history.state?.back)) {
    router.back()
    return
  }
  if (isRolePermissionsDetail.value || isUserPermissionsDetail.value) {
    void router.replace('/m/access-management')
    return
  }
  if (isReportDetail.value) {
    void router.replace('/m/report-management')
    return
  }
  void router.replace('/m/dashboard')
}

function switchToDesktop(): void {
  allModulesOpen.value = false
  setStoredUiMode('desktop')
  void router.replace({
    path: toDesktopAppPath(route.path),
    query: route.query,
    hash: route.hash,
  })
}

provide('mobileSwitchToDesktop', switchToDesktop)

// AllModulesSheet 内部已通过 ElMessageBox.confirm 二次确认后再 emit('logout')
async function handleSheetLogout(): Promise<void> {
  allModulesOpen.value = false
  await authStore.logout()
  await router.replace('/m/login')
}
</script>

<template>
  <div class="m-shell" :class="{ 'm-shell--detail': isDetailRoute }">
    <header class="m-topbar">
      <div class="m-topbar-left">
        <button
          v-if="isDetailRoute"
          type="button"
          class="m-topbar-btn"
          aria-label="返回上一页"
          @click="handleDetailBack"
        >
          <el-icon :size="18"><ArrowLeft /></el-icon>
          <span>返回</span>
        </button>
        <span v-else class="m-archive-badge">{{ currentArchive.code }}</span>
      </div>

      <div class="m-topbar-title" :class="{ 'is-centered': isDetailRoute }">
        <span class="m-topbar-title-text">{{ currentPageName }}</span>
      </div>

      <div class="m-topbar-right">
        <button
          type="button"
          class="m-topbar-btn"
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
          v-if="!isDetailRoute"
          type="button"
          class="m-topbar-btn"
          aria-label="搜索全部功能"
          title="搜索全部功能"
          @click="openAllModules(true)"
        >
          <el-icon :size="18"><Search /></el-icon>
        </button>
      </div>
    </header>

    <main id="m-admin-main" class="m-main">
      <MobileSubNavTabs v-if="subNavItems.length > 0" :items="subNavItems" />
      <router-view :key="route.path" />
    </main>

    <nav v-if="!isDetailRoute" class="m-tabbar" aria-label="移动端主导航">
      <router-link
        to="/m/dashboard"
        class="m-tabbar-item"
        :class="{ 'is-active': activeBottomTab === 'today' }"
        :aria-current="activeBottomTab === 'today' ? 'page' : undefined"
      >
        <el-icon :size="20"><DataBoard /></el-icon>
        <span>今日</span>
      </router-link>

      <router-link
        to="/m/scheduled-jobs"
        class="m-tabbar-item"
        :class="{ 'is-active': activeBottomTab === 'ops' }"
        :aria-current="activeBottomTab === 'ops' ? 'page' : undefined"
      >
        <el-icon :size="20"><Monitor /></el-icon>
        <span>运维</span>
      </router-link>

      <router-link
        to="/m/datacollect"
        class="m-tabbar-item"
        :class="{ 'is-active': activeBottomTab === 'collect' }"
        :aria-current="activeBottomTab === 'collect' ? 'page' : undefined"
      >
        <el-icon :size="20"><DataAnalysis /></el-icon>
        <span>采集</span>
      </router-link>

      <router-link
        to="/m/selection-results"
        class="m-tabbar-item"
        :class="{ 'is-active': activeBottomTab === 'strategy' }"
        :aria-current="activeBottomTab === 'strategy' ? 'page' : undefined"
      >
        <el-icon :size="20"><Star /></el-icon>
        <span>策略</span>
      </router-link>

      <button
        type="button"
        class="m-tabbar-item"
        :class="{ 'is-active': activeBottomTab === 'all' }"
        :aria-expanded="allModulesOpen"
        @click="openAllModules(false)"
      >
        <el-icon :size="20"><Grid /></el-icon>
        <span>全部</span>
      </button>
    </nav>

    <AllModulesSheet
      v-model="allModulesOpen"
      :username="authStore.user?.username || ''"
      :is-dark="isDark"
      :auto-focus-search="autoFocusSearch"
      @toggle-theme="toggleTheme"
      @switch-desktop="switchToDesktop"
      @logout="handleSheetLogout"
    />
  </div>
</template>

<style scoped>
.m-topbar-title {
  justify-content: center;
  text-align: center;
}

.m-topbar-title.is-centered {
  padding-right: 4px;
}
</style>
