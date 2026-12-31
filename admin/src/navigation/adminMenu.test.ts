import { describe, it, expect } from 'vitest'
import {
  ADMIN_MENU_SECTIONS,
  getAllAdminMenuEntries,
  getDesktopSidebarSections,
  searchAdminMenuEntries,
} from './adminMenu'
import { archiveDoors, archiveForPath } from '@/archive/catalog'

describe('adminMenu', () => {
  it('exposes all 4 channel sections in exact order', () => {
    expect(ADMIN_MENU_SECTIONS.map((s) => s.group)).toEqual([
      'today',
      'strategy',
      'collect',
      'audit',
    ])
  })

  it('includes PVFRS router-only routes in getAllAdminMenuEntries() and excludes them from getDesktopSidebarSections()', () => {
    const all = getAllAdminMenuEntries()
    expect(all.length).toBe(39)

    const pvfrsStrategy = all.find((e) => e.path === '/pvfrs-strategy')
    const pvfrsManagement = all.find((e) => e.path === '/pvfrs-management')
    expect(pvfrsStrategy).toMatchObject({
      path: '/pvfrs-strategy',
      name: 'PVFRS 交易策略',
      group: 'strategy',
      showInDesktopSidebar: false,
    })
    expect(pvfrsManagement).toMatchObject({
      path: '/pvfrs-management',
      name: 'PVFRS 策略管理',
      group: 'strategy',
      showInDesktopSidebar: false,
    })

    const desktopSections = getDesktopSidebarSections()
    const desktopItems = desktopSections.flatMap((s) => s.items)
    // AdminLayout.vue menuItems 共有 37 项（今日 2 + 策略 20 + 采集 7 + 审计 8）
    expect(desktopItems.length).toBe(37)
    expect(desktopItems.some((e) => e.path === '/pvfrs-strategy')).toBe(false)
    expect(desktopItems.some((e) => e.path === '/pvfrs-management')).toBe(false)
  })

  it('searches entries by PVFRS, archive code, route path, keyword, and handles empty query', () => {
    const pvfrsHits = searchAdminMenuEntries('pvfrs')
    expect(pvfrsHits.map((e) => e.path)).toEqual(['/pvfrs-strategy', '/pvfrs-management'])

    const codeHits = searchAdminMenuEntries('审-定时')
    expect(codeHits.map((e) => e.path)).toEqual(['/scheduled-jobs'])

    const routeHits = searchAdminMenuEntries('turnaround-veto')
    expect(routeHits.map((e) => e.path)).toEqual(['/turnaround-veto'])

    const keywordHits = searchAdminMenuEntries('交易策略')
    expect(keywordHits.map((e) => e.path)).toEqual(['/pvfrs-strategy'])

    expect(searchAdminMenuEntries('').length).toBe(39)
    expect(searchAdminMenuEntries('   ').length).toBe(39)
  })

  it('every menu entry resolves to a valid archive code and matching group', () => {
    for (const entry of getAllAdminMenuEntries()) {
      const record = archiveForPath(entry.path)
      expect(record.code, `missing archive code for ${entry.path}`).not.toBe('未入档')
      expect(record.group, `mismatched group for ${entry.path}`).toBe(entry.group)
    }
  })
})

describe('archiveForPath', () => {
  it('resolves newly added archive codes and mobile /m prefix routes', () => {
    expect(archiveForPath('/scheduled-jobs')).toEqual({ code: '审-定时', group: 'audit' })
    expect(archiveForPath('/m/scheduled-jobs')).toEqual({ code: '审-定时', group: 'audit' })
    expect(archiveForPath('/admin/m/agent-monitor', '/admin/')).toEqual({
      code: '审-AI',
      group: 'audit',
    })
    expect(archiveForPath('/m/turnaround-veto')).toEqual({ code: '策-排雷', group: 'strategy' })
    expect(archiveForPath('/m/smc-monthly-observe')).toEqual({
      code: '策-SMC月',
      group: 'strategy',
    })
  })

  it('does not strip /m from non-mobile paths like /models while stripping /m from /m/models', () => {
    expect(archiveForPath('/models')).toEqual({ code: '审-03', group: 'audit' })
    expect(archiveForPath('/m/models')).toEqual({ code: '审-03', group: 'audit' })
    expect(archiveForPath('/admin/models', '/admin/')).toEqual({ code: '审-03', group: 'audit' })
  })

  it('resolves dynamic permission and report routes under /m', () => {
    expect(archiveForPath('/m/users/12/permissions')).toEqual({ code: '审-01', group: 'audit' })
    expect(archiveForPath('/m/reports/99')).toEqual({ code: '审-05', group: 'audit' })
    expect(archiveForPath('/m')).toEqual({ code: '未入档', group: 'audit' })
    expect(archiveForPath('/m/not-exists')).toEqual({ code: '未入档', group: 'audit' })
  })

  it('keeps existing archiveDoors intact', () => {
    expect(archiveDoors).toHaveLength(3)
    expect(archiveDoors.map((d) => d.group)).toEqual(['today', 'strategy', 'collect'])
  })
})
