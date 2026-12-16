#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# ✅ VERIFY — Built Kernel
# ======================================================
# Checks the finished build against what the pipeline enabled:
# kernel release, feature configs in .config, patch symbols in System.map

if [ "${DRY_RUN:-false}" = "true" ]; then
    log "Verify: dry run — skipping"
    return 0
fi

VERIFY_PROBES="${ROOT_DIR}/kernel/verify/probes.json"
VERIFY_FRAGMENT="${ROOT_DIR}/kernel/config/luminaire.fragment"

if [ "$BUILD_SYSTEM" = "KLEAF" ]; then
    VERIFY_CONFIG="$(find -L "$KLEAF_OUT_DIR" -maxdepth 2 -name .config 2>/dev/null | head -1)"
    VERIFY_SYSMAP="${KLEAF_OUT_DIR}/System.map"
else
    VERIFY_CONFIG="${OUT_DIR}/.config"
    VERIFY_SYSMAP="${OUT_DIR}/System.map"
    VERIFY_RELEASE_FILE="${OUT_DIR}/include/config/kernel.release"
fi

if [ -n "${VERIFY_RELEASE_FILE:-}" ] && [ -n "${LOCALVERSION:-}" ]; then
    EXPECTED_RELEASE="${KERNEL_VERSION}.${SUBLEVEL}${LOCALVERSION}"
    ACTUAL_RELEASE="$(cat "$VERIFY_RELEASE_FILE" 2>/dev/null || echo '<none>')"
    [ "$ACTUAL_RELEASE" = "$EXPECTED_RELEASE" ] \
        || error "Verify: kernel.release is '${ACTUAL_RELEASE}', expected '${EXPECTED_RELEASE}'"
    log "Verify: kernel.release ${ACTUAL_RELEASE} ✅"
fi

if [ -f "$VERIFY_CONFIG" ]; then
    MISSING_CONFIGS=()
    while IFS= read -r option; do
        grep -qxF "$option" "$VERIFY_CONFIG" || MISSING_CONFIGS+=("$option")
    done < <(sort -u "$EXPECTED_CONFIGS_FILE")
    [ ${#MISSING_CONFIGS[@]} -eq 0 ] \
        || error "Verify: enabled by the pipeline but absent from the final .config: ${MISSING_CONFIGS[*]}"
    log "Verify: all $(sort -u "$EXPECTED_CONFIGS_FILE" | wc -l) feature configs active in .config ✅"

    MISSING_FRAGMENT=()
    while IFS= read -r option; do
        grep -qxF "$option" "$VERIFY_CONFIG" || MISSING_FRAGMENT+=("${option%%=*}")
    done < <(grep -E '^CONFIG_[A-Za-z0-9_]+=y$' "$VERIFY_FRAGMENT")
    [ ${#MISSING_FRAGMENT[@]} -eq 0 ] \
        || warn "Verify: luminaire.fragment options not =y in the final .config: ${MISSING_FRAGMENT[*]}"
else
    warn "Verify: final .config not found — config check skipped"
fi

if [ -f "$VERIFY_SYSMAP" ]; then
    MISSING_SYMBOLS=()
    for feature in $(tr ',' ' ' <<< "${APPLIED_PATCHES:-},${APPLIED_ADDONS:-}"); do
        symbol="$(jq -r --arg feature "$feature" '.[$feature] // empty' "$VERIFY_PROBES")"
        [ -n "$symbol" ] || continue
        awk -v s="$symbol" '$3 == s || index($3, s ".llvm.") == 1 { found = 1 } END { exit !found }' "$VERIFY_SYSMAP" \
            || MISSING_SYMBOLS+=("${feature}:${symbol}")
    done
    [ ${#MISSING_SYMBOLS[@]} -eq 0 ] \
        && log "Verify: patch symbols present in System.map ✅" \
        || warn "Verify: patch symbols missing from System.map (may be inlined): ${MISSING_SYMBOLS[*]}"
else
    warn "Verify: System.map not found — symbol check skipped"
fi

log "Verify complete ✅"
