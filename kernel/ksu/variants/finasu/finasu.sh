#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🔑 ROOT SOLUTION — FinaSU
# ======================================================
# Repo: https://github.com/LyraVoid/FinaSU

KSU_DIR="${KERNEL_SRC}/FinaSU"

ksu_integrate "FinaSU" "${FINASU_REF:-}" finasu

FINASU_MANAGER_SIGNATURE_SIZE="0x2cc"
FINASU_MANAGER_SIGNATURE_HASH="2d89b50aaf1db013c2b6738f973f48b62ea21a3a8d7216bfec3521065d448458"

sed -i \
    -e "s|^KSU_EXPECTED_SIZE := .*|KSU_EXPECTED_SIZE := ${FINASU_MANAGER_SIGNATURE_SIZE}|" \
    -e "s|^KSU_EXPECTED_HASH := .*|KSU_EXPECTED_HASH := ${FINASU_MANAGER_SIGNATURE_HASH}|" \
    "${KSU_DIR}/kernel/Kbuild"

grep -q "^KSU_EXPECTED_SIZE := ${FINASU_MANAGER_SIGNATURE_SIZE}$" "${KSU_DIR}/kernel/Kbuild" \
    && grep -q "^KSU_EXPECTED_HASH := ${FINASU_MANAGER_SIGNATURE_HASH}$" "${KSU_DIR}/kernel/Kbuild" \
    || error "FinaSU manager signature patch failed!"

log "Manager signature set to FinaSU release key ✅"

log "Branding skipped (FinaSU exposes no Luminaire version field) ✅"

if susfs_active; then
    log "Patching selinux_hide compat..."
    ksu_patcher selinux_hide_compat.py \
        "${KSU_DIR}/kernel/feature/selinux_hide.c" \
        || error "FinaSU: selinux_hide compat patch failed!"
    log "selinux_hide compat patched ✅"
fi

ksu_resolve_tag "v0.1.0"
ksu_publish_version
ksu_enable_configs CONFIG_KSU

log "FinaSU ready ✅"
