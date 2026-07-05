import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import vm from 'node:vm'
import ts from 'typescript'

const sourcePath = path.resolve('src/services/error-message.ts')
const source = fs.readFileSync(sourcePath, 'utf8')
const transpiled = ts.transpileModule(source, {
  compilerOptions: {
    module: ts.ModuleKind.CommonJS,
    target: ts.ScriptTarget.ES2022,
    strict: true,
  },
  fileName: sourcePath,
})

const sandbox = {
  exports: {},
  module: { exports: {} },
}
sandbox.exports = sandbox.module.exports
vm.runInNewContext(transpiled.outputText, sandbox, { filename: sourcePath })

const { extractResponseDetailMessage, formatApiError } = sandbox.module.exports

assert.equal(
  extractResponseDetailMessage({
    message: 'Request failed with status code 409',
    response: { data: { detail: { message: '部分镜像删除失败' } } },
  }),
  '部分镜像删除失败',
)
assert.notEqual(
  extractResponseDetailMessage({
    message: 'Request failed with status code 409',
    response: { data: { detail: { message: '部分镜像删除失败' } } },
  }),
  'Request failed with status code 409',
)
assert.equal(
  extractResponseDetailMessage({
    response: { data: { detail: { error: '确认操作失败' } } },
  }),
  '确认操作失败',
)
assert.equal(
  extractResponseDetailMessage({
    response: { data: { detail: { detail: '删除数据卷失败' } } },
  }),
  '删除数据卷失败',
)
assert.equal(
  extractResponseDetailMessage({
    response: { data: { detail: 'Docker 未能完成该操作' } },
  }),
  'Docker 未能完成该操作',
)
assert.equal(
  formatApiError({
    message: 'Request failed with status code 409',
    response: { data: { detail: { message: '部分镜像删除失败' } } },
  }),
  '部分镜像删除失败',
)
assert.notEqual(
  formatApiError({
    message: 'Request failed with status code 409',
    response: { data: { detail: { message: '部分镜像删除失败' } } },
  }),
  'Request failed with status code 409',
)

console.log('error detail message extraction verified')
