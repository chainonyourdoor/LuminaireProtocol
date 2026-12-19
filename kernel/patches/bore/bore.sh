#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🔥 PATCH — BORE (CPU scheduler)
# ======================================================

BORE_PATCH="${ROOT_DIR}/kernel/patches/bore/${KERNEL_VERSION}/bore-v7.0.2.patch"
[ -f "$BORE_PATCH" ] || BORE_PATCH="${ROOT_DIR}/kernel/patches/bore/bore-v7.0.1.patch"

log "🔥 Applying BORE CPU scheduler patch..."
apply_patch "BORE" "$BORE_PATCH" "$KERNEL_SRC" --fuzz=3
gki_defconfig_enable CONFIG_SCHED_BORE

BORE_VERSION="$(basename "$BORE_PATCH" .patch | sed 's/^bore-//')"

log "BORE CPU scheduler integrated ✅"
