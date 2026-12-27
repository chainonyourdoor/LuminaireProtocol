# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🧬 KSU — SuSFS Integration
# ======================================================

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.ksu.deinline import deinline_patch
from luminaire.ksu.mirrors import mirror_clone, mirror_clone_url, mirror_susfs_prefix
from luminaire.ksu.quirks import (
    _after_ksu_enable_quirks,
    _remove_blk_include_if_needed,
    _restore_blk_include,
    align_fuse_dirent_hook,
    align_input_hook,
)
from luminaire.ksu.runner import ksu_apply_pinned_commit, ksu_fall_back_to_pin
from luminaire.net import git_remote
from luminaire.patch import apply_patch, gki_defconfig_enable, patch_is_applied
from luminaire.proc import fail, log, ok, skip, warn


def apply_susfs(ctx: BuildContext) -> None:
    ksu_dir = ctx.ksu_dir or (ctx.kernel_src / "KernelSU")
    token = ctx.kernel_variant.lower()
    meta = ctx.features.feature_meta("ksu", token)
    susfs_cfg = meta.get("susfs", {})
    susfs_mode = str(susfs_cfg.get("mode", "builtin"))
    branch_suffix = str(susfs_cfg.get("branch_suffix", ""))
    inline_kconfig = str(susfs_cfg.get("inline_kconfig", ""))

    susfs_dir = Path("/tmp/susfs4ksu")
    susfs_key = f"susfs_{token}"
    susfs_ref = os.environ.get(f"SUSFS_{ctx.kernel_variant}_REF", "")
    susfs_branch = f"gki-{ctx.android_version}-{ctx.kernel_version}{branch_suffix}"

    if meta.get("mirror", {}).get("susfs_key") and not susfs_ref:
        warn(f"SuSFS+{meta.get('name', ctx.kernel_variant)}: no pin resolved — build will likely fail")

    shutil.rmtree(susfs_dir, ignore_errors=True)
    if susfs_ref:
        if not mirror_clone(susfs_key, susfs_dir, susfs_ref, ctx.features):
            fallback = ksu_fall_back_to_pin(ctx, susfs_key, susfs_dir)
            if not fallback or not mirror_clone(susfs_key, susfs_dir, fallback, ctx.features):
                fail(f"SuSFS: {susfs_ref} not found on the mirror!")
    else:
        log(f"Cloning SuSFS ({susfs_branch}) from the mirror...")
        prefix = mirror_susfs_prefix(susfs_key, ctx.features, ctx.kernel_version)
        if git_remote(
            "clone", "-q", "--depth=1", "-b", f"{prefix}{susfs_branch}", mirror_clone_url(susfs_key, ctx.features), str(susfs_dir)
        ).returncode != 0:
            fail("SuSFS clone failed!")

    try:
        log("Copying SuSFS source files...")
        shutil.copy2(susfs_dir / "kernel_patches" / "fs" / "susfs.c", ctx.kernel_src / "fs" / "susfs.c")
        shutil.copy2(susfs_dir / "kernel_patches" / "include" / "linux" / "susfs.h", ctx.kernel_src / "include" / "linux" / "susfs.h")
        shutil.copy2(susfs_dir / "kernel_patches" / "include" / "linux" / "susfs_def.h", ctx.kernel_src / "include" / "linux" / "susfs_def.h")
        ok("SuSFS source files copied")

        log("Applying SuSFS kernel patch...")
        kernel_patch = susfs_dir / "kernel_patches" / f"50_add_susfs_in_gki-{ctx.android_version}-{ctx.kernel_version}.patch"
        deinlined = susfs_mode == "deinlined"
        if deinlined:
            deinlined_patch = susfs_dir / "kernel_patches" / "deinlined.patch"
            deinline_patch(kernel_patch, deinlined_patch)
            kernel_patch = deinlined_patch

        if patch_is_applied(kernel_patch, ctx.kernel_src, ("--fuzz=3",)):
            skip("SuSFS kernel patch already applied")
        else:
            blk_removed = _remove_blk_include_if_needed(ctx, kernel_patch)
            apply_patch("SuSFS kernel", kernel_patch, ctx.kernel_src, fuzz=3)
            if blk_removed:
                _restore_blk_include(ctx)

        if deinlined:
            extras_key = str(meta.get("extras", {}).get("key", f"{token}_kow"))
            ksu_apply_pinned_commit(ctx, extras_key, 0, f"SuSFS de-inlined ({ctx.kernel_variant})")
            _after_ksu_enable_quirks(ctx, ksu_dir)
        elif susfs_mode == "enable_patch":
            local_enable = ctx.features.feature_dir("ksu", token) / "patches" / f"10_enable_susfs_for_{token}.patch"
            ksu_patch = local_enable if local_enable.is_file() else (susfs_dir / "kernel_patches" / "KernelSU" / "10_enable_susfs_for_ksu.patch")
            apply_patch(f"SuSFS 10_enable ({ctx.kernel_variant})", ksu_patch, ksu_dir, fuzz=3)
            _after_ksu_enable_quirks(ctx, ksu_dir)

        align_input_hook(ksu_dir)
        align_fuse_dirent_hook(ctx.kernel_src, ksu_dir)
    finally:
        shutil.rmtree(susfs_dir, ignore_errors=True)

    ksu_kconfig = ksu_dir / "kernel" / "Kconfig"
    kc_text = ksu_kconfig.read_text(encoding="utf-8", errors="replace") if ksu_kconfig.is_file() else ""
    if not re.search(r"^config KSU_SUSFS$", kc_text, re.M):
        fail(f"SuSFS: KSU_SUSFS Kconfig symbol missing in {ctx.kernel_variant}!")
    ok("KSU_SUSFS Kconfig declaration verified")

    log("Enabling SuSFS configs...")
    gki_defconfig_enable(
        ctx,
        "CONFIG_KSU_SUSFS",
        "CONFIG_KSU_SUSFS_SUS_PATH",
        "CONFIG_KSU_SUSFS_SUS_MOUNT",
        "CONFIG_KSU_SUSFS_SUS_KSTAT",
        "CONFIG_KSU_SUSFS_SPOOF_UNAME",
        "CONFIG_KSU_SUSFS_ENABLE_LOG",
        "CONFIG_KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS",
        "CONFIG_KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG",
        "CONFIG_KSU_SUSFS_OPEN_REDIRECT",
        "CONFIG_KSU_SUSFS_SUS_MAP",
    )

    if re.search(r"^config KSU_SUSFS_PRIORITY_UID_FILTER$", kc_text, re.M):
        gki_defconfig_enable(ctx, "CONFIG_KSU_SUSFS_PRIORITY_UID_FILTER")
    else:
        warn(f"SuSFS: {ctx.kernel_variant} has no priority uid filter support — 9/10 features")

    if inline_kconfig:
        sym = inline_kconfig.removeprefix("CONFIG_")
        if re.search(rf"^config {re.escape(sym)}$", kc_text, re.M):
            gki_defconfig_enable(ctx, inline_kconfig)
            ok(f"{meta.get('name', ctx.kernel_variant)} hook backend: SuSFS inline")
        else:
            warn(f"SuSFS: {meta.get('name', ctx.kernel_variant)} has no inline hook backend — staying on tracepoint")

    ok("SuSFS integrated")
