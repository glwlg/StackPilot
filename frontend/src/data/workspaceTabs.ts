import {
  Activity,
  Box,
  HardDrive,
  Image,
  KeyRound,
  Layers,
  ListChecks,
  Network,
  Radio,
  ScrollText,
  ShieldCheck,
  SquareTerminal,
  Users,
} from 'lucide-vue-next'
import type { WorkspaceTabItem } from '@/components/shared/WorkspaceTabs.vue'

export const DOCKER_WORKSPACE_TABS: WorkspaceTabItem[] = [
  { to: '/docker', label: '概览', icon: Box, exact: true },
  { to: '/docker/compose', label: 'Compose', icon: Layers },
  { to: '/docker/containers', label: '容器', icon: Box },
  { to: '/docker/images', label: '镜像', icon: Image },
  { to: '/docker/volumes', label: '数据卷', icon: HardDrive },
  { to: '/docker/networks', label: '网络', icon: Network },
]

export const TERMINAL_WORKSPACE_TABS: WorkspaceTabItem[] = [
  { to: '/system/terminal', label: '系统终端', icon: SquareTerminal },
  { to: '/system/broadcast', label: '广播终端', icon: Radio },
]

export const TASKS_WORKSPACE_TABS: WorkspaceTabItem[] = [
  { to: '/tasks', label: '任务中心', icon: ListChecks },
  { to: '/batch', label: '批量任务', icon: Layers },
]

export const DERP_WORKSPACE_TABS: WorkspaceTabItem[] = [
  { to: '/derp', label: '状态', icon: Activity, exact: true },
  { to: '/derp/devices', label: '白名单', icon: Users },
  { to: '/derp/changes', label: '公钥变更', icon: KeyRound },
  { to: '/derp/security', label: '安全检查', icon: ShieldCheck },
  { to: '/derp/records', label: '记录与提醒', icon: ScrollText },
]
