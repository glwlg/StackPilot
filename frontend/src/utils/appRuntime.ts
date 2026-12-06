import type { AppInstance, DockerContainer } from '@/types'

const SIDECAR_HINTS = [
  'postgres',
  'postgresql',
  'redis',
  'valkey',
  'etcd',
  'minio',
  'mariadb',
  'mysql',
  'mosquitto',
  'grafana',
  'machine-learning',
  'worker',
]

// Non-HTTP infrastructure ports that should not be synthesized as clickable browser URLs
const NON_HTTP_PORTS = new Set([22, 222, 1883, 2379, 2380, 3306, 5432, 6379, 8000, 8883, 9091, 15432, 19000, 19001, 19530, 27017, 30000, 30001])
const PREFERRED_WEB_PORTS = [2283, 4000, 3002, 5244, 13030, 33000, 18000, 9000, 9443, 32108, 3000, 3001, 8080, 8081, 8096, 443, 80]
const HTTPS_ONLY_PORTS = new Set([443, 9443, 8443])

// Known backend-only / host-network stacks whose exposed sidecar ports are not end-user Web UIs
const NON_WEB_APPS: Record<string, string> = {
  milvus: 'gRPC 19530',
  cloudflared: 'Tunnel',
  '1panel': 'Host 网络',
  mysql: 'TCP 3306',
  postgres: 'TCP 5432',
  postgresql: 'TCP 5432',
  redis: 'TCP 6379',
}

const APP_TAGLINES: Record<string, string> = {
  immich: '私有相册与 AI 人脸检索',
  teslamate: '行程记录、能耗与充电统计',
  openlist: '多云盘统一文件挂载入口',
  gitea: '轻量自托管 Git 代码仓库',
  vert: '本地音视频与文档格式转换',
  neko: 'Mihomo 代理流量实时洞察',
  'neko-master': 'Mihomo 代理流量实时洞察',
  zoraxy: '反向代理、内网路由与 TLS',
  portainer: 'Docker 容器与编排可视化',
  glances: '宿主机实时性能与进程监控',
  '1panel': '宿主机运维面板（Host 网络）',
  milvus: '向量数据库引擎',
  cloudflared: 'Cloudflare 零信任隧道守护',
}

const INFRA_CATEGORY_KEYS = new Set(['zoraxy', 'portainer', 'glances', '1panel', 'milvus', 'cloudflared', 'mysql', 'postgres', 'postgresql', 'redis', 'minio', 'traefik', 'caddy', 'nginx', 'watchtower'])

export function isAssociatedInstance(instance: AppInstance): boolean {
  return instance.config?.management === 'associated'
}

export function isComposeInstance(instance: AppInstance): boolean {
  return instance.config?.runtime === 'compose'
}

export function isSystemdInstance(instance: AppInstance): boolean {
  return instance.config?.runtime === 'systemd'
}

export function isManagedComposeInstance(instance: AppInstance): boolean {
  return isComposeInstance(instance) && instance.config?.management === 'managed'
}

export function normalizedAppSlug(instance: AppInstance): string {
  const raw = (instance.compose_project || instance.app_key || instance.name || '').trim().toLowerCase()
  return raw
    .replace(/^stackpilot-(?:app|compose)-/, '')
    .replace(/^compose-/, '')
    .replace(/^big-bear-/, '')
    .replace(/_/g, '-')
}

export function logoKeyForInstance(instance: AppInstance): string {
  return instance.compose_project || instance.app_key || instance.name
}

export function appTaglineForInstance(instance: AppInstance): string {
  const slug = normalizedAppSlug(instance)
  if (APP_TAGLINES[slug]) return APP_TAGLINES[slug]
  const head = slug.split('-')[0] || ''
  if (APP_TAGLINES[head]) return APP_TAGLINES[head]
  if (isComposeInstance(instance)) {
    const total = instance.compose?.services?.length || instance.compose?.container_count || 1
    return `Docker Compose 编排服务（${total} 容器）`
  }
  if (isSystemdInstance(instance)) return '宿主机 Systemd 托管服务'
  return '自托管容器服务'
}

