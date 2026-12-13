#!/usr/bin/env bash

# ======================================================
# 🔄 CHECKPOINT — Mirror Refresh
# ======================================================
# Asks the mirror sync repo for a fresh copy and waits for it

set -eo pipefail

ROOT_DIR="${ROOT_DIR:-$GITHUB_WORKSPACE}"
source "${ROOT_DIR}/functions.sh"

MIRROR_SYNC_REPO="${MIRROR_SYNC_REPO:-${GITHUB_REPOSITORY_OWNER}/echo}"
MIRROR_SYNC_WORKFLOW="${MIRROR_SYNC_WORKFLOW:-sync.yml}"
MIRROR_SYNC_TIMEOUT="${MIRROR_SYNC_TIMEOUT:-900}"
API="https://api.github.com/repos/${MIRROR_SYNC_REPO}/actions/workflows/${MIRROR_SYNC_WORKFLOW}"

api() {
    curl -fsS -H "Authorization: Bearer ${MIRROR_TOKEN}" -H "Accept: application/vnd.github+json" "$@"
}

[ -n "${MIRROR_TOKEN:-}" ] || { warn "mirror refresh: no token — using the mirrors as they are"; exit 0; }

since="$(date -u -d '-30 seconds' +%Y-%m-%dT%H:%M:%SZ)"
if ! api -X POST "${API}/dispatches" -d '{"ref":"main"}' > /dev/null; then
    warn "mirror refresh: couldn't start ${MIRROR_SYNC_REPO} — using the mirrors as they are"
    exit 0
fi

run_id=""
for _ in $(seq 1 24); do
    sleep 5
    run_id="$(api "${API}/runs?event=workflow_dispatch&created=%3E%3D${since}&per_page=1" 2>/dev/null | jq -r '.workflow_runs[0].id // empty' || true)"
    [ -z "$run_id" ] || break
done
[ -n "$run_id" ] || { warn "mirror refresh: sync run not found — using the mirrors as they are"; exit 0; }

log "mirror refresh: waiting for ${MIRROR_SYNC_REPO} run ${run_id}"
deadline=$(( $(date +%s) + MIRROR_SYNC_TIMEOUT ))
while [ "$(date +%s)" -lt "$deadline" ]; do
    state="$(api "https://api.github.com/repos/${MIRROR_SYNC_REPO}/actions/runs/${run_id}" 2>/dev/null | jq -r '[.status, .conclusion // ""] | join(" ")' || true)"
    case "$state" in
        "completed success")
            log "mirror refresh: done ✅"
            exit 0
            ;;
        completed*)
            warn "mirror refresh: sync finished as '${state#completed }' — using the mirrors as they are"
            exit 0
            ;;
    esac
    sleep 10
done
warn "mirror refresh: timed out after ${MIRROR_SYNC_TIMEOUT}s — using the mirrors as they are"
