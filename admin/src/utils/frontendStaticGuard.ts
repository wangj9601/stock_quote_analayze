/**
 * 判断开发/预览服务器是否应跳过 ../frontend 静态资源中间件，直接交由 Vite/SPA 处理。
 */
export function shouldSkipFrontendStatic(rawUrl: string): boolean {
  const url = rawUrl || ''
  if (
    url.startsWith('/api') ||
    url.startsWith('/@') ||
    url.startsWith('/src/') ||
    url.startsWith('/node_modules/') ||
    url.startsWith('/assets/')
  ) {
    return true
  }

  const pathname = url.split('?')[0] || ''
  if (
    !pathname ||
    pathname === '/' ||
    pathname === '/index.html' ||
    pathname === '/version.json' ||
    pathname.endsWith('/version.json')
  ) {
    return true
  }

  // 无文件扩展名的一律视为 SPA 路由（如 /m、/m/、/m/dashboard、/models）
  if (!/\/[^/]+\.[^/]+$/.test(pathname)) {
    return true
  }

  return false
}
