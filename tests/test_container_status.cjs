const assert = require('node:assert/strict')
const { test } = require('node:test')

const statusModule = import('../frontend/src/components/docker/containerStatus.ts')

test('stopped containers remain neutral even when their old health check failed', async () => {
  const { containerBadgeStatus, containerNeedsAttention, containerStatusLabel } = await statusModule
  const stopped = { status: 'exited', health: 'unhealthy' }
  assert.equal(containerNeedsAttention(stopped), false)
  assert.equal(containerBadgeStatus(stopped), 'muted')
  assert.equal(containerStatusLabel(stopped), '已退出')
})

test('running unhealthy containers and their Compose projects remain visible as problems', async () => {
  const { containerNeedsAttention, projectNeedsAttention, projectBadgeStatus, projectStatusLabel } = await statusModule
  const unhealthy = { status: 'running', health: 'unhealthy' }
  const stopped = { status: 'exited', health: null }
  assert.equal(containerNeedsAttention(unhealthy), true)
  assert.equal(projectNeedsAttention({ container_count: 2, running_count: 1, containers: [unhealthy, stopped] }), true)
  const stoppedProject = { container_count: 1, running_count: 0, containers: [stopped] }
  assert.equal(projectNeedsAttention(stoppedProject), false)
  assert.equal(projectBadgeStatus(stoppedProject), 'muted')
  assert.equal(projectStatusLabel(stoppedProject), '0 / 1 运行')
})

test('deleting active and paused containers requires force', async () => {
  const { containerDeleteNeedsForce } = await statusModule
  for (const state of ['running', 'paused', 'restarting']) {
    assert.equal(containerDeleteNeedsForce({ status: state }), true)
  }
  for (const state of ['exited', 'created', 'dead']) {
    assert.equal(containerDeleteNeedsForce({ status: state }), false)
  }
})
