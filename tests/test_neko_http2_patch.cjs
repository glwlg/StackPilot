'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const { patchSource } = require('../scripts/neko/fix_empty_chunked_requests.cjs');

test('patches the backend controller once', () => {
    const original = 'const backendController = async (fastify) => {\n    return fastify;\n};';
    const patched = patchSource(original);
    assert.match(patched, /STACKPILOT_NEKO_EMPTY_CHUNKED_REQUESTS_V1/);
    assert.match(patched, /addContentTypeParser\('\*'/);
    assert.equal(patchSource(patched), patched);
});

test('rejects an unexpected controller or an existing wildcard parser', () => {
    assert.throws(() => patchSource('export default controller;'), /format changed/);
    assert.throws(
        () => patchSource("const backendController = async (fastify) => {\nfastify.addContentTypeParser('*', parser);\n};"),
        /already defines/,
    );
});
