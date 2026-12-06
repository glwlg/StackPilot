import axios from 'axios'
import { extractResponseDetailMessage, formatApiError } from './error-message'
import { notifyError } from './notifications'

declare module 'axios' {
  export interface AxiosRequestConfig {
    skipGlobalError?: boolean
  }
}
export const api = axios.create({
  baseURL: '/api',
  timeout: 120000,
  headers: {
    'Content-Type': 'application/json',
  },
})

api.interceptors.request.use((config) => {
  const token = localStorage.getItem('stackpilot_token')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

let redirectingToLogin = false

api.interceptors.response.use(
  (response) => response,
  (error) => {
    const detailMessage = extractResponseDetailMessage(error)
    error.message = detailMessage || error.message || '请求失败'
    const url = String(error.config?.url || '')
    const status = error.response?.status
    const silentAuthProbe = status === 401 && url.includes('/auth/me')
    if (status === 401 && !url.includes('/auth/login') && !url.includes('/bootstrap') && !silentAuthProbe) {
      localStorage.removeItem('stackpilot_token')
      if (!redirectingToLogin && !window.location.hash.startsWith('#/login')) {
        redirectingToLogin = true
        void Promise.all([import('@/stores/auth'), import('@/router')])
          .then(([{ useAuthStore }, { default: router }]) => {
            useAuthStore().logout()
            return router.replace('/login')
          })
          .finally(() => {
            redirectingToLogin = false
          })
      }
    }
    if (!silentAuthProbe && !error.config?.skipGlobalError) {
      notifyError(error.message)
    }
    return Promise.reject(error)
  },
)

export function formatError(error: unknown): string {
  return formatApiError(error)
}
