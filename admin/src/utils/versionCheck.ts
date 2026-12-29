import { ElMessage } from 'element-plus'
import type { Router } from 'vue-router'

declare const __APP_BUILD_ID__: string

const RELOADED_BUILD_KEY = 'admin_auto_reloaded_build_id'
const CHUNK_RELOAD_TS_KEY = 'admin_chunk_error_reload_ts'
const CHECK_THROTTLE_MS = 30_000
const POLL_INTERVAL_MS = 3 * 60_000
const INITIAL_CHECK_DELAY_MS = 5_000

let lastCheckAt = 0
let reloading = false

function currentBuildId(): string {
  try {
    return typeof __APP_BUILD_ID__ === 'string' ? __APP_BUILD_ID__ : ''
  } catch {
    return ''
  }
}

function resolveVersionUrl(): string {
  const base = (import.meta.env.BASE_URL || '/').replace(/\/?$/, '/')
  return `${base}version.json?t=${Date.now()}`
}

function triggerReloadForBuild(targetBuildId: string, reason: string) {
  if (reloading) return
  try {
    const prev = sessionStorage.getItem(RELOADED_BUILD_KEY)
    if (prev && prev === targetBuildId) {
      // 同一个目标版本已经尝试过自动刷新，避免缓存极端异常时陷入死循环
      return
    }
    sessionStorage.setItem(RELOADED_BUILD_KEY, targetBuildId)
  } catch {
    // 忽略隐私模式下 sessionStorage 限制
  }

  reloading = true
  try {
    ElMessage.info({
      message: reason,
      duration: 1500,
    })
  } catch {
    // ignore
  }
  window.setTimeout(() => {
    window.location.reload()
  }, 600)
}

function triggerReloadForChunkError() {
  if (reloading) return
  const now = Date.now()
  try {
    const lastTs = Number(sessionStorage.getItem(CHUNK_RELOAD_TS_KEY) || '0')
    if (lastTs && now - lastTs < 15_000) {
      return
    }
    sessionStorage.setItem(CHUNK_RELOAD_TS_KEY, String(now))
  } catch {
    // ignore
  }
  reloading = true
  try {
    ElMessage.info({
      message: '页面资源已更新，正在自动刷新…',
      duration: 1500,
    })
  } catch {
    // ignore
  }
  window.setTimeout(() => {
    window.location.reload()
  }, 300)
}

export async function checkRemoteVersion(force = false): Promise<void> {
  if (!import.meta.env.PROD || reloading) return
  const localId = currentBuildId()
  if (!localId) return

  const now = Date.now()
  if (!force && now - lastCheckAt < CHECK_THROTTLE_MS) return
  lastCheckAt = now

  try {
    const resp = await fetch(resolveVersionUrl(), {
      method: 'GET',
      cache: 'no-store',
      headers: {
        'Cache-Control': 'no-cache, no-store, must-revalidate',
        Pragma: 'no-cache',
      },
    })
    if (!resp.ok) return
    const ct = resp.headers.get('content-type') || ''
    if (!ct.includes('json')) return
    const data = (await resp.json()) as { buildId?: string }
    const remoteId = String(data?.buildId || '').trim()
    if (!remoteId || remoteId === localId) return

    triggerReloadForBuild(remoteId, '检测到系统已升级，正在自动刷新到最新版本…')
  } catch {
    // 网络抖动或离线时静默忽略
  }
}

function isChunkLoadError(err: unknown): boolean {
  const msg = String((err as any)?.message || err || '')
  return (
    msg.includes('Failed to fetch dynamically imported module') ||
    msg.includes('Importing a module script failed') ||
    msg.includes('Loading chunk') ||
    msg.includes('ChunkLoadError') ||
    msg.includes('error loading dynamically imported module')
  )
}

export function setupAutoVersionRefresh(router: Router): void {
  if (!import.meta.env.PROD) return

  // 1. 首次打开页面后稍延迟检查一次（兜底浏览器旧 index.html 缓存）
  window.setTimeout(() => {
    void checkRemoteVersion(true)
  }, INITIAL_CHECK_DELAY_MS)

  // 2. 切回标签页或重新聚焦窗口时自动检测
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') {
      void checkRemoteVersion(false)
    }
  })
  window.addEventListener('focus', () => {
    void checkRemoteVersion(false)
  })

  // 3. 页面常驻期间定时静默检测
  window.setInterval(() => {
    if (document.visibilityState === 'visible') {
      void checkRemoteVersion(false)
    }
  }, POLL_INTERVAL_MS)

  // 4. 路由切换时轻量检测 + 动态 chunk 加载失败自动刷新兜底
  router.afterEach(() => {
    void checkRemoteVersion(false)
  })
  router.onError((err) => {
    if (isChunkLoadError(err)) {
      triggerReloadForChunkError()
    }
  })
  window.addEventListener('vite:preloadError', (event) => {
    event.preventDefault()
    triggerReloadForChunkError()
  })
}
