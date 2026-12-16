#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🔭 CHECKPOINT — Scout
# ======================================================
# Resolves pinned vs candidate refs for the KSU fork and SuSFS

set -eo pipefail

ROOT_DIR="${ROOT_DIR:-$GITHUB_WORKSPACE}"
source "${ROOT_DIR}/functions.sh"
source "${ROOT_DIR}/kernel/ksu/checkpoint/mirrors.sh"

[ -n "${KERNEL_VERSION:-}" ] || error "scout: KERNEL_VERSION not set"
MANIFEST="${ROOT_DIR}/kernel/ksu/manifests/$(resolve_android_version)-${KERNEL_VERSION}.json"

if [ ! -f "$MANIFEST" ]; then
    warn "scout: no manifest yet for kernel ${KERNEL_VERSION} — treating as no pins/candidates yet"
    MANIFEST="$(mktemp)"
    echo '{}' > "$MANIFEST"
fi

sha_or_warn() {
    local label="$1" sha="$2"
    if [ -z "$sha" ]; then
        warn "scout: couldn't read latest ${label} from the mirror — using pinned ref"
    fi
    echo "$sha"
}

resolve_component() {
    local key="$1" prefix="$2" latest="$3"
    local pinned skip_list is_skipped ref candidate

    pinned=$(jq -r ".${key}.pin // \"\"" "$MANIFEST")
    skip_list=$(jq -c ".${key}.skip // []" "$MANIFEST")

    if [ "${RUN_MODE^^}" = "RELEASE" ]; then
        [ -n "$pinned" ] || error "scout: RUN_MODE=Release but no ${key} pin exists yet — run a Build first."
        ref="$pinned"; candidate="false"
        log "${prefix}: Release mode — pinned to ${ref:0:12} (no mirror check)"
    elif [ -z "$latest" ]; then
        ref="$pinned"; candidate="false"
        log "${prefix}: no candidate available — using pin ${pinned:0:12}"
    elif [ "$latest" = "$pinned" ]; then
        ref="$pinned"; candidate="false"
        log "${prefix}: up to date at ${pinned:0:12}"
    else
        is_skipped=$(echo "$skip_list" | jq --arg sha "$latest" 'any(. == $sha)')
        if [ "$is_skipped" = "true" ]; then
            if [ -n "$pinned" ]; then
                ref="$pinned"; candidate="false"
                warn "${prefix}: latest ${latest:0:12} is on the skip list — keeping pin ${pinned:0:12}"
            else
                ref="$latest"; candidate="true"
                warn "${prefix}: latest ${latest:0:12} is on the skip list and no pin exists — retrying it as a last-resort candidate to break the deadlock"
            fi
        else
            ref="$latest"; candidate="true"
            log "${prefix}: new candidate ${latest:0:12} (pin: ${pinned:-none}) — will verify this build"
        fi
    fi

    github_env "${prefix}_REF" "$ref"
    github_env "CANDIDATE_${prefix}" "$candidate"
}

track_commit() {
    local key="$1" prefix="$2" label="$3" branch="$4" latest
    latest="$(sha_or_warn "$label" "$(mirror_head_sha "$key" "$branch")")"
    resolve_component "$key" "$prefix" "$latest"
}

track_release() {
    local key="$1" prefix="$2" label="$3" source_key="$4" tag latest=""
    tag="$(mirror_latest_tag "$source_key")"
    if [ -n "$tag" ]; then
        latest="$(mirror_tag_sha "$source_key" "$tag")"
    fi
    latest="$(sha_or_warn "${label} release" "$latest")"
    resolve_component "$key" "$prefix" "$latest"
}

track_susfs() {
    local key="$1" prefix="$2" label="$3" branch_suffix="${4:-}" latest
    latest="$(sha_or_warn "$label" "$(mirror_head_sha "$key" "gki-$(resolve_android_version)-${KERNEL_VERSION}${branch_suffix}")")"
    resolve_component "$key" "$prefix" "$latest"
}

case "$KERNEL_VARIANT" in
    KSU)
        track_commit ksu KSU "KernelSU (official)" main
        if susfs_active; then
            track_susfs susfs_ksu SUSFS_KSU "SuSFS (KernelSU official pairing)"
        fi
        ;;
    KOWSU)
        track_commit kowsu KOWSU "KowSU (master)" master
        if susfs_active; then
            track_susfs susfs_kowsu SUSFS_KOWSU "SuSFS (KowSU pairing)"
        fi
        ;;
    KSUNEXT)
        track_commit ksunext KSUNEXT "KernelSU-Next (pershoot dev-susfs)" dev-susfs
        if susfs_active; then
            track_susfs susfs_ksunext SUSFS_KSUNEXT "SuSFS (KSU-Next pairing, pershoot)" -dev
        fi
        ;;
    SUKISU)
        if susfs_active; then
            track_commit sukisu_builtin SUKISU_BUILTIN "SukiSU-Nova (builtin)" builtin
            track_susfs susfs_sukisu SUSFS_SUKISU "SuSFS (SukiSU pairing)"
        else
            track_release sukisu SUKISU "SukiSU-Nova" sukisu_builtin
        fi
        ;;
    BAKASU)
        track_commit bakasu BAKASU "BakaSU" main
        if susfs_active; then
            track_susfs susfs_bakasu SUSFS_BAKASU "SuSFS (BakaSU pairing)"
        fi
        ;;
    FINASU)
        track_commit finasu FINASU "FinaSU (dev)" dev
        if susfs_active; then
            track_susfs susfs_finasu SUSFS_FINASU "SuSFS (FinaSU pairing)"
        fi
        ;;
    MIDORISU)
        track_commit midorisu MIDORISU "MidoriSU base (KowSU master)" master
        track_commit midorisu_kow MIDORISU_KOW "MidoriSU extras (kow)" kow
        if susfs_active; then
            track_susfs susfs_midorisu SUSFS_MIDORISU "SuSFS (MidoriSU pairing)"
        fi
        ;;
    VANILLA)
        log "scout: VANILLA — nothing to track"
        ;;
esac
