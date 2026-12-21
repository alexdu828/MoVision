/** Logo 视觉适配工具：分析亮度以选择浅/深底衬，并生成方形 favicon（避免横版 Logo 被压扁、透明深/浅图在标签页不可见）。 */

export type LogoBackdrop = 'light' | 'dark'

export interface LogoAnalysis {
  /** 底衬颜色：light=白底，dark=深色底 */
  backdrop: LogoBackdrop
  /** 生成的方形 favicon data URL；分析失败时回退为原图地址 */
  favicon: string
}

function loadImage(src: string): Promise<HTMLImageElement> {
  const { promise, resolve, reject } = Promise.withResolvers<HTMLImageElement>()
  const img = new Image()
  // 外链图片尝试 CORS 取样；失败会回退原图，不影响页面展示
  if (/^https?:\/\//i.test(src) && typeof window !== 'undefined' && !src.startsWith(window.location.origin)) {
    img.crossOrigin = 'anonymous'
  }
  img.onload = () => resolve(img)
  img.onerror = () => reject(new Error('image load failed'))
  img.src = src
  return promise
}

export async function analyzeLogo(src: string): Promise<LogoAnalysis> {
  const fallback: LogoAnalysis = { backdrop: 'light', favicon: src }
  if (!src || typeof document === 'undefined' || typeof Image === 'undefined') return fallback
  try {
    const img = await loadImage(src)
    const sw = Math.max(1, img.naturalWidth || img.width || 32)
    const sh = Math.max(1, img.naturalHeight || img.height || 32)

    const sample = document.createElement('canvas')
    sample.width = 32
    sample.height = 32
    const sctx = sample.getContext('2d', { willReadFrequently: true })
    if (!sctx) return fallback
    sctx.drawImage(img, 0, 0, 32, 32)
    const pixels = sctx.getImageData(0, 0, 32, 32).data
    let sum = 0
    let weight = 0
    for (let i = 0; i < pixels.length; i += 4) {
      const alpha = pixels[i + 3] / 255
      if (alpha < 0.08) continue
      const lum = (0.2126 * pixels[i] + 0.7152 * pixels[i + 1] + 0.0722 * pixels[i + 2]) / 255
      sum += lum * alpha
      weight += alpha
    }
    // 近白色透明 Logo 用深底，其余用白底，保证明暗主题下都可见
    const backdrop: LogoBackdrop = weight > 0 && sum / weight > 0.72 ? 'dark' : 'light'

    const size = 64
    const fav = document.createElement('canvas')
    fav.width = size
    fav.height = size
    const fctx = fav.getContext('2d')
    if (!fctx) return { backdrop, favicon: src }
    // 保留透明底；仅近白色 Logo 需要深色底衬才能在标签页可见
    if (backdrop === 'dark') {
      fctx.fillStyle = '#161616'
      fctx.fillRect(0, 0, size, size)
    }
    const pad = 6
    const scale = Math.min((size - pad * 2) / sw, (size - pad * 2) / sh)
    const w = Math.max(1, Math.round(sw * scale))
    const h = Math.max(1, Math.round(sh * scale))
    fctx.drawImage(img, Math.round((size - w) / 2), Math.round((size - h) / 2), w, h)
    return { backdrop, favicon: fav.toDataURL('image/png') }
  } catch {
    return fallback
  }
}
