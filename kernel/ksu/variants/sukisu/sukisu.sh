#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🔑 ROOT SOLUTION — SukiSU-Nova
# ======================================================
# Repo: https://git.zako.shirkneko.top:20004/shirkneko/SukiSU

KSU_DIR="${KERNEL_SRC}/KernelSU"

SUKISU_BRANCH="main"
SUKISU_MIRROR_KEY="sukisu"
if susfs_active; then
    SUKISU_BRANCH="builtin"
    SUKISU_REF="${SUKISU_BUILTIN_REF:-$SUKISU_BRANCH}"
    SUKISU_MIRROR_KEY="sukisu_builtin"
fi

ksu_integrate "SukiSU-Nova" "${SUKISU_REF:-}" "$SUKISU_MIRROR_KEY"

log "Applying Luminaire branding..."
ksu_patcher branding.py "${KSU_DIR}/kernel" "$SUKISU_BRANCH" \
    || error "SukiSU-Nova: branding patch failed!"
log "Branding applied ✅"

SUKISU_RELEASE_TAG="$(git -C "$KSU_DIR" tag -l 'v[0-9]*' --sort=-v:refname 2>/dev/null | head -n 1 || true)"
if [ -z "$SUKISU_RELEASE_TAG" ]; then
    SUKISU_RELEASE_TAG="$(jq -r '.sukisu_builtin.tag // empty' \
        "${ROOT_DIR}/kernel/ksu/manifests/$(resolve_android_version)-${KERNEL_VERSION}.json" 2>/dev/null || true)"
    [ -z "$SUKISU_RELEASE_TAG" ] || warn "SukiSU-Nova: no release tag on the mirror clone — using saved tag ${SUKISU_RELEASE_TAG}"
fi
KSU_TAG_NAME="v${SUKISU_RELEASE_TAG#v}"
[ "$KSU_TAG_NAME" != "v" ] || KSU_TAG_NAME="unknown"

SUKISU_MANAGER_UAPI="$(git -C "$KSU_DIR" show refs/remotes/origin/main:uapi/supercall.h 2>/dev/null \
    | grep -oP 'KERNEL_SU_UAPI_VERSION(?:\s*[=,]\s*|\s+)\K[0-9]+' | head -n 1 || true)"
KSU_UAPI_VERSION="$(ksu_uapi_version "$KSU_DIR")"
if [ -z "$SUKISU_MANAGER_UAPI" ]; then
    warn "SukiSU-Nova: couldn't read manager UAPI from main — keeping source value ${KSU_UAPI_VERSION:-unknown}"
elif [ "$KSU_UAPI_VERSION" != "$SUKISU_MANAGER_UAPI" ]; then
    sed -i -E "s/(KERNEL_SU_UAPI_VERSION([[:space:]]*[=,][[:space:]]*|[[:space:]]+))[0-9]+/\1${SUKISU_MANAGER_UAPI}/" \
        "$(readlink -f "${KSU_DIR}/uapi/supercall.h")"
    log "SukiSU-Nova: UAPI ${KSU_UAPI_VERSION:-unknown} -> ${SUKISU_MANAGER_UAPI} (aligned to manager on main)"
    KSU_UAPI_VERSION="$(ksu_uapi_version "$KSU_DIR")"
    [ "$KSU_UAPI_VERSION" = "$SUKISU_MANAGER_UAPI" ] || warn "SukiSU-Nova: UAPI alignment did not take effect (source says ${KSU_UAPI_VERSION:-unknown})"
fi
ksu_publish_version
ksu_enable_configs CONFIG_KSU CONFIG_KPM

log "SukiSU-Nova ready ✅"
