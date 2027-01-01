import { archiveForPath } from '@/archive/catalog'

export type AdminChannelGroup = 'today' | 'strategy' | 'collect' | 'audit'

export interface AdminMenuEntry {
  path: string
  name: string
  group: AdminChannelGroup
  keywords?: string[]
  showInDesktopSidebar?: boolean
}

export interface AdminMenuSection {
  group: AdminChannelGroup
  name: string
  iconKey: AdminChannelGroup
  items: AdminMenuEntry[]
}

export const ADMIN_MENU_SECTIONS: AdminMenuSection[] = [
  {
    group: 'today',
    name: '今日',
    iconKey: 'today',
    items: [
      { path: '/dashboard', name: '仪表板', group: 'today', showInDesktopSidebar: true },
      { path: '/recommend-brief', name: '策略推荐', group: 'today', showInDesktopSidebar: true },
    ],
  },
  {
    group: 'strategy',
    name: '策略',
    iconKey: 'strategy',
    items: [
      { path: '/gms-watchlist', name: 'GMS 策略版本', group: 'strategy', showInDesktopSidebar: true },
      { path: '/gms-management', name: 'GMS 回测', group: 'strategy', showInDesktopSidebar: true },
      { path: '/selection-results', name: '选股管理', group: 'strategy', showInDesktopSidebar: true },
      { path: '/indicators', name: '指标管理', group: 'strategy', showInDesktopSidebar: true },
      { path: '/sbbr-management', name: '做小做底 SBBR', group: 'strategy', showInDesktopSidebar: true },
      { path: '/dblb-management', name: '双底 DBLB', group: 'strategy', showInDesktopSidebar: true },
      { path: '/cupb-management', name: '杯底 CUPB', group: 'strategy', showInDesktopSidebar: true },
      { path: '/turnaround-veto', name: '垃圾股排雷', group: 'strategy', showInDesktopSidebar: true },
      { path: '/kgt-management', name: '袋鼠尾 KGT', group: 'strategy', showInDesktopSidebar: true },
      { path: '/bvf-management', name: '底部放量分型 BVF', group: 'strategy', showInDesktopSidebar: true },
      { path: '/lds-management', name: '龙头战法 LDS', group: 'strategy', showInDesktopSidebar: true },
      { path: '/rpe-management', name: '比价 RPE', group: 'strategy', showInDesktopSidebar: true },
      { path: '/urt-management', name: '上升趋势 URT', group: 'strategy', showInDesktopSidebar: true },
      { path: '/csb-management', name: '通道突破 CSB', group: 'strategy', showInDesktopSidebar: true },
      {
        path: '/smc-strategy-management',
        name: '聪明钱结构 SMC',
        group: 'strategy',
        showInDesktopSidebar: true,
      },
      { path: '/smc-events', name: 'SMC 结构事件', group: 'strategy', showInDesktopSidebar: true },
      {
        path: '/smc-monthly-observe',
        name: 'SMC 月线OB/FVG观察',
        group: 'strategy',
        showInDesktopSidebar: true,
      },
      { path: '/smc-liquidity', name: 'SMC 扫荡池', group: 'strategy', showInDesktopSidebar: true },
      {
        path: '/smc-events-thirdparty',
        name: 'SMC 结构事件-第三方组件',
        group: 'strategy',
        showInDesktopSidebar: false,
      },
      {
        path: '/smc-liquidity-thirdparty',
        name: 'SMC 扫荡池-第三方组件',
        group: 'strategy',
        showInDesktopSidebar: false,
      },
      {
        path: '/pvfrs-strategy',
        name: 'PVFRS 交易策略',
        group: 'strategy',
        keywords: ['pvfrs', '交易策略'],
        showInDesktopSidebar: false,
      },
      {
        path: '/pvfrs-management',
        name: 'PVFRS 策略管理',
        group: 'strategy',
        keywords: ['pvfrs', '策略管理'],
        showInDesktopSidebar: false,
      },
    ],
  },
  {
    group: 'collect',
    name: '采集',
    iconKey: 'collect',
    items: [
      { path: '/quotes', name: '行情数据', group: 'collect', showInDesktopSidebar: true },
      { path: '/stock-basic', name: '股票基本信息', group: 'collect', showInDesktopSidebar: true },
      {
        path: '/board-constituents',
        name: '板块成分股',
        group: 'collect',
        showInDesktopSidebar: true,
      },
      { path: '/datasource', name: '数据源配置', group: 'collect', showInDesktopSidebar: false },
      { path: '/env-sync', name: '环境数据同步', group: 'collect', showInDesktopSidebar: true },
      { path: '/datacollect', name: '数据采集', group: 'collect', showInDesktopSidebar: true },
      {
        path: '/collection-workflows',
        name: '采集流程',
        group: 'collect',
        showInDesktopSidebar: true,
      },
    ],
  },
  {
    group: 'audit',
    name: '审计',
    iconKey: 'audit',
    items: [
      { path: '/access-management', name: '用户管理', group: 'audit', showInDesktopSidebar: true },
      {
        path: '/watchlist-management',
        name: '自选股管理',
        group: 'audit',
        showInDesktopSidebar: true,
      },
      { path: '/monitoring', name: '系统监控', group: 'audit', showInDesktopSidebar: true },
      { path: '/scheduled-jobs', name: '定时任务', group: 'audit', showInDesktopSidebar: true },
      { path: '/agent-monitor', name: 'AI助手监控', group: 'audit', showInDesktopSidebar: true },
      { path: '/models', name: '预测模型', group: 'audit', showInDesktopSidebar: false },
      { path: '/logs', name: '系统日志', group: 'audit', showInDesktopSidebar: true },
      { path: '/report-management', name: '报告管理', group: 'audit', showInDesktopSidebar: true },
    ],
  },
]

/** 返回全站所有管理后台目录项（含仅路由入口，如 PVFRS） */
export function getAllAdminMenuEntries(): AdminMenuEntry[] {
  return ADMIN_MENU_SECTIONS.flatMap((section) => section.items)
}

/** 返回桌面端侧边栏应展示的分组目录（过滤掉仅路由入口） */
export function getDesktopSidebarSections(): AdminMenuSection[] {
  return ADMIN_MENU_SECTIONS.map((section) => ({
    ...section,
    items: section.items.filter((item) => item.showInDesktopSidebar !== false),
  })).filter((section) => section.items.length > 0)
}

/** 按名称、路径、档案短码或关键词大小写不敏感检索目录项；空查询返回全部条目 */
export function searchAdminMenuEntries(query: string): AdminMenuEntry[] {
  const normalized = query.trim().toLowerCase()
  const all = getAllAdminMenuEntries()
  if (!normalized) return all

  return all.filter((entry) => {
    const code = archiveForPath(entry.path).code.toLowerCase()
    if (entry.name.toLowerCase().includes(normalized)) return true
    if (entry.path.toLowerCase().includes(normalized)) return true
    if (code.includes(normalized)) return true
    return entry.keywords?.some((kw) => kw.toLowerCase().includes(normalized)) ?? false
  })
}
