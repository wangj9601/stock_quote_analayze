import { defineComponent, h, inject, type Component } from 'vue'
import { createRouter, createWebHistory, type LocationQueryRaw, type RouteRecordRaw } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import {
  getStoredUiMode,
  isMobileAppPath,
  parseViewQueryOverride,
  sanitizeAdminRedirect,
  setStoredUiMode,
  shouldUseMobileMode,
  toDesktopAppPath,
  toMobileAppPath,
} from '@/utils/viewportRouter'

/**
 * 将现有桌面端异步页面按需包裹进 MobileLegacyAdapter（独立异步分包，不污染桌面端首包）
 */
function createLegacyMobileWrapper(loader: () => Promise<any>) {
  return async () => {
    const [{ default: MobileLegacyAdapter }, viewMod] = await Promise.all([
      import('@/mobile/components/MobileLegacyAdapter.vue'),
      loader(),
    ])
    const InnerView = (viewMod?.default ?? viewMod) as Component
    return defineComponent({
      name: 'MobileLegacyRouteWrapper',
      setup() {
        const switchToDesktop = inject<(() => void) | undefined>('mobileSwitchToDesktop', undefined)
        return () =>
          h(
            MobileLegacyAdapter,
            switchToDesktop ? { onSwitchDesktop: switchToDesktop } : undefined,
            {
              default: () => h(InnerView),
            }
          )
      },
    })
  }
}

