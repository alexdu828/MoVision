// 带鉴权的文件预览/下载工具：token 通过 Authorization 头传递，不再暴露在 URL 中
import { ElMessage } from 'element-plus'

async function openByAuth(url: string, token: string, asDownload: boolean, filename: string, method = "GET", body: unknown = null): Promise<void> {
  // 预览需在点击的同步调用栈里先开占位窗口：await fetch 之后再 window.open
  // 会被 Safari 等浏览器的弹窗拦截器拦掉
  let win: Window | null = null
  if (!asDownload) {
    win = window.open('', '_blank')
    if (!win) {
      ElMessage.error('新窗口被浏览器拦截，请允许本站弹出窗口后重试')
      return
    }
  }
  const headers: Record<string, string> = { Authorization: `Bearer ${token}` }
  if (body !== null) headers["Content-Type"] = "application/json"
  let resp: Response
  try {
    resp = await fetch(url, {
      method,
      headers,
      body: body !== null ? JSON.stringify(body) : undefined,
    })
  } catch (e) {
    console.error("文件获取失败", e)
    win?.close()
    ElMessage.error("文件获取失败，请检查网络或登录状态后重试")
    return
  }
  if (!resp.ok) {
    // 失败分支给出用户可见提示（HTTP 错误体优先取后端 detail）
    console.error("请求失败", resp.status)
    let msg = `文件获取失败（HTTP ${resp.status}）`
    try {
      const text = await resp.text()
      if (text) {
        const parsed = JSON.parse(text)
        if (parsed?.detail) msg = String(parsed.detail)
      }
    } catch { /* 非 JSON 错误体则保留通用提示 */ }
    win?.close()
    ElMessage.error(msg)
    return
  }
  const blob = await resp.blob()
  const objUrl = URL.createObjectURL(blob)
  if (asDownload) {
    // 优先采用服务端 Content-Disposition 中的文件名（支持中文 filename*=UTF-8''）
    let fname = filename || "download"
    const cd = resp.headers.get("Content-Disposition") || ""
    const m = cd.match(/filename\*?=(?:UTF-8'')?"?([^";]+)"?/i)
    if (m) fname = decodeURIComponent(m[1].replace(/^"|"$/g, ""))
    const a = document.createElement("a")
    a.href = objUrl
    a.download = fname
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
  } else {
    win!.location.href = objUrl
  }
  setTimeout(() => URL.revokeObjectURL(objUrl), 60000)
}

const API_PREFIX = '/api/v1'

export async function previewWithAuth(path: string, token?: string | null): Promise<void> {
  const base = (import.meta.env.VITE_API_BASE as string) || ""
  await openByAuth(base + API_PREFIX + path, token || "", false, "")
}

export async function downloadWithAuth(path: string, token?: string | null, filename = "download", method = "GET", body: unknown = null): Promise<void> {
  const base = (import.meta.env.VITE_API_BASE as string) || ""
  await openByAuth(base + API_PREFIX + path, token || "", true, filename, method, body)
}
