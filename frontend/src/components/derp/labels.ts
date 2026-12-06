export const DEFAULT_ACL = [
  '家用设备可以互相访问',
  '家用设备可以访问 VPS',
  'VPS 不能主动访问家用设备',
]

export function privateKeyError(value: string) {
  const text = value.toLowerCase()
  if (text.includes('privkey:') || text.includes('private_key') || text.includes('private key') || text.includes('-----begin')) {
    return '只接受设备公钥，不能保存私钥'
  }
  return ''
}

export function compareTone(status: string) {
  if (status === 'normal') return 'normal'
  if (status === 'pending' || status === '无法核对') return 'warning'
  if (status === '未接入') return 'muted'
  return 'unknown'
}

export function compareLabel(status: string) {
  if (status === '无法核对') return '无法核对'
  if (status === '未接入') return '未接入'
  if (status === 'pending') return '待确认'
  if (status === 'normal') return '已核对'
  return status || '无法核对'
}

export function portLabel(status: string) {
  if (status === 'reachable') return '端口可达'
  if (status === 'unreachable') return '端口不可达'
  if (status === 'partial') return '端口部分可达'
  return '端口未检查'
}

export function identityLabel(status: string) {
  if (status === 'normal') return '身份校验正常'
  if (status === 'failed') return '身份校验异常'
  return '身份校验未完成'
}

export function relayLabel(status: string) {
  if (status === 'normal') return '中继通信正常'
  if (status === 'failed') return '中继通信异常'
  if (status === 'unknown') return '中继结果不足'
  return '中继未测试'
}

export function reachLabel(value: boolean | null) {
  if (value === true) return '可达'
  if (value === false) return '不可达'
  return '未检查'
}

export function serviceLabel(active?: string) {
  if (active === 'active') return '运行中'
  if (active === 'inactive' || active === 'failed') return '已停止'
  if (!active || active === 'unknown') return '无法确认'
  return active
}

export function serviceTone(active?: string) {
  if (active === 'active') return 'active'
  if (active === 'inactive' || active === 'failed') return 'failed'
  return 'unknown'
}

export function authorizationLabel(status: string) {
  if (status === 'authorized') return '已授权'
  return '已撤销'
}

export function originLabel(origin: string) {
  const map: Record<string, string> = {
    baseline: '接管基线',
    remote: '远端文件',
    add_device: '手动添加',
    update_device: '手动更新',
    confirm_change: '确认变更',
    reauthorize_device: '重新授权',
  }
  return map[origin] || ''
}

export function changeKindLabel(kind: string) {
  const map: Record<string, string> = {
    key_rotation: '密钥轮换',
    relogin: '重新登录',
    device_removed: '设备删除',
    unknown_device: '未知设备',
  }
  return map[kind] || kind
}

export function changeStatusLabel(status: string) {
  const map: Record<string, string> = {
    pending: '待确认',
    applied: '已更新',
    dismissed: '已忽略',
    resolved: '已消失',
  }
  return map[status] || status
}

export function changeStatusTone(status: string) {
  if (status === 'applied') return 'applied'
  if (status === 'pending') return 'warning'
  if (status === 'dismissed') return 'dismissed'
  if (status === 'resolved') return 'resolved'
  return 'unknown'
}

export function alertKindLabel(kind: string) {
  const map: Record<string, string> = {
    service_stopped: '服务停止',
    whitelist_anomaly: '白名单异常',
    public_key_change: '公钥变更',
    deploy_failed: '下发失败',
    source_unavailable: '无法核对',
  }
  return map[kind] || kind
}

export function actionLabel(action: string) {
  const map: Record<string, string> = {
    takeover: '接管',
    refresh: '重新读取',
    add_device: '添加设备',
    update_device: '更新设备',
    revoke_device: '撤销授权',
    reauthorize_device: '重新授权',
    confirm_change: '确认变更',
    dismiss_change: '忽略变更',
    update_source: '更新数据源',
    update_region: '更新区域编号',
    reject_test: '随机公钥拒绝测试',
    relay_test: '授权设备中继测试',
    acknowledge_alert: '确认提醒',
  }
  return map[action] || action
}

export function checkLabel(status: string) {
  if (status === 'pass') return '通过'
  if (status === 'fail') return '未通过'
  return '未确认'
}

export function failOpenLabel(value: boolean | null) {
  if (value === true) return '校验失败会放行'
  if (value === false) return '已配置为校验失败拒绝'
  return '没有确认校验失败时是否拒绝'
}

export function recordLine(value: Record<string, unknown> | null | undefined) {
  if (!value) return '--'
  const status = typeof value.status === 'string' ? value.status : ''
  const detail = typeof value.detail === 'string' ? value.detail : ''
  const statusText = status === 'success' ? '成功' : status === 'failed' ? '失败' : status === 'read' ? '已读取' : status === 'matched' ? '一致' : status === 'not_required' ? '无需下发' : status
  return [statusText, detail].filter(Boolean).join('：') || '--'
}

export function nestedDetail(value: Record<string, unknown>, key: string) {
  const item = value[key]
  if (!item || typeof item !== 'object') return ''
  const detail = (item as Record<string, unknown>).detail
  return typeof detail === 'string' ? detail : ''
}

export function visibleText(value: unknown) {
  if (value == null || value === '') return '--'
  const text = String(value)
  if (/privkey:|private key|-----begin/i.test(text)) return '已隐藏'
  return text
}
