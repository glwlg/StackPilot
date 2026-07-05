type UnknownRecord = Record<string, unknown>

function isRecord(value: unknown): value is UnknownRecord {
  return Boolean(value) && typeof value === 'object'
}

function nonEmptyString(value: unknown): string {
  return typeof value === 'string' && value ? value : ''
}

export function extractDetailMessage(detail: unknown): string {
  const stringDetail = nonEmptyString(detail)
  if (stringDetail) return stringDetail

  if (!isRecord(detail)) return ''

  return nonEmptyString(detail.message) || nonEmptyString(detail.error) || nonEmptyString(detail.detail)
}

export function extractResponseDetailMessage(error: unknown): string {
  if (!isRecord(error)) return ''

  const response = error.response
  if (!isRecord(response)) return ''

  const data = response.data
  if (!isRecord(data)) return ''

  return extractDetailMessage(data.detail)
}

export function formatApiError(error: unknown): string {
  const detailMessage = extractResponseDetailMessage(error)
  if (detailMessage) return detailMessage

  if (isRecord(error) && 'message' in error) {
    return String(error.message)
  }
  return '请求失败'
}
