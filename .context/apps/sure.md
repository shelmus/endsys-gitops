# Sure

Sure is internal-only at `https://money.endsys.cloud` (LAN, and NetBird once the internal route and DNS are available there). The internal Gateway routes MCP through Pipelock and everything else to Sure web. The in-app chat is disabled (`ASSISTANT_TYPE=mcp_only`); Sidekiq can still use local Ollama for background categorization. Sure uses CNPG for PostgreSQL, authenticated Dragonfly for Sidekiq and cache, and Garage `sure-storage` for uploads.

## Finance boundary

Two agents use Sure MCP, each with its own credentials: Ledger (legacy env token) and Mimir (its own OAuth client; Sean's choice, 2026-12-15). Pipelock's tool policy applies to both alike. Neither copies raw transactions, balances or account numbers into notes, memory or skills. Mimir never reads Sure logs, execs into its pods, queries its database or opens its backups; for health it uses `/up` via Gatus, aggregate Prometheus metrics and Kubernetes object status. Do not paste financial content or credentials in tooling output or chat.

The Gateway routes MCP through Pipelock; a pod that can access the web Service directly is not protected by the HTTPRoute. Do not expose the web Service through any other route. Sure validates the bearer token upstream; Pipelock passes it through rather than consuming it as a listener token. Keep preview features off and restrict the Pocket ID client to Sean's group.

## MCP upgrade gate

On every Sure chart **or** image bump, diff the [documented MCP tool list](https://docs.sure.am/development/mcp) and have Ledger compare the new release's `tools/list` with the previous reviewed inventory. Update the anchored denylist in `helmrelease.yaml` before upgrading if any permanent-delete tool was added or renamed (as of 2026-12-15 Sean allows MCP writes; only `delete_transaction` and `delete_category` are blocked). Session binding blocks unknown tools within a session; it is not a release-wide allowlist. After rollout Ledger verifies a read and an allowed tidy-up write, and verifies that the blocked deletes are refused without sharing finance data.

## Before merge and first login

- `MCP_USER_EMAIL` is `sean@endsys.cloud`, Sean's Sure login. Register a Pocket ID client "Sure", restricted to Sean's group, PKCE on (Sure sends it), with callback `https://money.endsys.cloud/auth/openid_connect/callback` (the legacy **env-based** provider named `openid_connect`; database-backed providers use their own provider ID in this path). Pocket ID generates the client ID, so it lives in Bitwarden (`sure-oidc-client-id`) rather than Git.
- Run `scripts/sure-secrets.sh` outside the agent. It creates Garage bucket `sure-storage` with its own read/write key and `cnpg-sure` with read/write and read-only keys, generates the random values, and prints each value next to its Bitwarden name. Put them in the `endsys-gitops` Bitwarden Secrets Manager project under these exact names:

| Purpose | Entries |
|---------|---------|
| Rails session signing | `sure-secret-key-base` |
| Active Record encryption | `sure-ar-primary-key`, `sure-ar-deterministic-key`, `sure-ar-derivation-salt` |
| Ledger bearer token | `sure-mcp-api-token` |
| Pocket ID | `sure-oidc-client-id`, `sure-oidc-client-secret` |
| Garage uploads | `sure-storage-access-key`, `sure-storage-secret-key` |
| Dragonfly (generate a hex password) | `sure-dragonfly-password` |
| Barman Cloud archiving | `sure-cnpg-s3-access-key`, `sure-cnpg-s3-secret-key` |
| Barman Cloud restore drill | `sure-cnpg-s3-ro-access-key`, `sure-cnpg-s3-ro-secret-key` |

- The first account becomes admin. Create it promptly on the private route, verify OIDC, and switch onboarding to closed after first login. Sean connects SimpleFIN and sets up Ledger separately.

## Monitoring and recovery

Gatus checks `/up`; Sure does not serve Prometheus metrics. Prometheus scrapes Pipelock and the Sidekiq exporter and alerts on default-queue latency and dead-set growth. The shared CNPG PodMonitor and backup rules cover WAL, base backups and the never-backed-up case. Pipelock runs with 128Mi requested and a 384Mi limit, not the chart's 128Mi limit: it buffers and scans whole MCP responses, and bulk categorization work OOM-killed it 31 times in two days (2026-12-15 to 12-17). Watch "Closest to memory limit" on the Kubernetes Resources dashboard.

CNPG archives WAL to `cnpg-sure` and schedules its daily base backup for 03:15 UTC. Velero runs at 02:25 UTC for the namespace, including Secrets; both stores must be treated as sensitive. Velero copies are not a substitute for point-in-time PostgreSQL recovery. Velero does not copy the application uploads in `sure-storage`. Sean owns the first backup and restore drill under the [CNPG backup standard](../database/cnpg-backup-standard.md); neither was verified against a live cluster by this change.

Browser downloads go through Rails: `storage-proxy.yaml` mounts an initializer that sets `config.active_storage.resolve_model_to_route = :rails_storage_proxy` in the web and worker pods. Without it, Rails redirects the browser to `garage.garage.svc`, which resolves only inside the cluster. Verified against the `2026.12.9` image (`ActiveStorage.resolve_model_to_route` reports `rails_storage_proxy` with the file mounted, `rails_storage_redirect` without). Garage stays private. Before relying on statements, Sean checks upload and download once with a non-sensitive sample file.
