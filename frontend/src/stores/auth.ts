import { defineStore } from 'pinia'
import type { User } from '@/types'
import { stackpilotApi } from '@/services/stackpilot'

export const useAuthStore = defineStore('auth', {
  state: () => ({
    token: localStorage.getItem('stackpilot_token') || '',
    user: null as User | null,
    initialized: null as boolean | null,
  }),
  getters: {
    isAuthenticated: (state) => Boolean(state.token),
  },
  actions: {
    async loadBootstrapStatus() {
      const status = await stackpilotApi.bootstrapStatus()
      this.initialized = status.initialized
      return status.initialized
    },
    async bootstrap(payload: { email: string; display_name: string; password: string }) {
      const data = await stackpilotApi.bootstrap(payload)
      this.setSession(data.access_token, data.user)
    },
    async login(payload: { email: string; password: string }) {
      const data = await stackpilotApi.login(payload)
      this.setSession(data.access_token, data.user)
    },
    async fetchMe() {
      this.user = await stackpilotApi.me()
      return this.user
    },
    setSession(token: string, user: User) {
      this.token = token
      this.user = user
      this.initialized = true
      localStorage.setItem('stackpilot_token', token)
    },
    logout() {
      this.token = ''
      this.user = null
      localStorage.removeItem('stackpilot_token')
    },
  },
})
