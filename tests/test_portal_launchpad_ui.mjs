import assert from 'node:assert/strict'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import path from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import vm from 'node:vm'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const frontendPkg = path.resolve(__dirname, '../frontend/package.json')
const requireFromFrontend = createRequire(frontendPkg)

const ts = requireFromFrontend('typescript')
const vue = requireFromFrontend('vue')
const serverRenderer = requireFromFrontend('vue/server-renderer')
const { compileScript, compileTemplate, parse } = requireFromFrontend('@vue/compiler-sfc')

function loadTranspiledTs(filePath) {
  const source = fs.readFileSync(filePath, 'utf8')
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      esModuleInterop: true,
    },
    fileName: filePath,
  })
  const mod = { exports: {} }
  const sandbox = {
    module: mod,
    exports: mod.exports,
    URL,
    URLSearchParams,
    require: (id) => {
      if (id === 'vue') return vue
      return requireFromFrontend(id)
    },
  }
  vm.runInNewContext(outputText, sandbox, { filename: filePath })
  return mod.exports
}

function loadPortalLaunchpadComponent({ instancesData, serversData, overviewData, routerPushes, openedWindows }) {
  const sfcPath = path.resolve(__dirname, '../frontend/src/pages/portal/PortalLaunchpadPage.vue')
  const sfcSource = fs.readFileSync(sfcPath, 'utf8')
  const { descriptor, errors } = parse(sfcSource, { filename: sfcPath })
  assert.equal(errors.length, 0, `SFC parse errors: ${JSON.stringify(errors)}`)

  const id = 'portal-launchpad-test'
  const compiledScript = compileScript(descriptor, { id, inlineTemplate: false })
  const compiledTemplate = compileTemplate({
    source: descriptor.template.content,
    filename: sfcPath,
    id,
    ssr: true,
    ssrCssVars: [],
    compilerOptions: {
      bindingMetadata: compiledScript.bindings,
    },
  })
  assert.equal(compiledTemplate.errors.length, 0, `Template compile errors: ${JSON.stringify(compiledTemplate.errors)}`)

  const appRuntimeExports = loadTranspiledTs(path.resolve(__dirname, '../frontend/src/utils/appRuntime.ts'))

  const stubComponent = (name, extraProps = []) =>
    vue.defineComponent({
      name,
      props: extraProps,
      template: `<span class="stub-${name}" />`,
    })

  const iconStub = (name) =>
    vue.defineComponent({
      name,
      template: `<svg data-icon="${name}" />`,
    })

  const moduleMocks = {
    vue,
    'vue/server-renderer': serverRenderer,
    'vue-router': {
      useRouter: () => ({
        push: (target) => {
          routerPushes.push(target)
          return Promise.resolve()
        },
      }),
    },
    'lucide-vue-next': {
      ArrowRight: iconStub('ArrowRight'),
      ArrowUpRight: iconStub('ArrowUpRight'),
      RefreshCw: iconStub('RefreshCw'),
      Search: iconStub('Search'),
    },
    '@/utils/appRuntime': appRuntimeExports,
    '@/services/stackpilot': {
      stackpilotApi: {
        overview: async () => overviewData,
        appInstances: async () => instancesData,
      },
    },
    '@/stores/auth': {
      useAuthStore: () => ({ user: { display_name: 'Master' } }),
    },
    '@/stores/target': {
      useTargetStore: () => ({
        servers: serversData,
        scope: 'server:5',
        loadServers: async () => serversData,
      }),
    },
    '@/components/shared/BrandMark.vue': stubComponent('BrandMark', ['size']),
    '@/components/marketplace/BrandLogo.vue': stubComponent('BrandLogo', ['appKey', 'appName', 'size']),
    '@/components/shared/ThemeToggle.vue': stubComponent('ThemeToggle'),
    '@/components/shared/CommandPalette.vue': stubComponent('CommandPalette'),
  }

  const transpile = (code, filename) =>
    ts.transpileModule(code, {
      compilerOptions: {
        module: ts.ModuleKind.CommonJS,
        target: ts.ScriptTarget.ES2022,
        esModuleInterop: true,
      },
      fileName: filename,
    }).outputText

  const scriptMod = { exports: {} }
  const sandboxWindow = {
    open: (...args) => openedWindows.push(args),
    location: { hostname: '192.168.1.10' },
  }
  const commonRequire = (idName) => {
    if (Object.hasOwn(moduleMocks, idName)) return moduleMocks[idName]
    return requireFromFrontend(idName)
  }

  vm.runInNewContext(
    transpile(compiledScript.content, `${sfcPath}.script.ts`),
    {
      module: scriptMod,
      exports: scriptMod.exports,
      require: commonRequire,
      window: sandboxWindow,
      console,
    },
    { filename: `${sfcPath}.script.ts` },
  )

  const tplMod = { exports: {} }
  vm.runInNewContext(
    transpile(compiledTemplate.code, `${sfcPath}.ssr.ts`),
    {
      module: tplMod,
      exports: tplMod.exports,
      require: commonRequire,
      console,
    },
    { filename: `${sfcPath}.ssr.ts` },
  )

  const component = scriptMod.exports.default
  component.ssrRender = tplMod.exports.ssrRender
  return { component, sfcSource }
}

