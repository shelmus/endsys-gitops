# Technical Debt Registry

Known technical debt and areas requiring attention.

## High Priority

### 2. ~~Pricebuddy Using `latest` Image Tag~~ — Resolved

**Status**: Resolved — PriceBuddy was removed from the cluster in 2026-11 (no manifests in repo; empty `pricebuddy` namespace remains live-only pending manual deletion). Pelican was also retired in 2026-11-30 and replaced by Calagopus.

---

## Medium Priority

### 3. Single-Instance CNPG Clusters

**Location**: All CNPG Cluster CRs

**Issue**: All database clusters use `instances: 1`

**Risk**:
- No high availability
- Downtime during maintenance
- Single point of failure

**Recommended Fix**: Increase to 2-3 instances for production workloads.

---

### 4. Limited Velero Backup Schedules — Resolved

**Status**: Partial. The earlier schedules covered n8n, immich, gatus, obsidian-livesync and pocket-id. coder, hindsight and larder were added on 2026-09-28.

**Resolved 2026-11-30**: the one remaining gap, `taxsale-monitor`, was removed from the cluster.

---

### 13. CNPG Clusters Without WAL Archiving — In Progress

**Location**: 6 of 9 CNPG `Cluster` CRs (coder, hindsight, immich, matrix-mas, matrix-synapse, romm). larder was the pilot (#372, drilled 2026-09-29) and was removed on 2026-11-30. forgejo and netbird were created with backups from day one (2026-10-06); neither has a recorded restore drill. Live status: `scripts/cnpg-backup-scaffold.py --audit`.

**Issue**: No `spec.plugins`, no `ScheduledBackup`, and no WAL archiving. Velero copies `pgdata` while Postgres is live.

**Risk**: No point-in-time recovery. A restore depends on an inconsistent daily file copy.

**Fix**: apply the [CNPG Backup Standard](database/cnpg-backup-standard.md) to each remaining cluster, one per change, with a restore drill each. New clusters must meet the standard from day one.

---

### 14. Garage Metadata Not Protected

**Location**: `kubernetes/apps/garage/garage/app/helmrelease.yaml`

**Issue**: Garage's LMDB metadata is on the Longhorn PVC `meta-garage-0`, and `metadataAutoSnapshotInterval` is unset.

**Risk**: If the cluster or Longhorn is lost, the Velero data on NFS can't be read.

**Recommended Fix**: Enable `metadata_auto_snapshot_interval`, with `metadata_snapshots_dir` on an NFS volume on Lyris.

---

### 16. ~~PriceBuddy MySQL Hook Does Not Hold the Lock~~ — Resolved

**Status**: Resolved — PriceBuddy was removed from the cluster in 2026-11.

---

### 5. Manual PV Provisioning for Immich

**Location**: `kubernetes/apps/immich/immich/app/library-pv.yaml`

**Issue**: Immich library uses manually provisioned PV with `storageClassName: ""`.

**Risk**:
- No dynamic provisioning
- Manual intervention required for scaling
- PV deletion requires manual cleanup

**Recommended Fix**: Consider using CSI-provisioned storage or document manual process.

---

### 17. UniFi DHCP Pool Overlaps the Cilium LB-IPAM Pool (fix proposed: pool narrowed to .50–.79)

**Location**: `kubernetes/apps/kube-system/cilium/app/networks.yaml` (CiliumLoadBalancerIPPool) vs. UniFi LAN DHCP range

**Issue**: The LB-IPAM pool covers the whole `10.127.0.0/24`, and the UniFi DHCP pool (`.150–.254`) sits inside it. LB IPs are pinned by hand (`lbipam.cilium.io/ips`, Gateway `addresses`) to free addresses below `.150`, so nothing collides today.

**Risk**:
- A Service without a pinned IP could be handed a `.150+` address already leased to a LAN device; L2 announcements would then answer ARP for it.
- Checking "is this IP free" requires UniFi client/lease lookups (done for `.54`/`.55` on 2026-10-06 for NetBird).

**Recommended Fix**: Narrow the LB-IPAM pool to a block outside DHCP (e.g. `.40–.99`) once the existing pinned IPs are confirmed inside it. Candidate for the planned infrastructure remodel.

**Update 2026-11-20**: the pool is narrowed to `10.127.0.50`–`10.127.0.79` in this change (registry address plan). Pinned IPs in use, read from the cluster: `.50` k8s-gateway, `.51` internal, `.52` external, `.53` forgejo-ssh, `.54` netbird gateway, `.55` netbird-stun; all inside the block. Resolved once merged and Flux reconciles.

---

## Low Priority

### 6. ~~Velero SOPS Secret~~ — Resolved

**Status**: Resolved — `velero-s3-credentials` migrated to ExternalSecret/Bitwarden during the SeaweedFS→Garage migration.

---

### 7. ~~n8n HTTPRoute Commented Out~~ — Resolved

**Status**: Resolved 2026-12-13 — n8n retired and removed from the repository.

---

### 8. ~~Pricebuddy Init Container Workaround~~ — Resolved

**Status**: Resolved — PriceBuddy was removed from the cluster in 2026-11.

---

### 10. ~~VolSync Not Consistently Deployed~~ — Superseded

**Status**: Superseded by Velero. Its only user, otterwiki, was removed (2026-11-17). Remove the VolSync operator when convenient.

**Location**: No remaining consumers in this repo

**Issue**: VolSync backup only configured for otterwiki, not other stateful apps.

**Risk**:
- Immich library not replicated (relies on NFS)
- No consistent backup strategy across apps

**Recommended Fix**: Add VolSync ReplicationSource for all stateful PVCs.

---

### 12. Firecrawl: Upstream Chart Limitations

**Location**: `kubernetes/apps/firecrawl/firecrawl/app/helmrelease.yaml`

**Issues** (all deliberate trade-offs from the design spec at `docs/superpowers/specs/2026-05-22-firecrawl-deployment-design.md`):

| Item | Convention violated | Why accepted |
|---|---|---|
| Bundled `nuq-postgres` (custom Postgres image) | "Use CNPG Cluster CRs" | Chart has no toggle to disable; tightly coupled. NUQ holds transient queue state, not user data. |
| Bundled Redis (instead of Dragonfly) | "Prefer Dragonfly over Redis" | Chart has no `.enabled` toggle for Redis; always deploys. Cache is transient. |
| Bundled RabbitMQ | No precedent (no other RabbitMQ in repo) | No in-repo message broker; over-engineering for a single consumer. Queue state is transient. |
| Image tag references `latest` (pinned by SHA digest) | "Never use `latest` tags" | winkkgmbh publishes only `:latest` for `firecrawl-playwright`, `nuq-postgres`. Pinned by SHA digest so the deployment is still immutable. (Firecrawl `:0.2.0` exists but is the Helm chart artifact, not a container image.) |
| `nuq-postgres` persistence disabled (emptyDir) | (data loss on pod restart) | Chart mounts PVC directly at `/var/lib/postgresql/data`; initdb refuses to start with `lost+found` present, and the chart has no `PGDATA` env override. NUQ state is transient. |

**Recommended fix paths** (if Firecrawl becomes load-bearing):
- Fork the chart to add `extraEnv` support (would fix the PGDATA issue and enable using a CNPG cluster).
- Or migrate piece-by-piece off the bundled deps via `postRenderers` Kustomize patches.

---

### 11. SOPS Secrets Still Widely Used

**Location**: 11 files across the cluster

**Files**:
- `kubernetes/components/common/sops/cluster-secrets.sops.yaml` (intentional - cluster vars)
- `kubernetes/components/common/sops/sops-age.sops.yaml` (intentional - encryption key)
- `kubernetes/apps/flux-system/flux-instance/app/secret.sops.yaml`
- `kubernetes/apps/cert-manager/cert-manager/app/secret.sops.yaml`
- `kubernetes/apps/network/cloudflare-dns/app/secret.sops.yaml`
- `kubernetes/apps/network/cloudflare-tunnel/app/secret.sops.yaml`
- `kubernetes/apps/longhorn-system/longhorn-system/app/secret.sops.yaml`
- `kubernetes/apps/external-secrets/external-secrets/stores/secret.sops.yaml`

**Note**: Some SOPS usage is intentional (cluster-secrets for variable substitution).
Migration to External Secrets should focus on app-specific secrets, not cluster-wide vars.

---

## Tracking

| ID | Issue | Priority | Status |
|----|-------|----------|--------|
| TD-002 | Pricebuddy latest tag (Pelican resolved) | High | **Resolved** (app removed 2026-11) |
| TD-003 | Single-instance CNPG | Medium | Open |
| TD-004 | Limited Velero schedules | Medium | **Resolved** (taxsale-monitor removed 2026-11-30) |
| TD-005 | Manual Immich PV | Medium | Open |
| TD-006 | Velero SOPS secret | Low | **Resolved** |
| TD-007 | n8n HTTPRoute missing | Low | **Resolved** (n8n retired 2026-12-13) |
| TD-008 | Pricebuddy init workaround | Low | **Resolved** (app removed 2026-11) |
| TD-010 | VolSync not consistent | Medium | Superseded |
| TD-011 | SOPS still widely used | Low | Open |
| TD-012 | Firecrawl chart limitations (bundled deps, image tags, no Postgres persistence) | Low | Open |
| TD-013 | CNPG without WAL archiving | High | In progress (3/9) |
| TD-014 | Garage metadata unprotected | High | Open |
| TD-016 | PriceBuddy MySQL hook ineffective | Medium | **Resolved** (app removed 2026-11) |
