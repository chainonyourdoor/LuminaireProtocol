#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🏗️ BUILD — KLEAF (Bazel)
# ======================================================

if [ ${#BRANDING_KLEAF_ARGS[@]} -eq 0 ]; then
    error "BRANDING_KLEAF_ARGS is empty — branding.sh may not have run correctly!"
fi

unset JAVA_HOME

KLEAF_ARGS=(
    --config=fast
    --lto="${LTO_MODE,,}"
    "${BRANDING_KLEAF_ARGS[@]}"
)

mkdir -p "$LTO_CACHE_DIR"

source "${ROOT_DIR}/kernel/config/defconfig_kleaf.sh"

log "Running config pass to canonicalize gki_defconfig..."
cd "$KERNEL_DIR"
tools/bazel build "${KLEAF_ARGS[@]}" //common:kernel_aarch64_config \
    > "${LTO_CACHE_DIR}/config_probe.log" 2>&1 \
    || warn "config pass reported a defconfig mismatch (expected on first pass) — adopting generated canonical defconfig"

CANONICAL=$(find "${KERNEL_DIR}/out" -path "*/common/defconfig" 2>/dev/null | head -1)
if [ -n "$CANONICAL" ]; then
    cp "$CANONICAL" "$DEFCONFIG_FILE"
    log "gki_defconfig canonicalized ✅ (from $(basename "$(dirname "$CANONICAL")")/defconfig)"
else
    error "Canonical defconfig not found — config pass may have failed early"
fi

cd "$ROOT_DIR"

log "Applying KaBI patches..."
apply_kabi_patches

log "Building kernel with Kleaf (Bazel)..."
START_TIME=$(date +%s)

if [ "${DRY_RUN:-false}" = "true" ]; then
    write_dry_run_image "${KLEAF_OUT_DIR}/Image"
    BUILD_SECONDS=0
else
    KBUILD_LOG="${WORKSPACE_DIR}/.luminaire_kbuild.log"
    cd "$KERNEL_DIR"
    tools/bazel build "${KLEAF_ARGS[@]}" //common:kernel_aarch64 2>&1 | tee "$KBUILD_LOG" \
        || error "Kleaf build failed!"
    cd "$ROOT_DIR"

    BUILD_SECONDS=$(( $(date +%s) - START_TIME ))
    log "Kleaf build completed in ${BUILD_SECONDS}s ✅"
    finalize_version_display

    log "Diagnostic: inspecting version-string sources..."
    cd "$KERNEL_DIR"
    if [ -f "common/.scmversion" ]; then
        log "  common/.scmversion exists -> '$(cat common/.scmversion)'"
    else
        log "  common/.scmversion NOT present"
    fi
    find . -name "kernel.release" 2>/dev/null | while read -r f; do
        log "  kernel.release @ ${f} -> $(cat "$f" 2>/dev/null)"
    done
    find . -iname "localversion" -path "*kernel_aarch64*" 2>/dev/null | while read -r f; do
        log "  localversion @ ${f} -> $(cat "$f" 2>/dev/null)"
    done
    find bazel-bin bazel-out -iname "*.config" 2>/dev/null | while read -r f; do
        grep -H "^CONFIG_LOCALVERSION=" "$f" 2>/dev/null | while read -r l; do log "  .config match: ${l}"; done
    done
    cd "$ROOT_DIR"
fi

log "Detecting AOSP Clang version used by Kleaf..."
AOSP_CLANG_BIN=$(find "${KERNEL_DIR}/prebuilts/clang/host/linux-x86" \
    -maxdepth 3 -name clang -path "*/bin/clang" 2>/dev/null | head -1)
if [ -n "$AOSP_CLANG_BIN" ]; then
    set +o pipefail
    AOSP_CLANG_VER=$("$AOSP_CLANG_BIN" --version 2>&1 | grep -oP 'clang version \K[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true)
    set -o pipefail
    if [ -n "$AOSP_CLANG_VER" ]; then
        COMPILER_STRING="AOSP Clang ${AOSP_CLANG_VER}"
    else
        COMPILER_STRING="AOSP Clang"
        warn "Could not parse AOSP Clang version from -v output"
    fi
    export COMPILER_STRING
    log "Compiler: ${COMPILER_STRING:-N/A} ✅"
else
    warn "AOSP Clang binary not found — COMPILER_STRING will be unset"
fi
