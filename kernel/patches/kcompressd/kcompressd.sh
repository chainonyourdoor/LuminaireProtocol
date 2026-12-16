#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# ⚙️ PATCH — Kcompressd
# ======================================================

KCOMPRESSD_PATCH="${ROOT_DIR}/kernel/patches/kcompressd/kcompressd-v0.5.patch"

log "⚙️ Applying Kcompressd patch..."
apply_patch "kcompressd" "$KCOMPRESSD_PATCH" "$KERNEL_SRC" --fuzz=3

KCOMPRESSD_VERSION="$(basename "$KCOMPRESSD_PATCH" .patch | sed 's/^kcompressd-//')"

log "Kcompressd integrated ✅"
