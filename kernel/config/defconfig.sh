#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# ⚙️ CONFIG — Luminaire Defconfig
# ======================================================
# Merges luminaire.fragment, then applies LTO mode and feature configs

config() {
    "${KERNEL_SRC}/scripts/config" --file "${OUT_DIR}/.config" "$@"
}

log "Merging luminaire.fragment..."
"${KERNEL_SRC}/scripts/kconfig/merge_config.sh" -m -O "${OUT_DIR}" \
    "${OUT_DIR}/.config" \
    "${ROOT_DIR}/kernel/config/luminaire.fragment"
log "Fragment merged ✅"

if [ "${LTO_MODE}" = "THIN" ]; then
    config --disable CONFIG_LTO_NONE
    config --disable CONFIG_LTO_CLANG_FULL
    config --enable  CONFIG_LTO_CLANG_THIN
    log "LTO: THIN ✅"
elif [ "${LTO_MODE}" = "FULL" ]; then
    config --disable CONFIG_LTO_NONE
    config --disable CONFIG_LTO_CLANG_THIN
    config --enable  CONFIG_LTO_CLANG_FULL
    config --disable CONFIG_DEBUG_INFO_DWARF4
    config --disable CONFIG_DEBUG_INFO
    config --enable  CONFIG_DEBUG_INFO_NONE
    log "LTO: FULL ✅"
else
    [ "${LTO_MODE}" = "NONE" ] \
        || warn "Unknown LTO_MODE value '${LTO_MODE}', defaulting to NONE"
    config --disable CONFIG_LTO_CLANG_FULL
    config --disable CONFIG_LTO_CLANG_THIN
    config --enable  CONFIG_LTO_NONE
    log "LTO: NONE ✅"
fi

log "Luminaire defconfig applied ✅"

if [ "${BBG_ENABLED:-false}" = "true" ]; then
    CURRENT_LSM=$(config --state CONFIG_LSM 2>/dev/null | tr -d '"' || true)
    if [ -z "$CURRENT_LSM" ] || [ "$CURRENT_LSM" = "undef" ]; then
        warn "BBG: CONFIG_LSM state unknown — skipping LSM patch"
    elif echo "$CURRENT_LSM" | grep -q "baseband_guard"; then
        log "BBG: baseband_guard already in CONFIG_LSM ✅"
    else
        config --set-str CONFIG_LSM "${CURRENT_LSM},baseband_guard"
        log "BBG: baseband_guard appended to CONFIG_LSM ✅"
    fi
fi
