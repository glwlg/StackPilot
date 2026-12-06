'use strict';

const fs = require('node:fs');

const CONTROLLER = '/app/apps/collector/dist/modules/backend/backend.controller.js';
const ANCHOR = 'const backendController = async (fastify) => {';
const MARKER = 'STACKPILOT_NEKO_EMPTY_CHUNKED_REQUESTS_V1';
const PATCH = `
    // ${MARKER}: HTTP/2 proxies can forward an empty request as chunked.
    fastify.addContentTypeParser('*', { parseAs: 'buffer' }, (request, body, done) => {
        if (request.headers['content-type'] === undefined && body.length === 0) {
            return done(null, undefined);
        }
        const error = new Error('Unsupported Media Type');
        error.statusCode = 415;
        error.code = 'FST_ERR_CTP_INVALID_MEDIA_TYPE';
        return done(error);
    });
`;

function patchSource(source) {
    if (source.includes(MARKER)) return source;
    if (source.split(ANCHOR).length !== 2) {
        throw new Error('Neko backend controller format changed; cannot apply HTTP/2 compatibility fix');
    }
    if (/\.addContentTypeParser\s*\(\s*['"]\*['"]/.test(source)) {
        throw new Error('Neko backend controller already defines a wildcard content-type parser');
    }
    return source.replace(ANCHOR, ANCHOR + PATCH);
}

if (require.main === module) {
    const source = fs.readFileSync(CONTROLLER, 'utf8');
    const patched = patchSource(source);
    if (patched !== source) fs.writeFileSync(CONTROLLER, patched);
    console.log('Neko backend empty chunked request handling is ready');
}

module.exports = { patchSource };
