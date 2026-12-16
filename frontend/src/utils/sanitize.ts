// AI 生成 HTML 的渲染兜底消毒（纵深防御，2026-12-16 整体代码评审 P2#2）。
//
// 后端 AIAnalyzer._markdown_to_html 已做白名单标签消毒（仅格式类标签、仅 class 属性），
// 但 v-html 渲染面的安全性完全依赖「所有写入路径都过该消毒器」这一隐含契约——
// 未来新 AI 链路、数据迁移或手工改库绕过它即成活 XSS。
// 此处为前端兜底：无论内容来源如何，v-html 渲染只接受 DOMPurify 消毒后的输出。
import DOMPurify from 'dompurify'

export function sanitizeHtml(dirty: string | null | undefined): string {
  return DOMPurify.sanitize(dirty ?? '')
}
