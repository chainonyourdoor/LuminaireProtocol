#!/usr/bin/env bash

# ======================================================
# 🪞 Checkpoint Mirrors
# ======================================================

declare -gA MIRROR_SOURCE_URL=(
    [bakasu]="https://github.com/Baka-SU/BakaSU"
    [sukisu_builtin]="https://git.zako.shirkneko.top:20004/shirkneko/SukiSU"
    [sukisu]="https://git.zako.shirkneko.top:20004/shirkneko/SukiSU"
    [ksunext]="https://github.com/pershoot/KernelSU-Next"
    [kowsu]="https://github.com/KOWX712/KernelSU"
    [finasu]="https://github.com/LyraVoid/FinaSU"
    [midorisu]="https://github.com/KOWX712/KernelSU"
    [midorisu_kow]="https://github.com/midori01/KernelSU"
    [ksu]="https://github.com/tiann/KernelSU"
    [susfs_bakasu]="https://gitlab.com/simonpunk/susfs4ksu.git"
    [susfs_sukisu]="https://gitlab.com/simonpunk/susfs4ksu.git"
    [susfs_ksunext]="https://gitlab.com/simonpunk/susfs4ksu.git"
    [susfs_kowsu]="https://gitlab.com/simonpunk/susfs4ksu.git"
    [susfs_finasu]="https://gitlab.com/simonpunk/susfs4ksu.git"
    [susfs_midorisu]="https://gitlab.com/simonpunk/susfs4ksu.git"
    [susfs_ksu]="https://gitlab.com/simonpunk/susfs4ksu.git"
)

declare -gA MIRROR_VERSION_BRANCH=(
    [sukisu_builtin]="main"
    [sukisu]="main"
    [ksunext]="dev"
    [midorisu_kow]="main"
)

MIRROR_OWNER="${MIRROR_OWNER:-dikafarabian}"

declare -gA MIRROR_REPO=(
    [bakasu]="${MIRROR_OWNER}/BakaSU"
    [sukisu_builtin]="${MIRROR_OWNER}/SukiSU-Nova"
    [sukisu]="${MIRROR_OWNER}/SukiSU-Nova"
    [ksunext]="${MIRROR_OWNER}/KernelSU-Next"
    [kowsu]="${MIRROR_OWNER}/KowSU"
    [finasu]="${MIRROR_OWNER}/FinaSU"
    [midorisu]="${MIRROR_OWNER}/KowSU"
    [midorisu_kow]="${MIRROR_OWNER}/MidoriSU"
    [ksu]="${MIRROR_OWNER}/KernelSU"
    [susfs_bakasu]="${MIRROR_OWNER}/susfs4ksu"
    [susfs_sukisu]="${MIRROR_OWNER}/susfs4ksu"
    [susfs_ksunext]="${MIRROR_OWNER}/susfs4ksu"
    [susfs_kowsu]="${MIRROR_OWNER}/susfs4ksu"
    [susfs_finasu]="${MIRROR_OWNER}/susfs4ksu"
    [susfs_midorisu]="${MIRROR_OWNER}/susfs4ksu"
    [susfs_ksu]="${MIRROR_OWNER}/susfs4ksu"
)

mirror_source_url() {
    local key="$1" override=""
    case "$key" in
        susfs_*)
            override="$(jq -r --arg variant "${key#susfs_}" --arg version "${KERNEL_VERSION:-}" \
                '.ksu[$variant].susfs_repo[$version] // empty' "$FEATURES_FILE" 2>/dev/null)" || true
            ;;
    esac
    echo "${override:-${MIRROR_SOURCE_URL[$key]:-}}"
}

mirror_clone_url() {
    local key="$1"
    [ -n "${MIRROR_REPO[$key]:-}" ] || return 1
    echo "https://github.com/${MIRROR_REPO[$key]}.git"
}

checkpoint_branch() {
    echo "${CHECKPOINT_BRANCH:-${GITHUB_REF_NAME:-main}}"
}

mirror_branch_commit_count() {
    local key="$1" branch url tmp
    branch="${MIRROR_VERSION_BRANCH[$key]:-}"
    [ -n "$branch" ] || return 0
    url="$(mirror_clone_url "$key")" || return 0
    tmp="$(mktemp -d)"
    if run_quiet git clone -q --bare --filter=tree:0 --single-branch -b "$branch" "$url" "$tmp"; then
        git -C "$tmp" rev-list --count HEAD
    fi
    rm -rf "$tmp"
}

