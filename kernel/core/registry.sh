#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🗂️ REGISTRY — Core
# ======================================================
# Core features come from kernel/features.json

run_core() {
    echo "::group::🔧 Core"
    local feature script
    local -a features
    mapfile -t features < <(feature_tokens core)
    for feature in "${features[@]}"; do
        if device_disables core "$feature"; then
            log "Core feature '${feature}' is disabled for this device — skipping"
            continue
        fi
        script="${ROOT_DIR}/kernel/core/${feature}/${feature}.sh"
        [ -f "$script" ] || error "Core feature '${feature}' is listed in kernel/features.json but ${script} doesn't exist."
        source "$script"
    done
    echo "::endgroup::"
}
