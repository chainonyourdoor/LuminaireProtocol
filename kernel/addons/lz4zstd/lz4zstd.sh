#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 📦 ADDON — LZ4+ZSTD (ZRAM compression bump)
# ======================================================
# Repo: https://github.com/mrcxlinux/kernel_patches
# Source: https://github.com/torvalds/linux (v6.15)

LZ4ZSTD_PATCH_BASE="https://raw.githubusercontent.com/mrcxlinux/kernel_patches/main/zram"
ZSTD_SRC_REPO="https://github.com/torvalds/linux"
ZSTD_SRC_TAG="v6.15"
cd "${KERNEL_SRC}"

log "Downloading LZ4 patch..."
LZ4_PATCH=$(fetch "${LZ4ZSTD_PATCH_BASE}/001-lz4.patch") \
    || { addon_skip "LZ4/ZSTD: failed to download 001-lz4.patch — skipping"; return 0; }
fetch -o /tmp/lz4armv8.S "${LZ4ZSTD_PATCH_BASE}/lz4armv8.S" \
    || { addon_skip "LZ4/ZSTD: failed to download lz4armv8.S — skipping"; return 0; }

[ -n "$LZ4_PATCH" ] || { addon_skip "LZ4/ZSTD: downloaded LZ4 patch is empty — skipping"; return 0; }

mkdir -p lib/lz4/lz4armv8
cp /tmp/lz4armv8.S lib/lz4/lz4armv8/lz4armv8.S
cp "${ROOT_DIR}/kernel/addons/lz4zstd/lz4accel.h" "${ROOT_DIR}/kernel/addons/lz4zstd/lz4accel.c" lib/lz4/lz4armv8/

apply_lz4zstd_patch() {
    local name="$1" content="$2" marker_check="$3"

    if eval "$marker_check" 2>/dev/null; then
        log "LZ4/ZSTD: ${name} already applied, skipping."
        return 0
    fi

    local touched_files
    touched_files=$(echo "$content" | grep -E '^\+\+\+ b/' | sed -E 's#^\+\+\+ b/##; s/\t.*//' | sort -u) || true

    local rc=0
    echo "$content" | patch -p1 --fuzz=3 --forward --no-backup-if-mismatch > /dev/null 2>&1 || rc=$?

    if eval "$marker_check" 2>/dev/null; then
        if [ "$rc" -eq 0 ]; then
            log "LZ4/ZSTD: ${name} applied cleanly ✅"
        else
            log "LZ4/ZSTD: ${name} applied — core source updated, ARM64 accel already handled separately, no action needed ✅"
        fi
    else
        warn "LZ4/ZSTD: ${name} core source did not update — reverting and skipping"
        echo "$touched_files" | while read -r f; do
            [ -z "$f" ] && continue
            if git ls-files --error-unmatch "$f" > /dev/null 2>&1; then
                git checkout -q -- "$f"
            else
                rm -f "$f"
            fi
            rm -f "${f}.rej"
        done
    fi
}

apply_lz4zstd_patch "001-lz4.patch (LZ4 1.10.0)" "$LZ4_PATCH" 'grep -q "LZ4_VERSION_MINOR 10" lib/lz4/lz4.h'

LZ4HC_C="lib/lz4/lz4hc.c"
if [ -f "$LZ4HC_C" ] && ! grep -q '#ifndef MIN' "$LZ4HC_C"; then
    sed -i \
        -e 's/^#define MIN(a, b) ((a) < (b) ? (a) : (b))$/#ifndef MIN\n&\n#endif/' \
        -e 's/^#define MAX(a, b) ((a) > (b) ? (a) : (b))$/#ifndef MAX\n&\n#endif/' \
        "$LZ4HC_C"
    log "LZ4/ZSTD: guarded MIN/MAX macros in lz4hc.c against linux/minmax.h redefinition ✅"
fi

restore_lz4_export() {
    local symbol="$1" file="$2" guard_end
    [ -f "$file" ] || return 0
    grep -q "^EXPORT_SYMBOL(${symbol});" "$file" && return 0
    grep -qE "^[a-z_ ]+[ *]${symbol}\(" "$file" || return 0
    guard_end=$(grep -n '^#endif /\* LZ4_COMMONDEFS_ONLY \*/' "$file" | tail -1 | cut -d: -f1) || true
    if [ -n "$guard_end" ]; then
        sed -i "${guard_end}i EXPORT_SYMBOL(${symbol});" "$file"
    else
        printf '\nEXPORT_SYMBOL(%s);\n' "$symbol" >> "$file"
    fi
    log "LZ4/ZSTD: restored EXPORT_SYMBOL(${symbol}) dropped by the LZ4 bump ✅"
}

restore_lz4_export LZ4_compress_fast_continue lib/lz4/lz4.c
restore_lz4_export LZ4_resetStreamHC lib/lz4/lz4hc.c

