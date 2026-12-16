#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🧰 ARSENAL — Tool & Source Preparation
# ======================================================
# Prepares toolchains and kernel source for the cache, no build

set -eo pipefail

exec 2>&1

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
source "${ROOT_DIR}/functions.sh"
enable_error_trace

KERNEL_VERSION="${KERNEL_VERSION:?KERNEL_VERSION is not set}"

ANDROID_VERSION="$(resolve_android_version)"
KERNEL_BRANCH="$(resolve_kernel_branch)"

main() {
    echo "========================================"
    echo "  ✨ Luminaire Arsenal ✨"
    echo "========================================"
    echo "  🏷️ ${ANDROID_VERSION}-${KERNEL_VERSION}"
    echo "  🖥️ CPU: $(nproc --all) cores"
    echo "  💾 RAM: $(free -h | grep Mem | awk '{print $2}')"
    echo "  📅 $(date)"
    echo "========================================"

    run_setup
    mkdir -p "$KERNEL_DIR" "$OUT_DIR"
    run_download

    echo "::group::🏁 Finalize"
    wait_for_apt
    echo "::endgroup::"

    echo "========================================"
    echo "  ✅ Arsenal Ready! ✅"
    echo "  🏷️ ${ANDROID_VERSION}-${KERNEL_VERSION}"
    echo "========================================"
}

run_download() {
    echo "::group::📥 Arsenal Download"
    if [ "$BUILD_SYSTEM" = "KLEAF" ]; then
        log "Kleaf: workspace sync skipped in Prepare Arsenal (runner disk too small) — each build job syncs it directly"
    else
        source "${ROOT_DIR}/build/make/download.sh"
    fi
    log "Arsenal downloaded ✅"
    echo "::endgroup::"
}

main "$@"
