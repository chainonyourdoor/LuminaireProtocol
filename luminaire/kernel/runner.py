# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# ⚙️ KERNEL — Feature, Addon, Device & KaBI Runner
# ======================================================

from __future__ import annotations

import os
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.patch import apply_patch, gki_defconfig_enable, resolve_versioned_patch, scan_patch_rejects
from luminaire.proc import fail, group, log, warn
from luminaire.registry import load_feature_module


def extract_patch_version(patch_file: Path, prefix: str) -> str:
    stem = patch_file.stem
    return stem.removeprefix(f"{prefix}-") if stem.startswith(f"{prefix}-") else stem


def _run_declarative_patch(ctx: BuildContext, feature: str, meta: dict, feature_dir: Path) -> None:
    label = meta.get("name", feature)
    pattern = meta.get("patch_pattern", "*.patch")
    patch = resolve_versioned_patch(feature_dir / "patches", ctx.kernel_version, pattern)
    fuzz = meta.get("fuzz")
    log(f"Applying {label} ({patch.name})...")
    apply_patch(label, patch, ctx.kernel_src, fuzz=fuzz)
    configs = list(meta.get("defconfig", []))
    if configs:
        gki_defconfig_enable(ctx, *configs)
    version_prefix = meta.get("version_prefix", "")
    if version_prefix:
        ctx.patch_versions[feature] = extract_patch_version(patch, version_prefix)
    log(f"{label} integrated ✅")


def run_patches(ctx: BuildContext) -> None:
    with group("✨ Patches"):
        for feature in ctx.features.tokens("patches"):
            if ctx.features.device_disables("patches", feature):
                warn(f"Patch '{feature}' is disabled for this device — skipping.")
                ctx.skipped_patches.append(feature)
                continue
            if not ctx.features.supports_version("patches", feature, ctx.kernel_version):
                warn(
                    f"Patch '{feature}' isn't backported for kernel {ctx.kernel_version} yet — skipping "
                    "(always-on, not a user toggle; shows as N/A in the release caption, not a Disable)."
                )
                ctx.skipped_patches.append(feature)
                continue
            feature_dir = ctx.features.feature_dir("patches", feature)
            meta = ctx.features.feature_meta("patches", feature)
            mod = load_feature_module(feature_dir)
            if mod is not None and hasattr(mod, "apply"):
                mod.apply(ctx, feature_dir)
            else:
                _run_declarative_patch(ctx, feature, meta, feature_dir)
            ctx.applied_patches.append(feature)


def _apply_device_patch(ctx: BuildContext, device: str, feature: str, meta: dict) -> None:
    patch_dir = ctx.root_dir / "devices" / device / "patches" / feature
    if meta.get("kleaf_only") and ctx.build_system != "KLEAF":
        log(f"Device patch '{feature}' is Kleaf-only — skipping")
        return
    if feature == "banner" and ctx.build_system != "KLEAF":
        log("Banner: linker string already cleaned by compiler_string core — skipping")
        return

    patch_files = sorted(patch_dir.glob("*.patch"))
    if not patch_files:
        fail(f"Device patch '{feature}' is listed in devices/{device}/device.json but no .patch file exists in {patch_dir}")
    for pf in patch_files:
        apply_patch(meta.get("name", feature), pf, ctx.kernel_src, fuzz=0)

    configs = list(meta.get("configs", []))
    if feature == "bypasscharging" and "CONFIG_MCA_BYPASS" not in configs:
        configs.append("CONFIG_MCA_BYPASS")
    if configs:
        gki_defconfig_enable(ctx, *configs)


def run_device(ctx: BuildContext) -> None:
    device = ctx.features.device_name
    if not device:
        return
    with group(f"📱 Device ({device})"):
        os.environ["DEVICE_NAME"] = device
        for feature, meta in ctx.features.device_patches().items():
            versions = meta.get("versions", [])
            if ctx.kernel_version not in versions:
                warn(f"Device patch '{feature}' isn't available for kernel {ctx.kernel_version} — skipping.")
                ctx.skipped_patches.append(feature)
                continue
            _apply_device_patch(ctx, device, feature, meta)
            if not meta.get("hidden", False):
                ctx.applied_patches.append(feature)


def run_addons(ctx: BuildContext) -> None:
    if not ctx.addons_requested:
        return
    ordered = ctx.features.tokens("addons")
    requested_set = set(ctx.addons_requested)

    with group("⚡ Addons"):
        for addon in ordered:
            if addon not in requested_set:
                continue
            if ctx.features.device_disables("addons", addon):
                warn(f"Addon '{addon}' is disabled for this device — skipping (shows as N/A in the release caption).")
                ctx.skipped_addons.append(addon)
                continue
            if not ctx.features.supports_version("addons", addon, ctx.kernel_version):
                warn(f"Addon '{addon}' isn't backported for kernel {ctx.kernel_version} yet — skipping (shows as N/A, not Disable, in the release caption).")
                ctx.skipped_addons.append(addon)
                continue
            feature_dir = ctx.features.feature_dir("addons", addon)
            mod = load_feature_module(feature_dir)
            if mod is None or not hasattr(mod, "apply"):
                fail(f"Addon '{addon}' has no apply() entrypoint in {feature_dir / 'apply.py'}")
            if mod.apply(ctx, feature_dir):
                ctx.applied_addons.append(addon)
            else:
                ctx.skipped_addons.append(addon)

        for selected in ctx.addons_requested:
            if selected not in ordered:
                warn(f"Addon '{selected}' is not discovered under features/addons/ — ignored.")


def apply_kabi_patches(ctx: BuildContext) -> None:
    for name in ctx.features.kabi_patches(ctx.kernel_version):
        patch = ctx.root_dir / "kernel" / "kabi" / f"{name}.patch"
        if not patch.is_file():
            fail(f"KaBI patch missing: {name}.patch")
        apply_patch(f"KaBI {patch.name}", patch, ctx.kernel_src, fuzz=3)
    scan_patch_rejects(ctx.kernel_src)
