#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🏷️ CORE — Compiler String
# ======================================================
# Patches mkcompile_h with COMPILER_STRING

[ "$BUILD_SYSTEM" = "KLEAF" ] && return 0

MKCOMPILE_H="${KERNEL_SRC}/scripts/mkcompile_h"
PATCHER="${ROOT_DIR}/kernel/core/compiler_string/patch.py"

[ -f "$MKCOMPILE_H" ] || { warn "mkcompile_h not found, skipping compiler string patch"; return 0; }

python3 "$PATCHER" "$MKCOMPILE_H" "$COMPILER_STRING" \
    || error "Compiler string patch failed!"

log "Compiler string patched in mkcompile_h ✅"
