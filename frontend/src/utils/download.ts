// 带鉴权的文件预览/下载工具：token 通过 Authorization 头传递，不再暴露在 URL 中
async function openByAuth(url: string, token: string, asDownload: boolean, filename: string): Promise<void> {
  const resp = await fetch(url, {
    method: "GET",
    headers: { Authorization: `Bearer ${token}` },
  })
  if (!resp.ok) {
    console.error("请求失败", resp.status)
    return
  }
  const blob = await resp.blob()
  const objUrl = URL.createObjectURL(blob)
  if (asDownload) {
    const a = document.createElement("a")
    a.href = objUrl
    a.download = filename
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
  } else {
    window.open(objUrl, "_blank")
  }
  setTimeout(() => URL.revokeObjectURL(objUrl), 60000)
}

const API_PREFIX = '/api/v1'

export async function previewWithAuth(path: string, token?: string | null): Promise<void> {
  const base = (import.meta.env.VITE_API_BASE as string) || ""
  await openByAuth(base + API_PREFIX + path, token || "", false, "")
}

export async function downloadWithAuth(path: string, token?: string | null, filename = "download"): Promise<void> {
  const base = (import.meta.env.VITE_API_BASE as string) || ""
  await openByAuth(base + API_PREFIX + path, token || "", true, filename)
}
