#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# ↩️ PATCH — arm64 fixmap revert
# ======================================================

FIXMAP_REVERT_PATCH="${ROOT_DIR}/kernel/patches/fixmap_revert/fixmap_revert.patch"

log "↩️ Reverting arm64 fixmap early_ioremap change..."
apply_patch "Fixmap revert" "$FIXMAP_REVERT_PATCH" "$KERNEL_SRC"

log "arm64 fixmap early_ioremap change reverted ✅"
