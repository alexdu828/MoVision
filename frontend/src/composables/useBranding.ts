/** 全局品牌资源（Logo / favicon）：登录页与后台布局共享同一来源，未登录也可读取。 */

import { reactive } from 'vue'
import http from '@/api/http'
import { SETTINGS_UPDATED_EVENT } from '@/utils/appEvents'
import { analyzeLogo, type LogoBackdrop } from '@/utils/logo'

interface BrandingResponse {
  system_title?: string
  logo_url?: string
  app_version?: string
  product_description?: string
}

const DEFAULT_SYSTEM_TITLE = 'Sentinel'
const DEFAULT_APP_VERSION = '1.11.4'
const DEFAULT_PRODUCT_DESCRIPTION = '智能巡检与故障分析平台。把噪声收束成判断，让每一次异常都有清晰的落点。'

export const branding = reactive({
  system_title: '',
  logo_url: '',
  app_version: DEFAULT_APP_VERSION,
  product_description: DEFAULT_PRODUCT_DESCRIPTION,
  /** Logo 需要浅色还是深色底衬（由图片亮度自动判断） */
  logo_backdrop: 'light' as LogoBackdrop,
})

function cleanTitle(raw: string) {
  return (raw || '').replace(/zabbix/gi, '').replace(/\s{2,}/g, ' ').trim()
}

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
      branding.system_title = cleanTitle(res?.system_title || '')
      branding.app_version = (res?.app_version || '').trim() || DEFAULT_APP_VERSION
      const desc = (res?.product_description || '').trim()
      branding.product_description = desc && !/zabbix/i.test(desc) ? desc : DEFAULT_PRODUCT_DESCRIPTION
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