export function appCategoryForInstance(instance: AppInstance): 'personal' | 'infra' {
  const slug = normalizedAppSlug(instance)
  const head = slug.split('-')[0] || ''
  if (INFRA_CATEGORY_KEYS.has(slug) || INFRA_CATEGORY_KEYS.has(head)) return 'infra'
  return 'personal'
}

export function parseImageTag(rawImage?: string | null): string {
  const image = String(rawImage || '').split('@', 1)[0]?.trim() || ''
  if (!image) return ''
  const colon = image.lastIndexOf(':')
  if (colon > image.lastIndexOf('/')) return image.slice(colon + 1)
  return 'latest'
}

export function primaryComposeContainer(instance: AppInstance): DockerContainer | undefined {
  const list = instance.compose?.containers || []
  if (!list.length) return undefined
  if (list.length === 1) return list[0]
  const nameToken = normalizedAppSlug(instance)
  const isSidecar = (item: DockerContainer) => {
    const combined = `${item.compose_service || ''} ${item.name || ''} ${item.image || ''}`.toLowerCase()
    return SIDECAR_HINTS.some((hint) => combined.includes(hint))
  }
  const exact = list.find((item) => {
    if (isSidecar(item)) return false
    const svc = (item.compose_service || '').toLowerCase()
    const cname = (item.name || '').toLowerCase()
    return (
      (nameToken && (svc === nameToken || cname === nameToken)) ||
      svc === 'app' ||
      svc === 'server' ||
      svc === 'standalone' ||
      svc.endsWith('-server')
    )
  })
  if (exact) return exact
  const byImage = list.find((item) => {
    if (isSidecar(item)) return false
    const img = (item.image || '').toLowerCase()
    return Boolean(nameToken && img.includes(nameToken))
  })
  if (byImage) return byImage
  const nonSidecar = list.find((item) => !isSidecar(item))
  return nonSidecar || list[0]
}

export function imageVersionForInstance(instance: AppInstance): string {
  if (isSystemdInstance(instance)) return 'systemd'
  if (isComposeInstance(instance)) {
    const primary = primaryComposeContainer(instance)
    const parsed = parseImageTag(primary?.image)
    return parsed || instance.version || '—'
  }
  const parsed = parseImageTag(String((instance.config || {}).image || instance.container?.image || ''))
  return parsed || instance.version || 'latest'
}

export function exposedPortsForInstance(instance: AppInstance): number[] {
  const ports = new Set<number>()
  if (instance.host_port) ports.add(Number(instance.host_port))
  const collect = (container?: DockerContainer | null) => {
    for (const port of container?.ports || []) {
      if (port.host_port) ports.add(Number(port.host_port))
    }
  }
  collect(instance.container)
  const primary = primaryComposeContainer(instance)
  if (primary) collect(primary)
  for (const container of instance.compose?.containers || []) {
    collect(container)
  }
  return Array.from(ports).filter((p) => Number.isFinite(p) && p > 0)
}

export function primaryWebPort(instance: AppInstance): number | null {
  const slug = normalizedAppSlug(instance)
  const head = slug.split('-')[0] || ''
  if (NON_WEB_APPS[slug] || NON_WEB_APPS[head]) return null

  const primaryPorts = new Set<number>()
  if (instance.host_port) primaryPorts.add(Number(instance.host_port))
  for (const p of instance.container?.ports || []) {
    if (p.host_port) primaryPorts.add(Number(p.host_port))
  }
  const primary = primaryComposeContainer(instance)
  for (const p of primary?.ports || []) {
    if (p.host_port) primaryPorts.add(Number(p.host_port))
  }

  const candidatePrimary = Array.from(primaryPorts).filter((p) => Number.isFinite(p) && p > 0 && !NON_HTTP_PORTS.has(p))
  const candidateAll = exposedPortsForInstance(instance).filter((p) => !NON_HTTP_PORTS.has(p))
  const pool = candidatePrimary.length ? candidatePrimary : candidateAll
  if (!pool.length) return null

  for (const preferred of PREFERRED_WEB_PORTS) {
    if (pool.includes(preferred)) return preferred
  }
  return pool[0] ?? null
}