const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/views/LoginView.vue'),
    meta: { requiresAuth: false }
  },
  {
    path: '/m/login',
    name: 'MobileLogin',
    component: () => import('@/mobile/views/MobileLoginView.vue'),
    meta: { requiresAuth: false }
  },
  {
    path: '/m',
    component: () => import('@/mobile/layouts/MobileAdminLayout.vue'),
    meta: { requiresAuth: true },
    children: [
      {
        path: '',
        redirect: '/m/dashboard',
        meta: { requiresAuth: true }
      },
      {
        path: 'dashboard',
        name: 'MobileDashboard',
        component: createLegacyMobileWrapper(() => import('@/views/DashboardView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'logs',
        name: 'MobileLogs',
        component: createLegacyMobileWrapper(() => import('@/views/LogsView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'access-management',
        name: 'MobileAccessManagement',
        component: createLegacyMobileWrapper(() => import('@/views/AccessManagementView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'watchlist-management',
        name: 'MobileWatchlistManagement',
        component: createLegacyMobileWrapper(() => import('@/views/WatchlistManagementView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'login-logs',
        redirect: { path: '/m/access-management', query: { tab: 'login-logs' } },
        meta: { requiresAuth: true }
      },
      {
        path: 'users',
        redirect: { path: '/m/access-management', query: { tab: 'users' } },
        meta: { requiresAuth: true }
      },
      {
        path: 'roles',
        redirect: { path: '/m/access-management', query: { tab: 'roles' } },
        meta: { requiresAuth: true }
      },
      {
        path: 'permissions',
        redirect: { path: '/m/access-management', query: { tab: 'permissions' } },
        meta: { requiresAuth: true }
      },
      {
        path: 'roles/:id/permissions',
        name: 'MobileRolePermissions',
        component: createLegacyMobileWrapper(() => import('@/views/RolePermissionsView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'users/:id/permissions',
        name: 'MobileUserPermissions',
        component: createLegacyMobileWrapper(() => import('@/views/UserPermissionsView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'quotes',
        name: 'MobileQuotes',
        component: createLegacyMobileWrapper(() => import('@/views/QuotesView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'stock-basic',
        name: 'MobileStockBasic',
        component: createLegacyMobileWrapper(() => import('@/views/StockBasicInfoView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'board-constituents',
        name: 'MobileBoardConstituents',
        component: createLegacyMobileWrapper(() => import('@/views/BoardConstituentsView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'indicators',
        name: 'MobileIndicators',
        component: createLegacyMobileWrapper(() => import('@/views/IndicatorsView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'pvfrs-strategy',
        name: 'MobilePVFRSStrategy',
        component: createLegacyMobileWrapper(() => import('@/views/PVFRSStrategyView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'pvfrs-management',
        name: 'MobilePVFRSManagement',
        component: createLegacyMobileWrapper(() => import('@/views/PVFRSManagementView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'gms-management',
        name: 'MobileGMSManagement',
        component: createLegacyMobileWrapper(() => import('@/views/GMSManagementView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'sbbr-management',
        name: 'MobileSBBRManagement',
        component: createLegacyMobileWrapper(() => import('@/views/SBBRManagementView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'dblb-management',
        name: 'MobileDblbManagement',
        component: createLegacyMobileWrapper(() => import('@/views/DblbManagementView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'kgt-management',
        name: 'MobileKgtManagement',
        component: createLegacyMobileWrapper(() => import('@/views/KgtManagementView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'bvf-management',
        name: 'MobileBvfManagement',
        component: createLegacyMobileWrapper(() => import('@/views/BvfManagementView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'lds-management',
        name: 'MobileLdsManagement',
        component: createLegacyMobileWrapper(() => import('@/views/LdsManagementView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'cupb-management',
        name: 'MobileCupbManagement',
        component: createLegacyMobileWrapper(() => import('@/views/CupbManagementView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'turnaround-veto',
        name: 'MobileTurnaroundVeto',
        component: createLegacyMobileWrapper(() => import('@/views/TurnaroundVetoView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'rpe-management',
        name: 'MobileRPEManagement',
        component: createLegacyMobileWrapper(() => import('@/views/RPEManagementView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'urt-management',
        name: 'MobileURTManagement',
        component: createLegacyMobileWrapper(() => import('@/views/UrtManagementView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'csb-management',
        name: 'MobileCSBManagement',
        component: createLegacyMobileWrapper(() => import('@/views/CsbManagementView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'smc-strategy-management',
        name: 'MobileSMCStrategyManagement',
        component: createLegacyMobileWrapper(() => import('@/views/SmcStrategyManagementView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'smc-events',
        name: 'MobileSmcEvents',
        component: createLegacyMobileWrapper(() => import('@/views/SmcEventsView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'smc-monthly-observe',
        name: 'MobileSmcMonthlyObserve',
        component: createLegacyMobileWrapper(() => import('@/views/SmcMonthlyObserveView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'smc-liquidity',
        name: 'MobileSmcLiquidity',
        component: createLegacyMobileWrapper(() => import('@/views/SmcLiquidityView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'smc-events-thirdparty',
        name: 'MobileSmcEventsThirdparty',
        component: createLegacyMobileWrapper(() => import('@/views/SmcThirdpartyEventsView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'smc-liquidity-thirdparty',
        name: 'MobileSmcLiquidityThirdparty',
        component: createLegacyMobileWrapper(() => import('@/views/SmcThirdpartyLiquidityView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'recommend-brief',
        name: 'MobileRecommendBrief',
        component: createLegacyMobileWrapper(() => import('@/views/RecommendBriefView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'triple-volume-observe',
        redirect: { path: '/m/selection-results', query: { tab: 'triple-volume' } },
        meta: { requiresAuth: true }
      },
      {
        path: 'selection-results',
        name: 'MobileSelectionResults',
        component: createLegacyMobileWrapper(() => import('@/views/SelectionResultsView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'gms-watchlist',
        name: 'MobileGmsWatchlist',
        component: createLegacyMobileWrapper(() => import('@/views/GmsWatchlistView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'datasource',
        name: 'MobileDataSource',
        component: createLegacyMobileWrapper(() => import('@/views/DataSourceView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'datacollect',
        name: 'MobileDataCollect',
        component: createLegacyMobileWrapper(() => import('@/views/DataCollectView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'collection-workflows',
        name: 'MobileCollectionWorkflows',
        component: createLegacyMobileWrapper(() => import('@/views/CollectionWorkflowView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'monitoring',
        name: 'MobileMonitoring',
        component: createLegacyMobileWrapper(() => import('@/views/MonitoringView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'scheduled-jobs',
        name: 'MobileScheduledJobs',
        component: createLegacyMobileWrapper(() => import('@/views/ScheduledJobsView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'models',
        name: 'MobileModels',
        component: createLegacyMobileWrapper(() => import('@/views/ModelsView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'content',
        redirect: '/m/dashboard',
        meta: { requiresAuth: true }
      },
      {
        path: 'announcements',
        redirect: '/m/dashboard',
        meta: { requiresAuth: true }
      },
      {
        path: 'reports/:id',
        name: 'MobileReportDetail',
        component: createLegacyMobileWrapper(() => import('@/views/ReportDetailView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'report-management',
        name: 'MobileReportManagement',
        component: createLegacyMobileWrapper(() => import('@/views/EmailManagementView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'env-sync',
        name: 'MobileEnvSync',
        component: createLegacyMobileWrapper(() => import('@/views/EnvSyncView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: 'email-sender-config',
        redirect: { path: '/m/report-management', query: { tab: 'sender' } },
        meta: { requiresAuth: true }
      },
      {
        path: 'push-config',
        redirect: { path: '/m/report-management', query: { tab: 'push' } },
        meta: { requiresAuth: true }
      },
      {
        path: 'email-logs',
        redirect: { path: '/m/report-management', query: { tab: 'logs' } },
        meta: { requiresAuth: true }
      },
      {
        path: 'agent-monitor',
        name: 'MobileAgentMonitor',
        component: createLegacyMobileWrapper(() => import('@/views/AgentMonitorView.vue')),
        meta: { requiresAuth: true }
      },
      {
        path: ':pathMatch(.*)*',
        redirect: '/m/dashboard',
        meta: { requiresAuth: true }
      }
    ]
  },
  {
    path: '/',
    component: () => import('@/views/AdminLayout.vue'),
    meta: { requiresAuth: true },
    children: [
      {
        path: '',
        redirect: '/dashboard'
      },
      {
        path: 'dashboard',
        name: 'Dashboard',
        component: () => import('@/views/DashboardView.vue')
      },
      {
        path: 'logs',
        name: 'Logs',
        component: () => import('@/views/LogsView.vue')
      },
      {
        path: 'access-management',
        name: 'AccessManagement',
        component: () => import('@/views/AccessManagementView.vue')
      },
      {
        path: 'watchlist-management',
        name: 'WatchlistManagement',
        component: () => import('@/views/WatchlistManagementView.vue')
      },
      {
        path: 'login-logs',
        redirect: { path: '/access-management', query: { tab: 'login-logs' } }
      },
      {
        path: 'users',
        redirect: { path: '/access-management', query: { tab: 'users' } }
      },
      {
        path: 'roles',
        redirect: { path: '/access-management', query: { tab: 'roles' } }
      },
      {
        path: 'permissions',
        redirect: { path: '/access-management', query: { tab: 'permissions' } }
      },
      {
        path: 'roles/:id/permissions',
        name: 'RolePermissions',
        component: () => import('@/views/RolePermissionsView.vue')
      },
      {
        path: 'users/:id/permissions',
        name: 'UserPermissions',
        component: () => import('@/views/UserPermissionsView.vue')
      },
      {
        path: 'quotes',
        name: 'Quotes',
        component: () => import('@/views/QuotesView.vue')
      },
      {
        path: 'stock-basic',
        name: 'StockBasic',
        component: () => import('@/views/StockBasicInfoView.vue')
      },
      {
        path: 'board-constituents',
        name: 'BoardConstituents',
        component: () => import('@/views/BoardConstituentsView.vue')
      },
      {
        path: 'indicators',
        name: 'Indicators',
        component: () => import('@/views/IndicatorsView.vue')
      },
      {
        path: 'pvfrs-strategy',
        name: 'PVFRSStrategy',
        component: () => import('@/views/PVFRSStrategyView.vue')
      },
      {
        path: 'pvfrs-management',
        name: 'PVFRSManagement',
        component: () => import('@/views/PVFRSManagementView.vue')
      },
      {
        path: 'gms-management',
        name: 'GMSManagement',
        component: () => import('@/views/GMSManagementView.vue')
      },
      {
        path: 'sbbr-management',
        name: 'SBBRManagement',
        component: () => import('@/views/SBBRManagementView.vue')
      },
      {
        path: 'dblb-management',
        name: 'DblbManagement',
        component: () => import('@/views/DblbManagementView.vue')
      },
      {
        path: 'kgt-management',
        name: 'KgtManagement',
        component: () => import('@/views/KgtManagementView.vue')
      },
      {
        path: 'bvf-management',
        name: 'BvfManagement',
        component: () => import('@/views/BvfManagementView.vue')
      },
      {
        path: 'lds-management',
        name: 'LdsManagement',
        component: () => import('@/views/LdsManagementView.vue')
      },
      {
        path: 'cupb-management',
        name: 'CupbManagement',
        component: () => import('@/views/CupbManagementView.vue')
      },
      {
        path: 'turnaround-veto',
        name: 'TurnaroundVeto',
        component: () => import('@/views/TurnaroundVetoView.vue')
      },
      {
        path: 'rpe-management',
        name: 'RPEManagement',
        component: () => import('@/views/RPEManagementView.vue')
      },
      {
        path: 'urt-management',
        name: 'URTManagement',
        component: () => import('@/views/UrtManagementView.vue')
      },
      {
        path: 'csb-management',
        name: 'CSBManagement',
        component: () => import('@/views/CsbManagementView.vue')
      },
      {
        path: 'smc-strategy-management',
        name: 'SMCStrategyManagement',
        component: () => import('@/views/SmcStrategyManagementView.vue')
      },
      {
        path: 'smc-events',
        name: 'SmcEvents',
        component: () => import('@/views/SmcEventsView.vue')
      },
      {
        path: 'smc-monthly-observe',
        name: 'SmcMonthlyObserve',
        component: () => import('@/views/SmcMonthlyObserveView.vue')
      },
      {
        path: 'smc-liquidity',
        name: 'SmcLiquidity',
        component: () => import('@/views/SmcLiquidityView.vue')
      },
      {
        path: 'smc-events-thirdparty',
        name: 'SmcEventsThirdparty',
        component: () => import('@/views/SmcThirdpartyEventsView.vue')
      },
      {
        path: 'smc-liquidity-thirdparty',
        name: 'SmcLiquidityThirdparty',
        component: () => import('@/views/SmcThirdpartyLiquidityView.vue')
      },
      {
        path: 'recommend-brief',
        name: 'RecommendBrief',
        component: () => import('@/views/RecommendBriefView.vue')
      },
      {
        path: 'triple-volume-observe',
        redirect: { path: '/selection-results', query: { tab: 'triple-volume' } }
      },
      {
        path: 'selection-results',
        name: 'SelectionResults',
        component: () => import('@/views/SelectionResultsView.vue')
      },
      {
        path: 'gms-watchlist',
        name: 'GmsWatchlist',
        component: () => import('@/views/GmsWatchlistView.vue')
      },
      {
        path: 'datasource',
        name: 'DataSource',
        component: () => import('@/views/DataSourceView.vue')
      },
      {
        path: 'datacollect',
        name: 'DataCollect',
        component: () => import('@/views/DataCollectView.vue')
      },
      {
        path: 'collection-workflows',
        name: 'CollectionWorkflows',
        component: () => import('@/views/CollectionWorkflowView.vue')
      },
      {
        path: 'monitoring',
        name: 'Monitoring',
        component: () => import('@/views/MonitoringView.vue')
      },
      {
        path: 'scheduled-jobs',
        name: 'ScheduledJobs',
        component: () => import('@/views/ScheduledJobsView.vue')
      },
      {
        path: 'models',
        name: 'Models',
        component: () => import('@/views/ModelsView.vue')
      },
      {
        path: 'content',
        redirect: { name: 'Dashboard' }
      },
      {
        path: 'announcements',
        redirect: { name: 'Dashboard' }
      },
      {
        path: 'reports/:id',
        name: 'ReportDetail',
        component: () => import('@/views/ReportDetailView.vue')
      },
      {
        path: 'report-management',
        name: 'ReportManagement',
        component: () => import('@/views/EmailManagementView.vue')
      },
      {
        path: 'env-sync',
        name: 'EnvSync',
        component: () => import('@/views/EnvSyncView.vue')
      },
      {
        path: 'email-sender-config',
        redirect: { path: '/report-management', query: { tab: 'sender' } }
      },
      {
        path: 'push-config',
        redirect: { path: '/report-management', query: { tab: 'push' } }
      },
      {
        path: 'email-logs',
        redirect: { path: '/report-management', query: { tab: 'logs' } }
      },
      {
        path: 'agent-monitor',
        name: 'AgentMonitor',
        component: () => import('@/views/AgentMonitorView.vue')
      }
    ]
  }
]

// 与 Vite base 一致（生产子域根路径为 /；可由 VITE_BASE 覆盖）
const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes
})

// 路由守卫
router.beforeEach(async (to) => {
  // 1. 处理 ?view=desktop|mobile|auto 临时覆盖并持久化
  const { mode: viewOverride, cleanedQuery } = parseViewQueryOverride(
    to.query as Record<string, unknown>
  )
  if (viewOverride) {
    setStoredUiMode(viewOverride)
    const targetMobile = shouldUseMobileMode(viewOverride)
    const targetPath = targetMobile ? toMobileAppPath(to.path) : toDesktopAppPath(to.path)
    return {
      path: targetPath,
      query: cleanedQuery as LocationQueryRaw,
      hash: to.hash,
      replace: true,
    }
  }

  // 2. 根据视口与用户模式对齐桌面/移动路径前缀
  const wantMobile = shouldUseMobileMode(getStoredUiMode())
  const currentlyMobile = isMobileAppPath(to.path)

  if (wantMobile && !currentlyMobile) {
    return {
      path: toMobileAppPath(to.path),
      query: to.query,
      hash: to.hash,
      replace: true,
    }
  }

  if (!wantMobile && currentlyMobile) {
    return {
      path: toDesktopAppPath(to.path),
      query: to.query,
      hash: to.hash,
      replace: true,
    }
  }

  // 3. 确保认证状态完成初始化
  const authStore = useAuthStore()
  if (!authStore.isInitialized) {
    await authStore.initAuth()
  }

  // 4. 鉴权守卫与安全回跳
  const requiresAuth =
    Boolean(to.meta.requiresAuth) || to.matched.some((record) => Boolean(record.meta.requiresAuth))
  const isLoginRoute = to.path === '/login' || to.path === '/m/login'

  if (requiresAuth && !authStore.isAuthenticated) {
    if (isLoginRoute) return true
    return {
      path: currentlyMobile ? '/m/login' : '/login',
      query: { redirect: to.fullPath },
      replace: true,
    }
  }

  if (isLoginRoute && authStore.isAuthenticated) {
    const rawRedirect = Array.isArray(to.query.redirect)
      ? to.query.redirect[0]
      : (to.query.redirect as string | undefined)
    const target = sanitizeAdminRedirect(rawRedirect, {
      mobile: currentlyMobile,
      baseUrl: import.meta.env.BASE_URL,
    })
    const resolved = router.resolve(target)
    return {
      path: resolved.path,
      query: resolved.query,
      hash: resolved.hash,
      replace: true,
    }
  }

  return true
})

export default router