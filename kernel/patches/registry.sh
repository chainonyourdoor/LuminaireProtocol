#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🗂️ REGISTRY — Patches
# ======================================================
# Supported kernel versions, order and run_patches come from kernel/features.json

run_patches() {
    echo "::group::✨ Patches"
    local feature script
    local -a features
    mapfile -t features < <(feature_tokens patches)
    export APPLIED_PATCHES="" SKIPPED_PATCHES=""
    for feature in "${features[@]}"; do
        if ! feature_supports_kernel_version patches "$feature"; then
            warn "Patch feature '${feature}' isn't backported for kernel ${KERNEL_VERSION} yet — skipping (always-on, not a user toggle; shows as N/A in the release caption, not a Disable)."
            SKIPPED_PATCHES="${SKIPPED_PATCHES:+${SKIPPED_PATCHES},}${feature}"
            continue
        fi
        script="${ROOT_DIR}/kernel/patches/${feature}/${feature}.sh"
        [ -f "$script" ] || error "Patch feature '${feature}' is marked supported for kernel ${KERNEL_VERSION} in kernel/features.json but ${script} doesn't exist."
        if [ -n "${KERNEL_COMMIT:-}" ] && ! ( source "$script" ); then
            warn "Patch feature '${feature}' doesn't fit pinned kernel commit ${KERNEL_COMMIT:0:12} — skipping"
            SKIPPED_PATCHES="${SKIPPED_PATCHES:+${SKIPPED_PATCHES},}${feature}"
            continue
        fi
        source "$script"
        APPLIED_PATCHES="${APPLIED_PATCHES:+${APPLIED_PATCHES},}${feature}"
    done
    echo "::endgroup::"
}
