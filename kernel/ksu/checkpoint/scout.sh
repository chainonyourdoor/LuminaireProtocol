#!/usr/bin/env bash

# ======================================================
# 🔭 CHECKPOINT — Scout
# ======================================================
# Resolves pinned vs candidate refs for the KSU fork and SuSFS, holding back a fork commit the SuSFS enable patch does not fit yet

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

susfs_enable_fits() {
    local key="$1" ref="$2" susfs_ref_var="SUSFS_${1^^}_REF" susfs_ref work patch_file status=0
    susfs_ref="${!susfs_ref_var:-}"
    [ -n "$susfs_ref" ] || return 2
    work="$(mktemp -d)"
    patch_file="${ROOT_DIR}/kernel/ksu/susfs/patches/10_enable_susfs_for_${key}.patch"
    if [ ! -f "$patch_file" ]; then
        patch_file="${work}/10_enable_susfs_for_ksu.patch"
        mirror_show_file "susfs_${key}" "$susfs_ref" kernel_patches/KernelSU/10_enable_susfs_for_ksu.patch > "$patch_file" \
            || { rm -rf "$work"; return 2; }
    fi
    if mirror_clone "$key" "${work}/ksu" "$ref"; then
        patch -p1 --fuzz=3 --no-backup-if-mismatch --forward --dry-run -d "${work}/ksu" < "$patch_file" > /dev/null 2>&1 || status=1
    else
        status=2
    fi
    rm -rf "$work"
    return "$status"
}

resolve_component() {
    local key="$1" prefix="$2" latest="$3" fits_check="${4:-}"
    local pinned skip_list is_skipped ref candidate fits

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
            fits=0
            if [ -n "$fits_check" ] && [ -n "$pinned" ]; then
                "$fits_check" "$key" "$latest" || fits=$?
            fi
            case "$fits" in
                0) log "${prefix}: new candidate ${latest:0:12} (pin: ${pinned:-none}) — will verify this build" ;;
                1)
                    ref="$pinned"; candidate="false"
                    warn "${prefix}: candidate ${latest:0:12} does not fit the SuSFS enable patch yet — keeping pin ${pinned:0:12}"
                    ;;
                *) warn "${prefix}: couldn't test candidate ${latest:0:12} against the SuSFS enable patch — will verify this build" ;;
            esac
        fi
    fi

    export "${prefix}_REF=${ref}"
    github_env "${prefix}_REF" "$ref"
    github_env "CANDIDATE_${prefix}" "$candidate"
}

track_commit() {
    local key="$1" prefix="$2" label="$3" branch="$4" fits_check="${5:-}" latest
    latest="$(sha_or_warn "$label" "$(mirror_head_sha "$key" "$branch")")"
    resolve_component "$key" "$prefix" "$latest" "$fits_check"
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
        if susfs_active; then
            track_susfs susfs_ksu SUSFS_KSU "SuSFS (KernelSU official pairing)"
            track_commit ksu KSU "KernelSU (official)" main susfs_enable_fits
        else
            track_commit ksu KSU "KernelSU (official)" main
        fi
        ;;
    KOWSU)
        if susfs_active; then
            track_susfs susfs_kowsu SUSFS_KOWSU "SuSFS (KowSU pairing)"
            track_commit kowsu KOWSU "KowSU (master)" master susfs_enable_fits
        else
            track_commit kowsu KOWSU "KowSU (master)" master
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
