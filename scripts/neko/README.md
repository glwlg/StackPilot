# Neko Master HTTP/2 compatibility

Zoraxy can forward an empty HTTP/2 POST as an empty chunked HTTP/1.1 request.
The Neko backend rejects that request before it reaches the backend-management
handler. `fix_empty_chunked_requests.cjs` installs a Fastify parser scoped to
that handler group: it accepts only an empty request without a content type and
keeps returning HTTP 415 for unsupported media types or nonempty untyped bodies.

The deployed Compose service mounts the script read-only and runs it before
Neko starts. The patch is applied again when the container is recreated, and
does not change the upstream image. If a future Neko image changes the
backend controller format or already registers a wildcard parser, startup
stops with an explicit error so the compatibility change can be reviewed.

Run the local patch tests with:

```sh
node --test tests/test_neko_http2_patch.cjs
```
