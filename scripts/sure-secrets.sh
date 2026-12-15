#!/usr/bin/env bash
# Create every secret the Sure finance app needs, and print each Bitwarden name next to its value.
#
# RUN THIS YOURSELF, in your own terminal. Do not run it through an AI agent:
# the values must go straight into Bitwarden Secrets Manager without passing
# through chat, logs or Git.
#
# Creates:
#   bucket sure-storage   key sure-storage-rw  (read+write)  -> Sure file uploads (Active Storage)
#   bucket cnpg-sure      key cnpg-sure-rw     (read+write)  -> CNPG Barman Cloud backups of sure-postgres
#                         key cnpg-sure-ro     (read only)   -> restore drills
#   6 random values (openssl) for Rails, Active Record encryption, MCP and Dragonfly
#   and prints the steps for the two values that come from Pocket ID.
#
# Usage:
#   scripts/sure-secrets.sh             # create what is missing, print new secrets once
#   scripts/sure-secrets.sh --dry-run   # show what would be created, change nothing
#
# Garage part is idempotent: existing buckets and keys are left alone, never re-printed.
# The random values are NOT idempotent (the script can't see Bitwarden): every
# non-dry run prints fresh ones. Paste them only on the first run. If the
# Bitwarden entries already exist, ignore the printed values. Re-pasting new ones
# after Sure is running breaks it (the Active Record keys and salt decrypt stored
# data: lose or change them and encrypted fields are unreadable; back them up).
set -Eeuo pipefail


export KUBECONFIG="${KUBECONFIG:-$HOME/kubeconfig}"
DRY_RUN=0
for a in "$@"; do
  case "$a" in
    --dry-run) DRY_RUN=1 ;;
    -h|--help) sed -n '2,24p' "$0"; exit 0 ;;
    *) echo "unknown argument: $a" >&2; exit 2 ;;
  esac
done

command -v openssl >/dev/null || { echo "openssl not found" >&2; exit 1; }

g() { kubectl -n garage exec garage-0 -c garage -- /garage "$@" 2> >(grep -v 'INFO garage_net' >&2); }
exists_bucket() { g bucket info "$1" >/dev/null 2>&1; }
exists_key() { g key info "$1" >/dev/null 2>&1; }

declare -a PRINTED=()

ensure_bucket() {
  local bucket=$1
  if exists_bucket "$bucket"; then echo "  bucket ${bucket}: exists, skipped"
  elif [ $DRY_RUN = 1 ]; then echo "  bucket ${bucket}: WOULD CREATE"
  else g bucket create "$bucket" >/dev/null && echo "  bucket ${bucket}: created"; fi
}

# ensure_key <bucket> <key> <rw|ro> <bitwarden-id-name> <bitwarden-secret-name>
ensure_key() {
  local bucket=$1 key=$2 kind=$3 bw_id=$4 bw_sec=$5
  if exists_key "$key"; then echo "  key ${key}: exists, skipped (secret not shown again)"; return; fi
  if [ $DRY_RUN = 1 ]; then echo "  key ${key}: WOULD CREATE  (Bitwarden ${bw_id}, ${bw_sec})"; return; fi
  local out id sec perm
  out=$(g key create "$key")
  id=$(awk -F': *' '$1=="Key ID"{print $2}' <<<"$out" | tr -d '[:space:]')
  sec=$(awk -F': *' '$1=="Secret key"{print $2}' <<<"$out" | tr -d '[:space:]')
  if [ "$kind" = rw ]; then
    g bucket allow --read --write "$bucket" --key "$key" >/dev/null; perm="read+write"
  else
    g bucket allow --read "$bucket" --key "$key" >/dev/null; perm="read only"
  fi
  echo "  key ${key}: created (${perm} on ${bucket} only)"
  echo "      Bitwarden ${bw_id}  =  ${id}"
  echo "      Bitwarden ${bw_sec}  =  ${sec}"
  PRINTED+=("$bw_id" "$bw_sec")
}

show_perms() {
  local bucket=$1
  if [ $DRY_RUN = 0 ] && exists_bucket "$bucket"; then
    echo "  permissions on ${bucket}:"
    g bucket info "$bucket" | sed -n '/KEYS FOR THIS BUCKET/,$p' | tail -n +3 | sed -E 's/^/    /; s/GK([0-9a-f]{6})[0-9a-f]+/GK\1.../'
  fi
}

# gen <bitwarden-name> <openssl rand args...> <purpose>
gen() {
  local name=$1 purpose=$2; shift 2
  if [ $DRY_RUN = 1 ]; then echo "  ${name}: WOULD GENERATE  (openssl rand $*)  ${purpose}"; return; fi
  echo "  Bitwarden ${name}  =  $(openssl rand "$@")"
  echo "      (${purpose})"
  PRINTED+=("$name")
}

echo
echo "=================================================================="
echo " Sure file uploads  ->  bucket sure-storage"
echo "=================================================================="
ensure_bucket sure-storage
ensure_key sure-storage sure-storage-rw rw sure-storage-access-key sure-storage-secret-key
show_perms sure-storage

echo
echo "=================================================================="
echo " sure/sure-postgres CNPG backups  ->  bucket cnpg-sure"
echo "=================================================================="
ensure_bucket cnpg-sure
ensure_key cnpg-sure cnpg-sure-rw rw sure-cnpg-s3-access-key sure-cnpg-s3-secret-key
ensure_key cnpg-sure cnpg-sure-ro ro sure-cnpg-s3-ro-access-key sure-cnpg-s3-ro-secret-key
show_perms cnpg-sure

echo
echo "=================================================================="
echo " Generated values (first run only, see header)"
echo "=================================================================="
# Hex throughout: values land in env vars and, for Dragonfly, inside a redis:// URL.
gen sure-secret-key-base        "Rails SECRET_KEY_BASE (signs sessions)" -hex 64
gen sure-ar-primary-key         "Active Record encryption primary key (back this one up)" -hex 32
gen sure-ar-deterministic-key   "Active Record encryption deterministic key (back this one up)" -hex 32
gen sure-ar-derivation-salt     "Active Record encryption key derivation salt (back this one up)" -hex 64
gen sure-mcp-api-token          "MCP bearer token; Ledger's config uses the same value" -hex 32
gen sure-dragonfly-password     "Dragonfly (Redis) password" -hex 32

echo
echo "=================================================================="
echo " By hand: Pocket ID client  ->  sure-oidc-client-id, sure-oidc-client-secret"
echo "=================================================================="
cat <<'TXT'
  https://auth.endsys.cloud -> Administration -> OIDC Clients -> Add OIDC Client:
    Name:           Sure
    Callback URL:   https://money.endsys.cloud/auth/openid_connect/callback
    Public client:  off   (Sure keeps a client secret)
    PKCE:           on    (Sure sends PKCE)
    Allowed groups: your own group only
  Save, then copy into Bitwarden:
    Client ID      ->  sure-oidc-client-id
    Client secret  ->  sure-oidc-client-secret   (shown once)
TXT

echo
if [ $DRY_RUN = 1 ]; then
  echo "Dry run: nothing created, no secrets printed."
else
  echo "Copy the ${#PRINTED[@]} values above, plus the two Pocket ID values, into Bitwarden Secrets Manager"
  echo "(endsys-gitops project), using exactly the names shown."
  echo "Then clear your terminal scrollback (e.g. 'clear && printf \"\\e[3J\"')."
fi