mirror_restore_base() {
    local key="$1" target_dir="$2"
    local branch="${MIRROR_VERSION_BRANCH[$key]:-}"
    [ -n "$branch" ] || return 0

    if git -C "$target_dir" rev-parse -q --verify "refs/remotes/origin/${branch}" > /dev/null \
        && git -C "$target_dir" update-ref "refs/heads/${branch}" "refs/remotes/origin/${branch}"; then
        log "mirror: ${key} version base restored from ${branch} ✅"
    else
        warn "mirror: ${key} — ${branch} unavailable, version code may be wrong"
    fi
}

mirror_susfs_prefix() {
    local key="$1" url owner
    case "$key" in
        susfs_*) ;;
        *) return 0 ;;
    esac
    url="$(mirror_source_url "$key")"
    [ "$url" != "${MIRROR_SOURCE_URL[$key]:-}" ] || return 0
    owner="${url#https://gitlab.com/}"
    echo "${owner%%/*}/"
}

mirror_head_sha() {
    local key="$1" branch="$2" url
    url="$(mirror_clone_url "$key")" || return 0
    timeout 60 git ls-remote --heads "$url" "refs/heads/$(mirror_susfs_prefix "$key")${branch}" 2>/dev/null | awk '{print $1; exit}'
}

mirror_latest_tag() {
    local key="$1" url
    url="$(mirror_clone_url "$key")" || return 0
    timeout 60 git ls-remote --tags "$url" 'refs/tags/v[0-9]*' 2>/dev/null \
        | awk '{sub("refs/tags/", "", $2); sub(/\^\{\}$/, "", $2); print $2}' | sort -uV | tail -n 1
}

mirror_tag_sha() {
    local key="$1" tag="$2" url
    url="$(mirror_clone_url "$key")" || return 0
    timeout 60 git ls-remote --tags "$url" "refs/tags/${tag}" "refs/tags/${tag}^{}" 2>/dev/null | awk '{sha=$1} END {print sha}'
}

mirror_clone() {
    local key="$1" target_dir="$2" ref="$3"
    [ -n "$ref" ] || return 1
    [ -e "$target_dir" ] && return 1
    local url; url="$(mirror_clone_url "$key" 2>/dev/null)" || return 1

    log "mirror: cloning ${key} from ${MIRROR_REPO[$key]}..."
    if ! retry 3 run_quiet git clone -q --no-checkout "$url" "$target_dir"; then
        warn "mirror: ${key} — ${MIRROR_REPO[$key]} not reachable"
        rm -rf "$target_dir"
        return 1
    fi
    if ! (cd "$target_dir" && { git checkout -q "$ref" 2> /dev/null || { git fetch -q origin "refs/pins/${ref:0:12}" && git checkout -q "$ref"; }; }); then
        warn "mirror: ${key} — ref ${ref:0:12} not found on ${MIRROR_REPO[$key]}"
        rm -rf "$target_dir"
        return 1
    fi
    log "mirror: ${key} ready at ${ref:0:12} ✅"
}

mirror_show_file() {
    local key="$1" ref="$2" path="$3" url tmp rc=1
    url="$(mirror_clone_url "$key")" || return 1
    tmp="$(mktemp -d)"
    if retry 3 run_quiet git clone -q --bare --filter=blob:none "$url" "$tmp"; then
        git -C "$tmp" show "${ref}:${path}" && rc=0
    fi
    rm -rf "$tmp"
    return "$rc"
}

mirror_commit_patch() {
    local key="$1" ref="$2" offset="${3:-0}" suffix="" url tmp rc=1
    [ "$offset" -eq 0 ] || suffix="~${offset}"
    url="$(mirror_clone_url "$key")" || return 1
    tmp="$(mktemp -d)"
    if retry 3 run_quiet git clone -q --bare --filter=blob:none "$url" "$tmp"; then
        git -C "$tmp" format-patch -1 --stdout "${ref}${suffix}" && rc=0
    fi
    rm -rf "$tmp"
    return "$rc"
}