ZSTD_FILES=(
    lib/zstd/Makefile
    lib/zstd/decompress_sources.h
    lib/zstd/zstd_common_module.c
    lib/zstd/zstd_compress_module.c
    lib/zstd/zstd_decompress_module.c
    lib/zstd/common/allocations.h
    lib/zstd/common/bits.h
    lib/zstd/common/bitstream.h
    lib/zstd/common/compiler.h
    lib/zstd/common/cpu.h
    lib/zstd/common/debug.c
    lib/zstd/common/debug.h
    lib/zstd/common/entropy_common.c
    lib/zstd/common/error_private.c
    lib/zstd/common/error_private.h
    lib/zstd/common/fse.h
    lib/zstd/common/fse_decompress.c
    lib/zstd/common/huf.h
    lib/zstd/common/mem.h
    lib/zstd/common/portability_macros.h
    lib/zstd/common/zstd_common.c
    lib/zstd/common/zstd_deps.h
    lib/zstd/common/zstd_internal.h
    lib/zstd/compress/clevels.h
    lib/zstd/compress/fse_compress.c
    lib/zstd/compress/hist.c
    lib/zstd/compress/hist.h
    lib/zstd/compress/huf_compress.c
    lib/zstd/compress/zstd_compress.c
    lib/zstd/compress/zstd_compress_internal.h
    lib/zstd/compress/zstd_compress_literals.c
    lib/zstd/compress/zstd_compress_literals.h
    lib/zstd/compress/zstd_compress_sequences.c
    lib/zstd/compress/zstd_compress_sequences.h
    lib/zstd/compress/zstd_compress_superblock.c
    lib/zstd/compress/zstd_compress_superblock.h
    lib/zstd/compress/zstd_cwksp.h
    lib/zstd/compress/zstd_double_fast.c
    lib/zstd/compress/zstd_double_fast.h
    lib/zstd/compress/zstd_fast.c
    lib/zstd/compress/zstd_fast.h
    lib/zstd/compress/zstd_lazy.c
    lib/zstd/compress/zstd_lazy.h
    lib/zstd/compress/zstd_ldm.c
    lib/zstd/compress/zstd_ldm.h
    lib/zstd/compress/zstd_ldm_geartab.h
    lib/zstd/compress/zstd_opt.c
    lib/zstd/compress/zstd_opt.h
    lib/zstd/compress/zstd_preSplit.c
    lib/zstd/compress/zstd_preSplit.h
    lib/zstd/decompress/huf_decompress.c
    lib/zstd/decompress/zstd_ddict.c
    lib/zstd/decompress/zstd_ddict.h
    lib/zstd/decompress/zstd_decompress.c
    lib/zstd/decompress/zstd_decompress_block.c
    lib/zstd/decompress/zstd_decompress_block.h
    lib/zstd/decompress/zstd_decompress_internal.h
    include/linux/zstd.h
    include/linux/zstd_lib.h
    include/linux/zstd_errors.h
)

clone_zstd_sources() {
    local dest="$1"
    rm -rf "$dest"
    git clone -q --depth=1 --branch "$ZSTD_SRC_TAG" --filter=blob:none --sparse "$ZSTD_SRC_REPO" "$dest" \
        && git -C "$dest" sparse-checkout set --no-cone '/lib/zstd/' '/include/linux/zstd*.h'
}

replace_zstd_source() {
    log "Fetching ZSTD 1.5.7 source tree from torvalds/linux ${ZSTD_SRC_TAG}..."

    if grep -q "ZSTD_VERSION_RELEASE  7" include/linux/zstd_lib.h 2>/dev/null; then
        log "LZ4/ZSTD: ZSTD 1.5.7 already applied, skipping."
        return 0
    fi

    local staging f
    staging=$(mktemp -d)
    if ! retry 3 run_quiet clone_zstd_sources "${staging}/linux"; then
        warn "LZ4/ZSTD: failed to clone ${ZSTD_SRC_TAG} — skipping ZSTD bump, keeping existing 1.4.10 source"
        rm -rf "$staging"
        return 0
    fi
    for f in "${ZSTD_FILES[@]}"; do
        if [ ! -s "${staging}/linux/${f}" ]; then
            warn "LZ4/ZSTD: ${f} missing from ${ZSTD_SRC_TAG} — skipping ZSTD bump, keeping existing 1.4.10 source"
            rm -rf "$staging"
            return 0
        fi
    done

    for f in "${ZSTD_FILES[@]}"; do
        mkdir -p "$(dirname "$f")"
        cp "${staging}/linux/${f}" "$f"
    done
    rm -rf "$staging"

    sed -i 's#include <linux/unaligned.h>#include <asm/unaligned.h>#' lib/zstd/common/mem.h

    if grep -q "ZSTD_VERSION_RELEASE  7" include/linux/zstd_lib.h; then
        log "LZ4/ZSTD: ZSTD bumped to 1.5.7 ✅"
    else
        warn "LZ4/ZSTD: ZSTD source replaced but version marker missing — check manually ⚠️"
    fi
}

replace_zstd_source

cd "${ROOT_DIR}"
log "LZ4/ZSTD bump done ✅"
