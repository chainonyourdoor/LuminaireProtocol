#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🎭 CORE — Stock Config Spoof
# ======================================================
# Embeds the official GKI stock config as /proc/config.gz

STOCK_CONFIG_BASE="https://android.googlesource.com/kernel/prebuilts/${KERNEL_VERSION}/arm64"
STOCK_CONFIG_TMP="$(mktemp -d)"
STOCK_CONFIG_IMAGE="${STOCK_CONFIG_TMP}/kernel-${KERNEL_VERSION}-gz"
STOCK_CONFIG_FILE="${STOCK_CONFIG_TMP}/stock_defconfig"
STOCK_CONFIG_TARGET="${KERNEL_SRC}/arch/arm64/configs/stock_defconfig"
STOCK_CONFIG_MAKEFILE="${KERNEL_SRC}/kernel/Makefile"

stock_config_download() {
    local ref="$1"
    curl -fsSL --max-time 600 \
        "${STOCK_CONFIG_BASE}/+/${ref}/kernel-${KERNEL_VERSION}-gz?format=TEXT" \
        -o "${STOCK_CONFIG_IMAGE}.b64" \
        && base64 -d "${STOCK_CONFIG_IMAGE}.b64" > "$STOCK_CONFIG_IMAGE" \
        && [ -s "$STOCK_CONFIG_IMAGE" ]
}

for stock_config_ref in "refs/heads/main" "refs/heads/android${ANDROID_VERSION#android}-release"; do
    retry 3 stock_config_download "$stock_config_ref" && break
    rm -f "$STOCK_CONFIG_IMAGE" "${STOCK_CONFIG_IMAGE}.b64"
done
[ -s "$STOCK_CONFIG_IMAGE" ] || error "Stock config: could not download kernel-${KERNEL_VERSION}-gz from android.googlesource.com"

sh "${KERNEL_SRC}/scripts/extract-ikconfig" "$STOCK_CONFIG_IMAGE" > "$STOCK_CONFIG_FILE" 2> "${STOCK_CONFIG_TMP}/extract.err" \
    || { cat "${STOCK_CONFIG_TMP}/extract.err" >&2; error "Stock config: extract-ikconfig failed"; }
head -n 5 "$STOCK_CONFIG_FILE" | grep -q "Kernel Configuration" \
    || error "Stock config: extracted file is not a kernel config"

STOCK_CONFIG_VERSION="$(sed -n 's|^# Linux/arm64 \(.*\) Kernel Configuration$|\1|p' "$STOCK_CONFIG_FILE" | head -n 1)"
STOCK_CONFIG_IMAGE_SHA="$(sha256sum "$STOCK_CONFIG_IMAGE" | cut -c1-12)"

STOCK_CONFIG_MARKERS="$(grep -cE 'CONFIG_KSU|SCHED_BORE|SUSFS' "$STOCK_CONFIG_FILE" || true)"
[ "${STOCK_CONFIG_MARKERS:-0}" = "0" ] \
    || warn "Stock config: ${STOCK_CONFIG_MARKERS} KSU/SUSFS/BORE marker(s) found in the stock config"

grep -qF '$(obj)/config_data: $(KCONFIG_CONFIG) FORCE' "$STOCK_CONFIG_MAKEFILE" \
    || error "Stock config: config_data rule not found in kernel/Makefile"
cp "$STOCK_CONFIG_FILE" "$STOCK_CONFIG_TARGET" || error "Stock config: could not install stock_defconfig"
sed -i 's|$(obj)/config_data: $(KCONFIG_CONFIG) FORCE|$(obj)/config_data: arch/arm64/configs/stock_defconfig FORCE|' "$STOCK_CONFIG_MAKEFILE"
grep -qF 'config_data: arch/arm64/configs/stock_defconfig FORCE' "$STOCK_CONFIG_MAKEFILE" \
    || error "Stock config: kernel/Makefile patch did not apply"

log "Stock config spoof applied ✅ ($(wc -l < "$STOCK_CONFIG_TARGET") lines, ${stock_config_ref#refs/heads/}, ${STOCK_CONFIG_VERSION:-unknown}, image ${STOCK_CONFIG_IMAGE_SHA})"
rm -rf "$STOCK_CONFIG_TMP"
unset STOCK_CONFIG_BASE STOCK_CONFIG_TMP STOCK_CONFIG_IMAGE STOCK_CONFIG_FILE STOCK_CONFIG_TARGET STOCK_CONFIG_MAKEFILE STOCK_CONFIG_MARKERS STOCK_CONFIG_VERSION STOCK_CONFIG_IMAGE_SHA stock_config_ref
