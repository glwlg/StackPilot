import { defineStore } from 'pinia'

export type NotificationTone = 'error' | 'success' | 'info' | 'warning'

export interface AppNotification {
  id: number
  tone: NotificationTone
  title: string
  message: string
}

let nextNotificationId = 1

export const useNotificationStore = defineStore('notifications', {
  state: () => ({
    items: [] as AppNotification[],
  }),
  actions: {
    push(notification: Omit<AppNotification, 'id'>) {
      const duplicate = this.items.find(
        (item) => item.tone === notification.tone && item.title === notification.title && item.message === notification.message,
      )
      if (duplicate) return duplicate.id
      const item = { ...notification, id: nextNotificationId++ }
      this.items.push(item)
      window.setTimeout(() => this.remove(item.id), notification.tone === 'error' ? 7000 : 4200)
      return item.id
    },
    error(message: string, title = '操作失败') {
      return this.push({ tone: 'error', title, message })
    },
    success(message: string, title = '操作完成') {
      return this.push({ tone: 'success', title, message })
    },
    remove(id: number) {
      this.items = this.items.filter((item) => item.id !== id)
    },
  },
})
