import { createRouter, createWebHashHistory } from 'vue-router'
import { useAuthStore } from '@/stores/auth'

const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/bootstrap', name: 'Bootstrap', component: () => import('@/pages/auth/BootstrapPage.vue'), meta: { public: true, title: '首次初始化' } },
    { path: '/login', name: 'Login', component: () => import('@/pages/auth/LoginPage.vue'), meta: { public: true, title: '登录' } },
    { path: '/portal', name: 'PortalLaunchpad', component: () => import('@/pages/portal/PortalLaunchpadPage.vue'), meta: { title: '应用启动页' } },
    {
      path: '/',
      component: () => import('@/layouts/AppLayout.vue'),
      children: [
        { path: '', redirect: '/overview' },
        { path: 'overview', name: 'Overview', component: () => import('@/pages/dashboard/OverviewPage.vue'), meta: { title: '总览' } },
        { path: 'vps', name: 'VpsServers', component: () => import('@/pages/vps/VpsServersPage.vue'), meta: { title: '服务器资产' } },
        { path: 'vps/access', name: 'VpsAccess', component: () => import('@/pages/vps/VpsAccessPage.vue'), meta: { title: '一键接入' } },
        { path: 'vps/install', name: 'VpsInstallWizard', component: () => import('@/pages/vps/VpsInstallWizardPage.vue'), meta: { title: '网络服务维护' } },
        { path: 'docker', name: 'DockerOverview', component: () => import('@/pages/docker/DockerOverviewPage.vue'), meta: { title: 'Docker 概览' } },
        { path: 'docker/containers', name: 'Containers', component: () => import('@/pages/docker/ContainersPage.vue'), meta: { title: '容器' } },
        { path: 'docker/containers/:id', name: 'ContainerDetail', component: () => import('@/pages/docker/ContainerDetailPage.vue'), meta: { title: '容器详情' } },
        { path: 'docker/containers/:id/terminal', name: 'ContainerTerminal', component: () => import('@/pages/docker/ContainerTerminalPage.vue'), meta: { title: '容器终端' } },
        { path: 'docker/images', name: 'Images', component: () => import('@/pages/docker/ImagesPage.vue'), meta: { title: '镜像' } },
        { path: 'docker/volumes', name: 'Volumes', component: () => import('@/pages/docker/VolumesPage.vue'), meta: { title: '数据卷' } },
        { path: 'docker/networks', name: 'Networks', component: () => import('@/pages/docker/NetworksPage.vue'), meta: { title: '网络' } },
        { path: 'docker/compose', name: 'ComposeProjects', component: () => import('@/pages/docker/ComposeProjectsPage.vue'), meta: { title: 'Compose 项目' } },
        { path: 'docker/compose/:name/config', name: 'ComposeConfig', component: () => import('@/pages/docker/ComposeConfigPage.vue'), meta: { title: 'Compose 配置' } },
        { path: 'marketplace', name: 'Marketplace', component: () => import('@/pages/marketplace/MarketplacePage.vue'), meta: { title: '应用市场' } },
        { path: 'marketplace/sources', name: 'AppSources', component: () => import('@/pages/marketplace/AppSourcesPage.vue'), meta: { title: '应用源' } },
        { path: 'marketplace/templates/new', name: 'AppTemplateNew', component: () => import('@/pages/marketplace/AppTemplateEditorPage.vue'), meta: { title: '自定义模板' } },
        { path: 'marketplace/templates/:key/edit', name: 'AppTemplateEdit', component: () => import('@/pages/marketplace/AppTemplateEditPage.vue'), meta: { title: '编辑模板' } },
        { path: 'marketplace/templates/compose/new', name: 'ComposeTemplateNew', component: () => import('@/pages/marketplace/ComposeTemplateEditorPage.vue'), meta: { title: 'Compose 模板' } },
        { path: 'marketplace/templates/compose/:key/edit', name: 'ComposeTemplateEdit', component: () => import('@/pages/marketplace/ComposeTemplateEditPage.vue'), meta: { title: '编辑 Compose 模板' } },
        { path: 'marketplace/install/:key', redirect: (to) => ({ path: '/marketplace', query: { install: String(to.params.key) } }) },
        { path: 'marketplace/instances', name: 'AppInstances', component: () => import('@/pages/marketplace/AppInstancesPage.vue'), meta: { title: '应用实例' } },
        { path: 'monitoring', name: 'Monitoring', component: () => import('@/pages/monitoring/MonitoringPage.vue'), meta: { title: '监控' } },
        { path: 'openclash', name: 'OpenClash', component: () => import('@/pages/openclash/OpenClashPage.vue'), meta: { title: 'OpenClash' } },
        { path: 'zoraxy', name: 'ZoraxyProxy', component: () => import('@/pages/zoraxy/ZoraxyProxyPage.vue'), meta: { title: '反向代理' } },
        { path: 'derp', name: 'DerpStatus', component: () => import('@/pages/derp/DerpStatusPage.vue'), meta: { title: '中继状态' } },
        { path: 'derp/devices', name: 'DerpDevices', component: () => import('@/pages/derp/DerpDevicesPage.vue'), meta: { title: '设备白名单' } },
        { path: 'derp/changes', name: 'DerpChanges', component: () => import('@/pages/derp/DerpChangesPage.vue'), meta: { title: '公钥变更' } },
        { path: 'derp/security', name: 'DerpSecurity', component: () => import('@/pages/derp/DerpSecurityPage.vue'), meta: { title: '安全检查' } },
        { path: 'derp/records', name: 'DerpRecords', component: () => import('@/pages/derp/DerpRecordsPage.vue'), meta: { title: '记录与提醒' } },
        { path: 'files', name: 'Files', component: () => import('@/pages/files/FileManagerPage.vue'), meta: { title: '文件' } },
        { path: 'system/terminal', name: 'SystemTerminal', component: () => import('@/pages/system/SystemTerminalPage.vue'), meta: { title: '系统终端' } },
        { path: 'system/broadcast', name: 'TerminalBroadcast', component: () => import('@/pages/system/TerminalBroadcastPage.vue'), meta: { title: '广播终端' } },
        { path: 'batch', name: 'BatchTasks', component: () => import('@/pages/batch/BatchTasksPage.vue'), meta: { title: '批量任务' } },
        { path: 'batch/:id', name: 'BatchDetail', component: () => import('@/pages/batch/BatchTasksPage.vue'), meta: { title: '批量任务' } },
        { path: 'tasks', name: 'TaskCenter', component: () => import('@/pages/tasks/TaskCenterPage.vue'), meta: { title: '任务中心' } },
        { path: 'backups', name: 'Backups', component: () => import('@/pages/backups/BackupsPage.vue'), meta: { title: '备份' } },
        { path: 'plugins', name: 'Plugins', component: () => import('@/pages/plugins/PluginsPage.vue'), meta: { title: '插件' } },
        { path: 'plugins/subscriptions', name: 'Subscriptions', component: () => import('@/pages/plugins/SubscriptionsPage.vue'), meta: { title: '订阅入口检查' } },
        { path: 'settings', name: 'Settings', component: () => import('@/pages/settings/SettingsPage.vue'), meta: { title: '设置' } },
        { path: 'tasks/:pathMatch(.*)*', redirect: '/tasks' },
        { path: 'logs', redirect: '/overview' },
        { path: ':pathMatch(.*)*', redirect: '/overview' },
      ],
    },
  ],
})

router.beforeEach(async (to) => {
  const auth = useAuthStore()
  document.title = to.meta.title ? `${String(to.meta.title)} · StackPilot` : 'StackPilot'
  if (auth.initialized === null) {
    await auth.loadBootstrapStatus()
  }
  if (!auth.initialized && to.path !== '/bootstrap') {
    return '/bootstrap'
  }
  if (auth.initialized && to.path === '/bootstrap') {
    return auth.token ? '/overview' : '/login'
  }
  if (!to.meta.public && !auth.token) {
    return '/login'
  }
  if (!to.meta.public && auth.token && !auth.user) {
    try {
      await auth.fetchMe()
    } catch {
      auth.logout()
      return '/login'
    }
  }
})

export default router