const SAMPLE_INSTANCES = [
  {
    id: 8,
    server_id: 5,
    app_key: 'compose-project',
    name: 'Immich',
    version: 'latest',
    compose_project: 'immich',
    install_path: '/opt/immich',
    status: 'running',
    url: 'http://192.168.1.10:2283',
    access_url: 'https://immich.example.com',
    container_name: null,
    host_port: 2283,
    config: { runtime: 'compose', management: 'associated' },
    created_at: '2026-12-05T00:00:00Z',
    updated_at: '2026-12-05T00:00:00Z',
  },
  {
    id: 10,
    server_id: 5,
    app_key: 'compose-project',
    name: '1Panel',
    version: 'latest',
    compose_project: '1panel',
    install_path: '/opt/1panel',
    status: 'running',
    url: 'http://192.168.1.10:10086',
    access_url: 'https://1p.example.com',
    container_name: null,
    host_port: null,
    config: { runtime: 'compose', management: 'associated' },
    created_at: '2026-12-05T00:00:00Z',
    updated_at: '2026-12-05T00:00:00Z',
  },
  {
    id: 1,
    server_id: 5,
    app_key: 'glances',
    name: 'Glances',
    version: '4.3',
    compose_project: 'stackpilot-app-glances-e06143e465',
    install_path: '',
    status: 'running',
    url: 'http://192.168.1.10:32108',
    access_url: null,
    container_name: 'glances',
    host_port: 32108,
    config: { runtime: 'docker', management: 'managed' },
    created_at: '2026-12-05T00:00:00Z',
    updated_at: '2026-12-05T00:00:00Z',
  },
  {
    id: 3,
    server_id: 5,
    app_key: 'compose-project',
    name: 'Cloudflared',
    version: 'latest',
    compose_project: 'cloudflared',
    install_path: '/opt/cloudflared',
    status: 'running',
    url: null,
    access_url: null,
    container_name: null,
    host_port: null,
    config: { runtime: 'compose', management: 'associated' },
    created_at: '2026-12-05T00:00:00Z',
    updated_at: '2026-12-05T00:00:00Z',
  },
]

