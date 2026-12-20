#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🗂️ REGISTRY — KaBI Patches
# ======================================================
# Required patches per kernel version come from kernel/features.json

apply_kabi_patches() {
    local name patch
    local -a names
    jq -e --arg version "$KERNEL_VERSION" '.versions[$version].kabi' "$FEATURES_FILE" > /dev/null \
        || error "KaBI: kernel ${KERNEL_VERSION} has no kabi entry in kernel/features.json"
    mapfile -t names < <(jq -r --arg version "$KERNEL_VERSION" '.versions[$version].kabi[]' "$FEATURES_FILE")
    for name in "${names[@]}"; do
        patch="${ROOT_DIR}/kernel/kabi/${name}.patch"
        [ -f "$patch" ] || error "KaBI patch missing: ${name}.patch"
        apply_patch "KaBI $(basename "$patch")" "$patch" "$KERNEL_SRC" --fuzz=3
    done
    scan_patch_rejects
}
