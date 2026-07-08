# Multi-Server Foundation Migration

This note covers existing deployments moving from the single-server data model to the multi-server foundation. The application keeps SQLite upgrades non-destructive at startup; PostgreSQL deployments should run the same changes through the normal migration channel before deploying the new build.

## Schema Additions

Create these tables if they do not already exist:

- `server_credentials`: one SSH credential record per server. Private keys are stored through `CredentialService` encryption and must not be copied from any legacy global key path.
- `server_capabilities`: per-server capability state such as `ssh`, `files`, `metrics`, `docker`, and `network_service`.
- `server_network_profiles`: network-service detail state split away from the server asset record.
- `ops_batches`: batch operation header with `target_scope`, risk level, confirmation state, and execution plan.
- `ops_batch_targets`: per-target execution result for an operation batch.

Add this nullable column if missing:

```sql
ALTER TABLE ops_tasks ADD COLUMN batch_id INTEGER NULL REFERENCES ops_batches(id);
```

SQLite startup uses `Base.metadata.create_all` plus guarded `ALTER TABLE` statements. Existing tables and rows are not dropped, truncated, or rewritten.

## PostgreSQL Order

1. Create new tables with `IF NOT EXISTS`.
2. Add `ops_tasks.batch_id` only when absent.
3. Backfill `server_network_profiles` from existing `servers` columns with `ON CONFLICT (server_id) DO NOTHING`.
4. Seed default capabilities from current server state without marking unimplemented remote capabilities as available.
5. Verify the app can read `servers`, `server_capabilities`, `server_network_profiles`, `ops_batches`, and `ops_batch_targets`.

Example backfill:

```sql
INSERT INTO server_network_profiles (
  server_id,
  sing_box_status,
  sing_box_version,
  nginx_status,
  nginx_version,
  certificate_days,
  public_endpoint,
  subscription_url,
  subscription_domain,
  subscription_scheme,
  expected_node_host,
  sni,
  rathole_endpoint,
  tunnel_mode,
  detected_config,
  updated_at
)
SELECT
  id,
  COALESCE(sing_box_status, 'unknown'),
  sing_box_version,
  COALESCE(nginx_status, 'unknown'),
  nginx_version,
  certificate_days,
  public_endpoint,
  subscription_url,
  subscription_domain,
  subscription_scheme,
  expected_node_host,
  sni,
  rathole_endpoint,
  tunnel_mode,
  '{}'::jsonb,
  COALESCE(updated_at, CURRENT_TIMESTAMP)
FROM servers
ON CONFLICT (server_id) DO NOTHING;
```

## Idempotency Rules

- Re-running the migration must be safe. Use `IF NOT EXISTS`, `ADD COLUMN IF NOT EXISTS`, or catalog checks.
- Capability seeding should upsert by `(server_id, key)` and preserve a newer probe result.
- Network profile backfill must not overwrite a profile already created by the application.
- Existing `ops_tasks` rows keep `batch_id = NULL`.
- No migration should infer a missing target as localhost or `server_id = 1`.

## Compatibility Checks

After migration, run:

```powershell
uv run --extra dev python -m pytest -q
```

For SQLite deployments, also start the app once against a copy of the existing database and confirm `_ensure_sqlite_schema` completes without destructive changes.