test('PortalLaunchpadPage renders domain primary launch + secondary LAN link and preserves fallback for domain-less apps', async () => {
  const routerPushes = []
  const openedWindows = []
  const { component, sfcSource } = loadPortalLaunchpadComponent({
    instancesData: SAMPLE_INSTANCES,
    serversData: [{ id: 5, host: '192.168.1.10' }],
    overviewData: { server: { hostname: 'debian', cpu_percent: 12, memory: { percent: 40 } } },
    routerPushes,
    openedWindows,
  })

  // Verify accessible non-nested card markup and click/keyboard guards in template
  assert.match(sfcSource, /<article[\s\S]*class="portal-card"[\s\S]*role="button"[\s\S]*tabindex="0"/)
  assert.doesNotMatch(sfcSource, /<button[^>]*class="portal-card"/)
  assert.match(sfcSource, /@click\.stop/)
  assert.match(sfcSource, /event\.target !== event\.currentTarget/)

  // Instantiate component via SSR wrapper using onServerPrefetch so load() completes before rendering
  let capturedSetup = null
  const SsrPortalComponent = vue.defineComponent({
    ...component,
    setup(props, ctx) {
      const bindings = component.setup(props, ctx)
      capturedSetup = bindings
      vue.onServerPrefetch(() => bindings.load())
      return bindings
    },
  })

  const app = vue.createSSRApp(SsrPortalComponent)
  app.component(
    'RouterLink',
    vue.defineComponent({
      props: ['to'],
      template: '<a :href="String(to)"><slot /></a>',
    }),
  )

  const html = await serverRenderer.renderToString(app)

  // Domain-configured cards show domain chip AND secondary LAN <a target="_blank"> link
  assert.match(html, /class="portal-domain-chip mono"[^>]*>immich\.example\.com</)
  assert.match(html, /class="portal-lan-link mono" href="http:\/\/192\.168\.1\.10:2283" target="_blank" rel="noopener noreferrer"[^>]*>\s*LAN 192\.168\.1\.10:2283/)
  assert.match(html, /class="portal-domain-chip mono"[^>]*>1p\.example\.com</)
  assert.match(html, /class="portal-lan-link mono" href="http:\/\/192\.168\.1\.10:10086" target="_blank" rel="noopener noreferrer"[^>]*>\s*LAN 192\.168\.1\.10:10086/)

  // Domain-less app (Glances) falls back to port badge without domain chip or secondary LAN pill
  assert.match(html, /<strong>Glances<\/strong>/)
  assert.match(html, /<span class="portal-port mono">:32108<\/span>/)

  // Non-web app (Cloudflared) shows internal live tag
  assert.match(html, /is-internal portal-card/)
  assert.match(html, /<strong>Cloudflared<\/strong>/)

  // Exercise click and keyboard interaction handlers directly on setup state
  const byName = Object.fromEntries(capturedSetup.enrichedApps.value.map((item) => [item.instance.name, item]))

  const plain = (val) => JSON.parse(JSON.stringify(val))

  // 1. Clicking domain-configured Immich opens https://immich.example.com
  capturedSetup.handleAppClick(byName.Immich)
  assert.deepEqual(plain(openedWindows.at(-1)), ['https://immich.example.com', '_blank', 'noopener,noreferrer'])

  // 2. Keyboard Enter on nested child (target !== currentTarget, e.g. LAN <a>) must NOT double-open primary domain
  const beforeCount = openedWindows.length
  let prevented = false
  capturedSetup.onCardKeydown(
    {
      key: 'Enter',
      target: { tagName: 'A' },
      currentTarget: { tagName: 'ARTICLE' },
      preventDefault: () => {
        prevented = true
      },
    },
    byName.Immich,
  )
  assert.equal(openedWindows.length, beforeCount)
  assert.equal(prevented, false)

  // 3. Keyboard Space on card itself (target === currentTarget) prevents scroll and opens primary domain
  const cardEl = { tagName: 'ARTICLE' }
  capturedSetup.onCardKeydown(
    {
      key: ' ',
      target: cardEl,
      currentTarget: cardEl,
      preventDefault: () => {
        prevented = true
      },
    },
    byName['1Panel'],
  )
  assert.equal(prevented, true)
  assert.deepEqual(plain(openedWindows.at(-1)), ['https://1p.example.com', '_blank', 'noopener,noreferrer'])

  // 4. Clicking domain-less Glances falls back to LAN IP:port
  capturedSetup.handleAppClick(byName.Glances)
  assert.deepEqual(plain(openedWindows.at(-1)), ['http://192.168.1.10:32108', '_blank', 'noopener,noreferrer'])

  // 5. Clicking non-web Cloudflared navigates to instance detail route
  capturedSetup.handleAppClick(byName.Cloudflared)
  assert.deepEqual(plain(routerPushes.at(-1)), { path: '/marketplace/instances', query: { instance: '3' } })

  // 6. Search filter matches access_url / domain host
  capturedSetup.query.value = '1p.example.com'
  assert.deepEqual(
    plain(capturedSetup.filteredApps.value.map((item) => item.instance.name)),
    ['1Panel'],
  )
  capturedSetup.query.value = 'immich.example'
  assert.deepEqual(
    plain(capturedSetup.filteredApps.value.map((item) => item.instance.name)),
    ['Immich'],
  )
})
