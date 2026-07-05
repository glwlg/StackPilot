import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'

const dockerfile = fs.readFileSync(path.resolve('Dockerfile'), 'utf8')
const compose = fs.readFileSync(path.resolve('docker-compose.yml'), 'utf8')

assert.match(dockerfile, /FROM\s+python:3\.12-slim/)
assert.match(dockerfile, /apt-get\s+install\s+-y\s+--no-install-recommends[\s\S]*\bca-certificates\b[\s\S]*\bcurl\b[\s\S]*\bsystemd\b/)
assert.match(dockerfile, /install\s+-m\s+0755\s+-d\s+\/usr\/libexec\/docker\/cli-plugins/)
assert.doesNotMatch(dockerfile, /download\.docker\.com/)
assert.doesNotMatch(dockerfile, /\/etc\/apt\/keyrings\/docker\.asc/)
assert.doesNotMatch(dockerfile, /\/etc\/apt\/sources\.list\.d\/docker\.list/)
assert.doesNotMatch(dockerfile, /\bdocker-ce-cli\b/)
assert.doesNotMatch(dockerfile, /\bdocker-compose-plugin\b/)
assert.doesNotMatch(dockerfile, /apt-get\s+install[\s\S]*\bdocker-ce\b/)
assert.doesNotMatch(dockerfile, /apt-get\s+install[\s\S]*\bcontainerd\.io\b/)
assert.match(dockerfile, /rm\s+-rf\s+\/var\/lib\/apt\/lists\/\*/)

assert.match(compose, /-\s+\/usr\/bin\/docker:\/usr\/bin\/docker:ro/)
assert.match(compose, /-\s+\/usr\/libexec\/docker\/cli-plugins\/docker-compose:\/usr\/libexec\/docker\/cli-plugins\/docker-compose:ro/)

console.log('Runtime Docker CLI and Compose plugin are provided by read-only host mounts')
