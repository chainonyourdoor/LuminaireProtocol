#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# ↩️ DEVICE PATCH — duchamp arm64 fixmap revert
# ======================================================
# Reverts "arm64: fixmap: Allow 256K early_ioremap() at any offset" (6.1.189+)
# The camera AI thread crashes in __vmap_pages_range_noflush on MT6897 with it
# Already absent on sources that don't carry the change

FIXMAP_REVERT_PATCH="${ROOT_DIR}/device/duchamp/patches/fixmap_revert/fixmap_revert.patch"

log "↩️ Reverting arm64 fixmap early_ioremap change..."
apply_patch "Fixmap revert" "$FIXMAP_REVERT_PATCH" "$KERNEL_SRC"

log "arm64 fixmap early_ioremap change reverted ✅"
