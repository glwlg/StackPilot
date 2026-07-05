import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'

const composePage = fs.readFileSync(path.resolve('src/pages/docker/ComposeProjectsPage.vue'), 'utf8')
const containersPage = fs.readFileSync(path.resolve('src/pages/docker/ContainersPage.vue'), 'utf8')

assert.match(composePage, /function containersRouteForProject/)
assert.match(composePage, /query:\s*\{\s*compose:\s*row\.name\s*\}/)
assert.match(composePage, /:to="containersRouteForProject\(row\)"/)
assert.match(composePage, /:to="containersRouteForProject\(selectedProject\)"/)
assert.match(composePage, /在容器管理中打开/)
assert.match(composePage, /compose-container-list/)
assert.match(composePage, /openComposeLogs\(selectedProject,\s*\{\s*container:\s*container\.id\s*\}\)/)
assert.match(composePage, /containerStatusLabel/)
assert.doesNotMatch(composePage, /function composeLogsRoute/)

assert.match(containersPage, /useRoute/)
assert.match(containersPage, /route\.query\.compose/)
assert.match(containersPage, /container\.compose_project === compose/)
assert.match(containersPage, /Compose：\{\{ composeFilter \}\}/)
assert.match(containersPage, /logsRouteForCurrentScope/)
assert.doesNotMatch(containersPage, /to="\/logs"/)

console.log('compose container navigation keeps project context before container management')
