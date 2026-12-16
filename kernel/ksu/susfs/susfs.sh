#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🧬 SuSFS — shared apply logic (any KSU fork, any kernel)
# ======================================================
# Repo: https://gitlab.com/simonpunk/susfs4ksu (KSUNEXT: https://gitlab.com/pershoot/susfs4ksu)
#
# Per-kernel differences live in quirks/<kernel_version>.sh (optional):
#   SUSFS_KSU_ENABLE_VARIANTS   variants that need the 10_enable KernelSU patch
#   SUSFS_DEINLINED_VARIANTS    variants applied de-inlined: kernel patch stripped by deinline.py, KernelSU patch from the checkpoint-tracked <variant>_kow ref (set here)
#   susfs_before_kernel_patch   runs before the kernel patch is applied
#   susfs_after_kernel_patch    runs after the kernel patch is applied
#   susfs_after_ksu_enable      runs after the 10_enable step

KSU_DIR="${KSU_DIR:-${KERNEL_SRC}/KernelSU}"
SUSFS_DIR="${SUSFS_DIR:-/tmp/susfs4ksu}"
SUSFS_LOCAL_DIR="${ROOT_DIR}/kernel/ksu/susfs"

SUSFS_REF_VAR="SUSFS_${KERNEL_VARIANT}_REF"
SUSFS_REF="${!SUSFS_REF_VAR:-}"
source "${ROOT_DIR}/kernel/ksu/checkpoint/mirrors.sh"
SUSFS_MIRROR_KEY="susfs_${KERNEL_VARIANT,,}"
SUSFS_BRANCH="gki-$(resolve_android_version)-${KERNEL_VERSION}"
if [ "$KERNEL_VARIANT" = "KSUNEXT" ]; then
    SUSFS_BRANCH="${SUSFS_BRANCH}-dev"
fi
if [ "$KERNEL_VARIANT" = "SUKISU" ] && [ -z "$SUSFS_REF" ]; then
    warn "SuSFS+SukiSU: no pin resolved — build will likely fail"
fi

SUSFS_KSU_ENABLE_VARIANTS=""
SUSFS_DEINLINED_VARIANTS="MIDORISU"
susfs_before_kernel_patch() { :; }
susfs_after_kernel_patch() { :; }
susfs_after_ksu_enable() { :; }

SUSFS_QUIRKS="${SUSFS_LOCAL_DIR}/quirks/${KERNEL_VERSION}.sh"
if [ -f "$SUSFS_QUIRKS" ]; then
    source "$SUSFS_QUIRKS"
fi

if [ -n "${SUSFS_REF:-}" ]; then
    mirror_clone "$SUSFS_MIRROR_KEY" "$SUSFS_DIR" "$SUSFS_REF" \
        || error "SuSFS: ${SUSFS_REF} not found on the mirror!"
else
    log "Cloning SuSFS (${SUSFS_BRANCH}) from the mirror..."
    [ -d "$SUSFS_DIR" ] && rm -rf "$SUSFS_DIR"
    retry 3 run_quiet git clone -q --depth=1 -b "$(mirror_susfs_prefix "$SUSFS_MIRROR_KEY")${SUSFS_BRANCH}" \
        "$(mirror_clone_url "$SUSFS_MIRROR_KEY")" "$SUSFS_DIR" \
        || error "SuSFS clone failed after 3 attempts!"
fi

log "Copying SuSFS source files..."
cp "${SUSFS_DIR}/kernel_patches/fs/susfs.c"                  "${KERNEL_SRC}/fs/susfs.c"
cp "${SUSFS_DIR}/kernel_patches/include/linux/susfs.h"       "${KERNEL_SRC}/include/linux/susfs.h"
cp "${SUSFS_DIR}/kernel_patches/include/linux/susfs_def.h"   "${KERNEL_SRC}/include/linux/susfs_def.h"
log "SuSFS source files copied ✅"

