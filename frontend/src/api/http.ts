/** Axios 实例封装 */

import axios from 'axios'
import { ElMessage } from 'element-plus'
import router from '@/router'

const http = axios.create({
  baseURL: '/api/v1',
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
    const detail = error.response?.data?.detail || error.message

    if (status === 401) {
      localStorage.removeItem('patrol_token')
      localStorage.removeItem('patrol_username')
      localStorage.removeItem('patrol_role')
      localStorage.removeItem('patrol_must_change')
      router.push('/login')
      ElMessage.error('登录已过期，请重新登录')
    } else if (status === 403) {
      ElMessage.error('无权限执行此操作')
    } else if (status >= 500) {
      ElMessage.error('服务器错误，请稍后重试')
    } else {
      ElMessage.error(detail)
    }
    return Promise.reject(error)
  },
)

export default http
