/**
 * 用户站静态页链接（stock.html、策略历史等）。
 *
 * - 本地 Vite：admin 已挂载 ../frontend，用同源相对路径即可。
 * - 生产管理端子域（admin.*）：dist 里没有这些 HTML，404 会回落到 Vue index → 空白页；
 *   因此跳到对应 www.* 用户站。
 */

/** admin.xworld-… → www.xworld-…；本地开发返回空串保持相对路径 */
export function publicSiteOrigin(): string {
  if (typeof window === 'undefined') return ''
  const { hostname, protocol } = window.location
  if (hostname === 'localhost' || hostname === '127.0.0.1') return ''
  if (hostname.startsWith('admin.')) {
    return `${protocol}//www.${hostname.slice('admin.'.length)}`
  }
  return ''
}

/** 拼用户站页面完整 URL；path 以 / 开头 */
export function publicPageUrl(pathAndQuery: string): string {
  const raw = String(pathAndQuery || '').trim() || '/'
  const path = raw.startsWith('/') ? raw : `/${raw}`
  const origin = publicSiteOrigin()
  return origin ? `${origin}${path}` : path
}

export function stockDetailUrl(code: string, name?: string): string {
  const c = String(code || '').trim()
  const n = String(name || '').trim()
  const q = new URLSearchParams({ code: c, name: n })
  return publicPageUrl(`/stock.html?${q.toString()}`)
}

export function stockHistoryUrl(code: string): string {
  return publicPageUrl(
    `/stock_history.html?code=${encodeURIComponent(String(code || '').trim())}`
  )
}

export function stockRsTraceUrl(code: string): string {
  return publicPageUrl(
    `/stock_rs_trace.html?code=${encodeURIComponent(String(code || '').trim())}`
  )
}

export function stockGmsTraceUrl(code: string, name?: string): string {
  const q = new URLSearchParams()
  const c = String(code || '').trim()
  const n = String(name || '').trim()
  if (c) q.set('code', c)
  if (n) q.set('name', n)
  return publicPageUrl(`/stock_gms_trace.html?${q.toString()}`)
}

export function stockSbbrTraceUrl(code: string, name?: string): string {
  const q = new URLSearchParams()
  const c = String(code || '').trim()
  const n = String(name || '').trim()
  if (c) q.set('code', c)
  if (n) q.set('name', n)
  return publicPageUrl(`/stock_sbbr_trace.html?${q.toString()}`)
}

/** 行情中心板块详情深链（同花顺口径） */
export function boardDetailUrl(opts: {
  boardKind: 'industry' | 'concept'
  boardCode: string
  boardName?: string
  boardCodeSource?: string
}): string {
  const code = String(opts.boardCode || '').trim()
  const q = new URLSearchParams({
    board_kind: opts.boardKind === 'concept' ? 'concept' : 'industry',
    board_code: code,
    board_code_source: opts.boardCodeSource || 'tonghuashun',
  })
  const name = String(opts.boardName || '').trim()
  if (name) q.set('board_name', name)
  return publicPageUrl(`/board_detail.html?${q.toString()}`)
}
