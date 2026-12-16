#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🩹 CORE — OpenSSL 3 Compat
# ======================================================
# Patches certs/extract-cert.c

[ "$BUILD_SYSTEM" = "KLEAF" ] && return 0

EXTRACT_CERT="${KERNEL_SRC}/certs/extract-cert.c"
PATCHER="${ROOT_DIR}/kernel/core/openssl3_compat/patch.py"

[ -f "$EXTRACT_CERT" ] || { warn "extract-cert.c not found, skipping OpenSSL 3 compat patch"; return 0; }

python3 "$PATCHER" "$EXTRACT_CERT" \
    || error "OpenSSL 3 compat patch failed!"

log "OpenSSL 3 compat patched in extract-cert.c ✅"
