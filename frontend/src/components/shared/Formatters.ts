export function formatBytes(value?: number | null): string {
  if (value == null || value < 0) return '--'
  if (value === 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let size = value
  let unit = 0
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024
    unit += 1
  }
  return `${size.toFixed(size >= 10 || unit === 0 ? 0 : 1)} ${units[unit]}`
}

export function formatDate(value?: string | number | null): string {
  if (!value) return '--'
  const date = typeof value === 'number' ? new Date(value > 10_000_000_000 ? value : value * 1000) : new Date(value)
  if (Number.isNaN(date.getTime())) return '--'
  return date.toLocaleString('zh-CN', { hour12: false })
}

export function riskText(value?: string | null): string {
  const map: Record<string, string> = {
    low: '低',
    medium: '中',
    high: '高',
  }
  return map[value || ''] || value || '--'
}
