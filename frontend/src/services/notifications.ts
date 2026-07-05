import { useNotificationStore } from '@/stores/notifications'

export function notifyError(message: string, title = '操作失败') {
  useNotificationStore().error(message, title)
}

export function notifySuccess(message: string, title = '操作完成') {
  useNotificationStore().success(message, title)
}
