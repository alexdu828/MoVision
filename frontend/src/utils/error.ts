/** 从未知异常中提取后端 detail / 通用 message，避免各页重复做类型断言。 */
export function errorMessage(e: unknown, fallback = '请求异常'): string {
  if (typeof e === 'object' && e !== null) {
    const err = e as {
      response?: { data?: { detail?: unknown } }
      message?: unknown
    }
    const detail = err.response?.data?.detail
    if (typeof detail === 'string' && detail) return detail
    if (typeof err.message === 'string' && err.message) return err.message
  }
  return fallback
}
