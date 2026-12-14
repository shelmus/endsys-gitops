# 2026-12-13 — GitOps Cleanup (n8n, AMD GPU device plugin, docs, live leftovers)

Branch: `mimir/gitops-cleanup-n8n-gpu`

## Summary
- Removed `n8n` completely from the repo (`kubernetes/apps/n8n/**`, apps kustomization, Velero `n8n-daily` schedule, Gatus check, `prometheusrule-apps.yaml` namespace regex, `n8n` OCI Helm repo, `.renovaterc.json5` pin).
- Removed the unused AMD GPU device plugin (`kubernetes/apps/kube-system/gpu-device-plugin/**`, `kube-system` kustomization, `rocm-k8s-plugin` and `rocm-operator` Helm repos).
- Refreshed `README.md`, `.context/architecture/overview.md`, and `.context/debt.md` (closed PriceBuddy and n8n items; added missing active apps to README catalog).

## Read-Only Pre-Removal Measurements (2026-12-13)
- **n8n storage:** Uses SQLite on a single bound Longhorn PVC `n8n` (20 GiB requested, **10,035,200 bytes** used per `kubelet_volume_stats_used_bytes{namespace="n8n"}`). PV reclaim policy is **`Delete`**. No CNPG PostgreSQL cluster or database is declared for n8n.
- **n8n Velero backup:** Latest successful `n8n-daily` backup timestamp: `1797127462` (Prometheus `velero_backup_last_successful_timestamp`).
- **AMD GPU usage:** 0 pods across all namespaces request or limit `amd.com/gpu`.
- **Live-only empty namespaces (all verified 0 non-default objects):**
  `minio`, `minio-operator`, `rook-ceph`, `seaweedfs`, `volsync-system`, `ollama`, `openwebui`, `rocm-operator`, `observability`, `pricebuddy`.
- **Live-only VolSync CRDs:**
  `replicationdestinations.volsync.backube`, `replicationsources.volsync.backube`.

## Post-Merge Red-Tier Commands for Sean (manual, after PR merges & Flux reconciles)

1. Delete the 10 empty leftover namespaces (plus `n8n` if Flux leaves the namespace behind):
```bash
kubectl --kubeconfig ~/kubeconfig delete ns \
  minio minio-operator rook-ceph seaweedfs volsync-system \
  ollama openwebui rocm-operator observability pricebuddy n8n
```
Verify:
```bash
kubectl --kubeconfig ~/kubeconfig get ns | grep -E 'minio|rook-ceph|seaweedfs|volsync|ollama|openwebui|rocm|observability|pricebuddy|n8n' || echo "all gone"
```

2. Delete the 2 leftover VolSync CRDs:
```bash
kubectl --kubeconfig ~/kubeconfig delete crd \
  replicationdestinations.volsync.backube \
  replicationsources.volsync.backube
```
Verify:
```bash
kubectl --kubeconfig ~/kubeconfig get crd | grep -i volsync || echo "all gone"
```

3. Remove the stale AMD GPU labels from `kube3` (leave `extensions.talos.dev/amd*` alone — those are managed by Talos):
```bash
kubectl --kubeconfig ~/kubeconfig label node kube3 \
  amd.com/gpu.cu-count- amd.com/gpu.cu-count.2- amd.com/gpu.cu-count.60- \
  amd.com/gpu.device-id- amd.com/gpu.device-id.164e- amd.com/gpu.device-id.73bf- \
  amd.com/gpu.family- amd.com/gpu.family.GC_10_3_6- amd.com/gpu.family.NV- \
  amd.com/gpu.simd-count- amd.com/gpu.simd-count.120- amd.com/gpu.simd-count.4- \
  amd.com/gpu.vram- amd.com/gpu.vram.15G- amd.com/gpu.vram.16G- \
  beta.amd.com/gpu.cu-count- beta.amd.com/gpu.cu-count.2- beta.amd.com/gpu.cu-count.60- \
  beta.amd.com/gpu.device-id- beta.amd.com/gpu.device-id.164e- beta.amd.com/gpu.device-id.73bf- \
  beta.amd.com/gpu.family- beta.amd.com/gpu.family.GC_10_3_6- beta.amd.com/gpu.family.NV- \
  beta.amd.com/gpu.simd-count- beta.amd.com/gpu.simd-count.120- beta.amd.com/gpu.simd-count.4- \
  beta.amd.com/gpu.vram- beta.amd.com/gpu.vram.15G- beta.amd.com/gpu.vram.16G-
```
Verify:
```bash
kubectl --kubeconfig ~/kubeconfig get node kube3 -o json | jq -r '.metadata.labels | keys[] | select(test("amd\\.com/gpu"; "i"))' || echo "clean"
```
