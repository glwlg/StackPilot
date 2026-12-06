import type { DockerContainer } from '@/types'

type ContainerState = Pick<DockerContainer, 'status' | 'health'>

interface ComposeProjectState {
  container_count: number
  running_count: number
  containers: ContainerState[]
}

export function containerNeedsAttention(container: ContainerState) {
  return container.status === 'running' && container.health === 'unhealthy'
}

export function containerBadgeStatus(container: ContainerState) {
  if (containerNeedsAttention(container)) return 'failed'
  return container.status === 'running' ? 'running' : 'muted'
}

export function containerStatusLabel(container: ContainerState) {
  if (containerNeedsAttention(container)) return '健康检查失败'
  const labels: Record<string, string> = {
    running: '运行中',
    exited: '已退出',
    created: '已创建',
    paused: '已暂停',
    restarting: '重启中',
    removing: '删除中',
    dead: '已失效',
  }
  return labels[container.status] || container.status
}

export function containerDeleteNeedsForce(container: ContainerState) {
  return ['running', 'paused', 'restarting'].includes(container.status)
}

export function projectNeedsAttention(project: ComposeProjectState) {
  return project.containers.some(containerNeedsAttention)
}

export function projectBadgeStatus(project: ComposeProjectState) {
  if (projectNeedsAttention(project)) return 'failed'
  return project.container_count > 0 && project.running_count === project.container_count ? 'running' : 'muted'
}

export function projectStatusLabel(project: ComposeProjectState) {
  if (projectNeedsAttention(project)) return '健康异常'
  if (!project.container_count) return '无容器'
  if (project.running_count === project.container_count) return '全部运行'
  return `${project.running_count} / ${project.container_count} 运行`
}
