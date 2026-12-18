/** Axios 实例封装
 *  响应拦截器统一解包 response.data：调用方拿到的是业务体而非 AxiosResponse。
 *  axios 泛型的第二个参数 R 即解包后的返回类型（默认 AxiosResponse<T>），
 *  需要具体类型时显式传入，如 http.post<unknown, TestResult>(...)，与 api/index.ts 的 http.post<unknown, LoginResponse> 同口径。 */

import axios from 'axios'
import { ElMessage } from 'element-plus'
import router from '@/router'
import { useAuthStore } from '@/store/auth'

declare module 'axios' {
  export interface AxiosRequestConfig {
    /** 静默请求：失败时不弹全局错误提示，由调用方展示局部状态 */
    silent?: boolean
  }
}

const http = axios.create({
  baseURL: import.meta.env.VITE_API_BASE || '/api/v1',
  timeout: 30000,
  // 注意：不要在此设置实例级 Content-Type: application/json。
  // 否则 axios 会把 FormData（如 Logo 上传）误转为 JSON 字符串发送，
  // 导致后端收不到文件字段。axios 会自动为对象体设置 JSON，
  // 为 FormData 体交由浏览器设置 multipart/form-data。
})

// 请求拦截器：自动添加 Token
http.interceptors.request.use(
  (config) => {
    const token = localStorage.getItem('patrol_token')
    if (token) {
      config.headers.Authorization = `Bearer ${token}`
    }
    return config
  },
  (error) => Promise.reject(error),
)

// 响应拦截器：统一错误处理
http.interceptors.response.use(
  (response) => response.data,
  (error) => {
    const status = error.response?.status
    const rawDetail = error.response?.data?.detail
    const detail = Array.isArray(rawDetail)
      ? rawDetail.map((d: { loc?: unknown[]; msg?: string }) => `${(d.loc || []).slice(1).join('.')}: ${d.msg || ''}`).join('；')
      : rawDetail || error.message

    if (status === 401) {
      // 登录接口自身的 401（密码错误等）交由登录页展示，不走会话过期逻辑
      if (error.config?.url?.includes('/auth/login')) return Promise.reject(error)
      // 仅清 localStorage 不够：路由守卫以 Pinia store 的 token 判断登录态，
      // 需同步清空 store，否则跳 /login 会被守卫以“已登录”弹回，无法重新登录
      useAuthStore().clearSession()
      router.push('/login')
      ElMessage.error('登录已过期，请重新登录')
    } else if (!error.config?.silent) {
      if (status === 403) {
        ElMessage.error(error.response?.data?.detail || '无权限执行此操作')
      } else if (status >= 500) {
        ElMessage.error('服务器错误，请稍后重试')
      } else {
        ElMessage.error(detail)
      }
    }
    return Promise.reject(error)
  },
)

export default http
