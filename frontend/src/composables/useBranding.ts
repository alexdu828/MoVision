/** 全局品牌资源（Logo / favicon）：登录页与后台布局共享同一来源，未登录也可读取。 */

import { reactive } from 'vue'
import http from '@/api/http'
import { SETTINGS_UPDATED_EVENT } from '@/utils/appEvents'
import { analyzeLogo, type LogoBackdrop } from '@/utils/logo'

interface BrandingResponse {
  system_title?: string
  logo_url?: string
}

const DEFAULT_SYSTEM_TITLE = 'Zabbix 智能巡检系统'

export const branding = reactive({
  system_title: '',
  logo_url: '',
  /** Logo 需要浅色还是深色底衬（由图片亮度自动判断） */
  logo_backdrop: 'light' as LogoBackdrop,
})

let loaded = false
let requestSeq = 0
let faviconSeq = 0

/** 浏览器标签页名称与系统显示名称保持一致。 */
export function applyBrandingTitle() {
  if (typeof document === 'undefined') return
  const name = branding.system_title.trim() || DEFAULT_SYSTEM_TITLE
  const path = typeof window === 'undefined' ? '' : window.location.pathname
  document.title = /\/login\/?$/.test(path) ? `登录 · ${name}` : name
}

function setFavicon(href: string, type?: string) {
  if (typeof document === 'undefined') return
  let link = document.querySelector<HTMLLinkElement>('link[rel~="icon"]')
  if (!link) {
    link = document.createElement('link')
    link.rel = 'icon'
    document.head.appendChild(link)
  }
  link.href = href
  if (type) link.type = type
  else link.removeAttribute('type')
}

async function applyLogo(rawUrl: string) {
  const seq = ++faviconSeq
  const url = rawUrl.trim()
  if (!url) {
    branding.logo_url = ''
    branding.logo_backdrop = 'light'
    setFavicon('/favicon.svg', 'image/svg+xml')
    return
  }
  branding.logo_url = url
  branding.logo_backdrop = 'light'
  const { backdrop, favicon } = await analyzeLogo(url)
  if (seq !== faviconSeq) return
  branding.logo_backdrop = backdrop
  setFavicon(favicon, favicon.startsWith('data:image/png') ? 'image/png' : undefined)
}

export function loadBranding(force = false): Promise<void> {
  if (!force && loaded) return Promise.resolve()
  const seq = ++requestSeq
  return http.get<unknown, BrandingResponse>('/settings/branding', { silent: true })
    .then(async (res) => {
      if (seq !== requestSeq) return
      loaded = true
      branding.system_title = (res?.system_title || '').trim()
      applyBrandingTitle()
      await applyLogo(res?.logo_url || '')
    })
    .catch(() => { /* 保留当前 Logo；接口不可用时不影响登录/布局 */ })
}

export function initBranding() {
  void loadBranding()
  if (typeof window !== 'undefined') {
    window.addEventListener(SETTINGS_UPDATED_EVENT, () => { void loadBranding(true) })
  }
}
