import { createRouter, createWebHistory } from 'vue-router'
import { useAuthStore } from '@/stores/auth'

const routes = [
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/views/LoginView.vue'),
    meta: { requiresAuth: false }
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
router.beforeEach(async (to, _from, next) => {
  const authStore = useAuthStore()

  // 如果认证状态还未初始化完成，等待初始化
  if (!authStore.isInitialized) {
    console.log('⏳ 认证状态未初始化，等待初始化完成...')
    await authStore.initAuth()
  }

  console.log(`🔒 路由守卫检查: ${to.path}, 认证状态: ${authStore.isAuthenticated}`)

  if (to.meta.requiresAuth && !authStore.isAuthenticated) {
    console.log('❌ 需要认证但未登录，重定向到登录页面')
    next('/login')
  } else if (to.path === '/login' && authStore.isAuthenticated) {
    console.log('✅ 已登录用户访问登录页面，重定向到dashboard')
    next('/dashboard')
  } else {
    console.log('✅ 路由检查通过')
    next()
  }
})

export default router 