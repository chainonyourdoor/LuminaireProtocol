#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🔑 ROOT SOLUTION — Shared Steps
# ======================================================
# Steps every variant in variants/ runs: mirror clone, wiring, version, configs

source "${ROOT_DIR}/kernel/ksu/checkpoint/mirrors.sh"

ksu_patcher() {
    python3 "${ROOT_DIR}/kernel/ksu/variants/${KERNEL_VARIANT,,}/$1" "${@:2}"
}

ksu_fall_back_to_pin() {
    local key="$1" ref_var="${1^^}_REF" candidate_var="CANDIDATE_${1^^}" pin
    [ "${!candidate_var:-false}" = "true" ] || return 1
    pin="$(jq -r ".${key}.pin // empty" "${ROOT_DIR}/kernel/ksu/manifests/$(resolve_android_version)-${KERNEL_VERSION}.json")"
    [ -n "$pin" ] || return 1
    warn "${key}: candidate ${!ref_var:0:12} unreachable — falling back to pin ${pin:0:12}"
    rm -rf "$KSU_DIR"
    export "${ref_var}=${pin}" "${candidate_var}=false"
    github_env "$ref_var" "$pin"
    github_env "$candidate_var" "false"
}

ksu_wire() {
    local driver_dir driver_makefile driver_kconfig
    for driver_dir in "${KERNEL_SRC}/common/drivers" "${KERNEL_SRC}/drivers" "${KERNEL_SRC}/aosp/drivers"; do
        [ -d "$driver_dir" ] && break
        driver_dir=""
    done
    [ -n "$driver_dir" ] || error "KernelSU: drivers/ directory not found!"
    [ -d "${KSU_DIR}/kernel" ] || error "KernelSU: $(basename "$KSU_DIR")/kernel not found!"
    driver_makefile="${driver_dir}/Makefile"
    driver_kconfig="${driver_dir}/Kconfig"

    ln -sfn "$(realpath --relative-to="$driver_dir" "${KSU_DIR}/kernel")" "${driver_dir}/kernelsu"
    grep -q "kernelsu" "$driver_makefile" \
        || printf '\nobj-$(CONFIG_KSU) += kernelsu/\n' >> "$driver_makefile"
    grep -q 'source "drivers/kernelsu/Kconfig"' "$driver_kconfig" \
        || sed -i '/endmenu/i source "drivers/kernelsu/Kconfig"' "$driver_kconfig"

    [ -L "${driver_dir}/kernelsu" ] && [ -e "${driver_dir}/kernelsu/Kconfig" ] \
        && grep -q "kernelsu" "$driver_makefile" \
        && grep -q 'source "drivers/kernelsu/Kconfig"' "$driver_kconfig" \
        || error "KernelSU: driver wiring failed!"
}
ksu_integrate() {
    local name="$1" ref="$2" key="$3" pinned_var="${3^^}_REF"
    log "Integrating ${name}..."
    cd "$KERNEL_SRC"
    if ! mirror_clone "$key" "$KSU_DIR" "$ref"; then
        ksu_fall_back_to_pin "$key" || error "${name}: ${ref:0:12} not found on the mirror!"
        ref="${!pinned_var}"
        mirror_clone "$key" "$KSU_DIR" "$ref" || error "${name}: pin ${ref:0:12} not found on the mirror!"
    fi
    ksu_wire
    verify_pinned_ref "$name" "$KSU_DIR" "$ref"
    mirror_restore_base "$key" "$KSU_DIR"
    cd "$ROOT_DIR"
    log "${name} integrated ✅"
}
ksu_resolve_tag() {
    local default_tag="$1" rev="${2:-HEAD}"
    KSU_TAG_NAME=$(git -C "$KSU_DIR" describe --tags --exclude "retired/*" --abbrev=0 "$rev" 2>/dev/null || echo "$default_tag")
}

ksu_publish_version() {
    KSU_UAPI_VERSION="$(ksu_uapi_version "$KSU_DIR")"
    VARIANT_VERSION_DISPLAY="$(format_ksu_version "$KSU_TAG_NAME" "${KSU_VERSION_CODE:-}" "$KSU_UAPI_VERSION")"
    log "Version: ${VARIANT_VERSION_DISPLAY}"
}

ksu_apply_pinned_commit() {
    local key="$1" offset="$2" label="$3" ref_var="${1^^}_REF"
    local ref="${!ref_var:-}" suffix="" patch_file
    [ -n "$ref" ] || error "${label}: no ${key} ref resolved!"
    [ "$offset" -eq 0 ] || suffix="~${offset}"
    patch_file="$(mktemp)"
    mirror_commit_patch "$key" "$ref" "$offset" > "$patch_file" \
        || error "${label}: failed to read ${ref:0:12}${suffix} from the mirror!"
    [ -s "$patch_file" ] || error "${label}: ${ref:0:12}${suffix} patch is empty!"
    log "${label}: ${ref:0:12}${suffix} from mirror"
    apply_patch "$label" "$patch_file" "$KSU_DIR" --fuzz=3
    rm -f "$patch_file"
}

ksu_enable_configs() {
    log "Enabling KSU configs..."
    gki_defconfig_enable "$@"
    log "Configs enabled ✅"
}
