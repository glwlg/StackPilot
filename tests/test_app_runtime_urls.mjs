import assert from 'node:assert/strict'
import path from 'node:path'
import { test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const appRuntimePath = path.resolve(__dirname, '../frontend/src/utils/appRuntime.ts')
const runtimeModule = import(pathToFileURL(appRuntimePath).href)

function makeInstance(overrides = {}) {
  return {
    id: 1,
    server_id: 5,
    app_key: 'compose-project',
    name: 'App',
    version: 'latest',
    compose_project: 'app',
    install_path: '/opt/app',
    status: 'running',
    url: null,
    access_url: null,
    container_name: null,
    host_port: null,
    config: { runtime: 'compose', management: 'associated' },
    container: null,
    compose: null,
    service: null,
    created_at: '2026-12-05T00:00:00Z',
    updated_at: '2026-12-05T00:00:00Z',
    ...overrides,
  }
}

test('runs in Node without global window and resolves domain-configured app defaults + LAN fallback', async () => {
  assert.equal(typeof globalThis.window, 'undefined')
  const {
    domainHostForInstance,
    domainUrlForInstance,
    lanAddressLabelForInstance,
    lanUrlForInstance,
    launchUrlForInstance,
  } = await runtimeModule

  const immich = makeInstance({
    id: 8,
    name: 'Immich',
    compose_project: 'immich',
    access_url: 'https://immich.example.com/',
    host_port: 2283,
  })

  assert.equal(domainUrlForInstance(immich), 'https://immich.example.com')
  assert.equal(domainHostForInstance(immich), 'immich.example.com')
  assert.equal(launchUrlForInstance(immich, '192.168.1.10'), 'https://immich.example.com')
  assert.equal(lanUrlForInstance(immich, '192.168.1.10'), 'http://192.168.1.10:2283')
  assert.equal(lanAddressLabelForInstance(immich, '192.168.1.10'), '192.168.1.10:2283')

  // Without window or explicit serverHost, lanUrl returns null safely while domain launchUrl still resolves
  assert.equal(lanUrlForInstance(immich), null)
  assert.equal(launchUrlForInstance(immich), 'https://immich.example.com')
})

test('1Panel host-network app with access_url and LAN url exposes domain default and LAN IP:port', async () => {
  const {
    domainHostForInstance,
    domainUrlForInstance,
    lanAddressLabelForInstance,
    lanUrlForInstance,
    launchUrlForInstance,
    portSummaryForInstance,
  } = await runtimeModule

  const onePanel = makeInstance({
    id: 10,
    name: '1Panel',
    compose_project: '1panel',
    access_url: 'https://1p.example.com',
    url: 'http://192.168.1.10:10086',
    host_port: null,
  })

  assert.equal(domainUrlForInstance(onePanel), 'https://1p.example.com')
  assert.equal(domainHostForInstance(onePanel), '1p.example.com')
  assert.equal(launchUrlForInstance(onePanel, '192.168.1.10'), 'https://1p.example.com')
  assert.equal(lanUrlForInstance(onePanel, '192.168.1.10'), 'http://192.168.1.10:10086')
  assert.equal(lanAddressLabelForInstance(onePanel, '192.168.1.10'), '192.168.1.10:10086')
  assert.equal(portSummaryForInstance(onePanel), 'Host 网络')
})

test('domain-less apps fall back to LAN IP:port from url or host_port', async () => {
  const {
    domainHostForInstance,
    domainUrlForInstance,
    lanAddressLabelForInstance,
    lanUrlForInstance,
    launchUrlForInstance,
  } = await runtimeModule

  const glancesWithUrl = makeInstance({
    id: 1,
    app_key: 'glances',
    name: 'Glances',
    compose_project: 'stackpilot-app-glances-e06143e465',
    access_url: null,
    url: 'http://192.168.1.10:32108',
    host_port: 32108,
    config: { runtime: 'docker', management: 'managed' },
  })
  assert.equal(domainUrlForInstance(glancesWithUrl), null)
  assert.equal(domainHostForInstance(glancesWithUrl), null)
  assert.equal(lanUrlForInstance(glancesWithUrl, '192.168.1.10'), 'http://192.168.1.10:32108')
  assert.equal(launchUrlForInstance(glancesWithUrl, '192.168.1.10'), 'http://192.168.1.10:32108')
  assert.equal(lanAddressLabelForInstance(glancesWithUrl, '192.168.1.10'), '192.168.1.10:32108')

  const glancesFromPort = makeInstance({
    id: 101,
    app_key: 'glances',
    name: 'Glances',
    compose_project: 'stackpilot-app-glances-test',
    access_url: null,
    url: null,
    host_port: 32108,
    config: { runtime: 'docker', management: 'managed' },
  })
  assert.equal(lanUrlForInstance(glancesFromPort, '192.168.1.10'), 'http://192.168.1.10:32108')
  assert.equal(launchUrlForInstance(glancesFromPort, '192.168.1.10'), 'http://192.168.1.10:32108')
})

test('non-web apps (Cloudflared, Milvus) return null launch and LAN URLs', async () => {
  const {
    domainUrlForInstance,
    lanUrlForInstance,
    launchUrlForInstance,
    portSummaryForInstance,
    primaryWebPort,
  } = await runtimeModule

  const cloudflared = makeInstance({
    id: 3,
    name: 'Cloudflared',
    compose_project: 'cloudflared',
    access_url: null,
    url: null,
    host_port: null,
  })
  assert.equal(primaryWebPort(cloudflared), null)
  assert.equal(domainUrlForInstance(cloudflared), null)
  assert.equal(lanUrlForInstance(cloudflared, '192.168.1.10'), null)
  assert.equal(launchUrlForInstance(cloudflared, '192.168.1.10'), null)
  assert.equal(portSummaryForInstance(cloudflared), 'Tunnel')

  const milvus = makeInstance({
    id: 12,
    name: 'Milvus',
    compose_project: 'milvus',
    access_url: null,
    url: null,
    host_port: 19530,
    compose: {
      name: 'milvus',
      services: ['standalone'],
      container_count: 1,
      running_count: 1,
      config_files: [],
      containers: [
        {
          id: 'c-milvus',
          name: 'milvus-standalone',
          compose_service: 'standalone',
          image: 'milvusdb/milvus:latest',
          status: 'running',
          ports: [
            { container: '19530/tcp', host_port: 19530 },
            { container: '9091/tcp', host_port: 9091 },
          ],
        },
      ],
    },
  })
  assert.equal(primaryWebPort(milvus), null)
  assert.equal(lanUrlForInstance(milvus, '192.168.1.10'), null)
  assert.equal(launchUrlForInstance(milvus, '192.168.1.10'), null)
  assert.equal(portSummaryForInstance(milvus), 'gRPC 19530')
})

test('rejects invalid non-http(s) access_url values and avoids duplicate LAN url matching domain', async () => {
  const { domainUrlForInstance, lanUrlForInstance, launchUrlForInstance } = await runtimeModule

  const badAccess = makeInstance({
    id: 99,
    name: 'BadUrl',
    compose_project: 'bad',
    access_url: 'ftp://bad.example.com',
    host_port: 8080,
  })
  assert.equal(domainUrlForInstance(badAccess), null)
  assert.equal(launchUrlForInstance(badAccess, '192.168.1.10'), 'http://192.168.1.10:8080')

  const duplicatedUrl = makeInstance({
    id: 100,
    name: 'Dup',
    compose_project: 'dup',
    access_url: 'https://dup.example.com',
    url: 'https://dup.example.com/',
    host_port: 9443,
  })
  assert.equal(lanUrlForInstance(duplicatedUrl, '192.168.1.10'), 'https://192.168.1.10:9443')
})

test('rejects unsafe non-http(s) instance.url in lanUrlForInstance and normalizes case-different duplicate url', async () => {
  const { lanUrlForInstance } = await runtimeModule

  const unsafeLan = makeInstance({
    id: 102,
    name: 'UnsafeLan',
    compose_project: 'unsafe-lan',
    access_url: 'https://safe.example.com',
    url: 'javascript:alert(1)',
    host_port: 8080,
  })
  assert.equal(lanUrlForInstance(unsafeLan, '192.168.1.10'), 'http://192.168.1.10:8080')

  const unsafeLanNoPort = makeInstance({
    id: 103,
    name: 'UnsafeLanNoPort',
    compose_project: 'unsafe-lan-noport',
    access_url: null,
    url: 'ftp://files.example.com',
    host_port: null,
  })
  assert.equal(lanUrlForInstance(unsafeLanNoPort, '192.168.1.10'), null)

  const caseDifferentDup = makeInstance({
    id: 104,
    name: 'CaseDup',
    compose_project: 'case-dup',
    access_url: 'https://dup.example.com',
    url: 'HTTPS://DUP.EXAMPLE.COM/',
    host_port: 8443,
  })
  assert.equal(lanUrlForInstance(caseDifferentDup, '192.168.1.10'), 'https://192.168.1.10:8443')
})