log "Applying SuSFS kernel patch..."
KERNEL_PATCH="${SUSFS_DIR}/kernel_patches/50_add_susfs_in_gki-$(resolve_android_version)-${KERNEL_VERSION}.patch"
SUSFS_DEINLINED="false"
if [[ " ${SUSFS_DEINLINED_VARIANTS} " == *" ${KERNEL_VARIANT} "* ]]; then
    SUSFS_DEINLINED="true"
    DEINLINED_PATCH="${SUSFS_DIR}/kernel_patches/deinlined.patch"
    python3 "${SUSFS_LOCAL_DIR}/deinline.py" "$KERNEL_PATCH" "$DEINLINED_PATCH" \
        || error "SuSFS: de-inlining the kernel patch failed!"
    KERNEL_PATCH="$DEINLINED_PATCH"
fi
if patch_is_applied "$KERNEL_PATCH" "$KERNEL_SRC" --fuzz=3; then
    log "SuSFS kernel patch already applied, skipping."
else
    susfs_before_kernel_patch
    apply_patch "SuSFS kernel" "$KERNEL_PATCH" "$KERNEL_SRC" --fuzz=3
    susfs_after_kernel_patch
fi

if [ "$SUSFS_DEINLINED" = "true" ]; then
    ksu_apply_pinned_commit "${KERNEL_VARIANT,,}_kow" 0 "SuSFS de-inlined (${KERNEL_VARIANT})"
    susfs_after_ksu_enable
elif [[ " ${SUSFS_KSU_ENABLE_VARIANTS} " == *" ${KERNEL_VARIANT} "* ]]; then
    KSU_PATCH="${SUSFS_LOCAL_DIR}/patches/10_enable_susfs_for_${KERNEL_VARIANT,,}.patch"
    [ -f "$KSU_PATCH" ] || KSU_PATCH="${SUSFS_DIR}/kernel_patches/KernelSU/10_enable_susfs_for_ksu.patch"
    apply_patch "SuSFS 10_enable (${KERNEL_VARIANT})" "$KSU_PATCH" "$KSU_DIR" --fuzz=3
    susfs_after_ksu_enable
fi

log "Aligning KernelSU input hook with SuSFS inline hooks..."
python3 "${SUSFS_LOCAL_DIR}/input_hook_compat.py" "$KSU_DIR" \
    || error "SuSFS: input hook compat patch failed!"
log "Input hook aligned ✅"

rm -rf "$SUSFS_DIR"

KSU_KCONFIG="${KSU_DIR}/kernel/Kconfig"
grep -q "^config KSU_SUSFS$" "$KSU_KCONFIG" 2>/dev/null \
    || error "SuSFS: KSU_SUSFS Kconfig symbol missing in ${KERNEL_VARIANT}!"
log "KSU_SUSFS Kconfig declaration verified ✅"

log "Enabling SuSFS configs..."
gki_defconfig_enable \
    CONFIG_KSU_SUSFS \
    CONFIG_KSU_SUSFS_SUS_PATH \
    CONFIG_KSU_SUSFS_SUS_MOUNT \
    CONFIG_KSU_SUSFS_SUS_KSTAT \
    CONFIG_KSU_SUSFS_SPOOF_UNAME \
    CONFIG_KSU_SUSFS_ENABLE_LOG \
    CONFIG_KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS \
    CONFIG_KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG \
    CONFIG_KSU_SUSFS_OPEN_REDIRECT \
    CONFIG_KSU_SUSFS_SUS_MAP

if grep -q "^config KSU_SUSFS_PRIORITY_UID_FILTER$" "$KSU_KCONFIG"; then
    gki_defconfig_enable CONFIG_KSU_SUSFS_PRIORITY_UID_FILTER
else
    warn "SuSFS: ${KERNEL_VARIANT} has no priority uid filter support — 9/10 features"
fi
if [ "$KERNEL_VARIANT" = "FINASU" ]; then
    if grep -q "^config KSU_HOOK_SUSFS_INLINE$" "$KSU_KCONFIG"; then
        gki_defconfig_enable CONFIG_KSU_HOOK_SUSFS_INLINE
        log "FinaSU hook backend: SuSFS inline ✅"
    else
        warn "SuSFS: FinaSU has no inline hook backend — staying on tracepoint"
    fi
fi
log "SuSFS configs enabled ✅"

log "SuSFS integrated ✅"