export function portSummaryForInstance(instance: AppInstance): string {
  const slug = normalizedAppSlug(instance)
  const head = slug.split('-')[0] || ''
  if (NON_WEB_APPS[slug]) return NON_WEB_APPS[slug]
  if (NON_WEB_APPS[head]) return NON_WEB_APPS[head]

  const webPort = primaryWebPort(instance)
  if (webPort) return `:${webPort}`
  const ports = exposedPortsForInstance(instance)
  if (!ports.length) return isSystemdInstance(instance) ? '系统服务' : '内部网络'
  return `:${ports[0]}`
}

function normalizeHttpUrl(rawUrl?: string | null): string | null {
  const raw = typeof rawUrl === 'string' ? rawUrl.trim() : ''
  if (!raw) return null
  try {
    const parsed = new URL(raw)
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null
    if (!parsed.hostname) return null
    if (parsed.pathname === '/' && !parsed.search && !parsed.hash) {
      return parsed.origin
    }
    return parsed.toString()
  } catch {
    return null
  }
}

export function domainUrlForInstance(instance: AppInstance): string | null {
  return normalizeHttpUrl(instance.access_url)
}

export function domainHostForInstance(instance: AppInstance): string | null {
  const domainUrl = domainUrlForInstance(instance)
  if (!domainUrl) return null
  try {
    return new URL(domainUrl).hostname || null
  } catch {
    return null
  }
}

export function lanUrlForInstance(instance: AppInstance, serverHost?: string | null): string | null {
  const domainUrl = domainUrlForInstance(instance)
  const normalizedUrl = normalizeHttpUrl(instance.url)
  if (normalizedUrl) {
    const comparableLan = normalizedUrl.replace(/\/+$/, '').toLowerCase()
    const comparableDomain = domainUrl ? domainUrl.replace(/\/+$/, '').toLowerCase() : ''
    if (comparableLan !== comparableDomain) {
      return normalizedUrl
    }
  }
  const port = primaryWebPort(instance)
  if (!port) return null

  let host = ''
  if (serverHost && serverHost !== 'localhost' && serverHost !== '127.0.0.1' && !serverHost.includes('/')) {
    host = serverHost
  } else {
    if (typeof window === 'undefined') return null
    host = window.location.hostname
  }
  if (!host) return null

  const protocol = HTTPS_ONLY_PORTS.has(port) ? 'https:' : 'http:'
  if ((protocol === 'http:' && port === 80) || (protocol === 'https:' && port === 443)) {
    return `${protocol}//${host}`
  }
  return `${protocol}//${host}:${port}`
}

export function launchUrlForInstance(instance: AppInstance, serverHost?: string | null): string | null {
  return domainUrlForInstance(instance) || lanUrlForInstance(instance, serverHost)
}

export function lanAddressLabelForInstance(instance: AppInstance, serverHost?: string | null): string | null {
  const lanUrl = lanUrlForInstance(instance, serverHost)
  if (!lanUrl) return null
  try {
    const parsed = new URL(lanUrl)
    return parsed.host || parsed.hostname || null
  } catch {
    return lanUrl.replace(/^https?:\/\//i, '').replace(/\/.*$/, '') || null
  }
}

/** Deduplicate Docker IPv4/IPv6 port bindings that map the same host_port -> container */
export function dedupeContainerPorts(ports?: DockerContainer['ports'] | null): Array<{ label: string; host_port?: number | null; container: string }> {
  if (!ports?.length) return []
  const seen = new Set<string>()
  const result: Array<{ label: string; host_port?: number | null; container: string }> = []
  for (const p of ports) {
    const label = p.host_port ? `${p.host_port}:${p.container}` : p.container
    if (seen.has(label)) continue
    seen.add(label)
    result.push({ label, host_port: p.host_port, container: p.container })
  }
  return result
}
