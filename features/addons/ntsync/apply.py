# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

from pathlib import Path

from luminaire.context import BuildContext
from luminaire.patch import apply_patch, apply_remote_patch, gki_defconfig_enable, resolve_versioned_patch
from luminaire.proc import log

NTSYNC_PATCHES_BASE = "https://github.com/WildKernels/kernel_patches/raw/main/common/ntsync"


def apply(ctx: BuildContext, feature_dir: Path) -> bool:
    local_patch = resolve_versioned_patch(feature_dir / "patches", ctx.kernel_version, "ntsync-mainline.patch")
    if local_patch.is_file():
        log(f"🪟 Applying NTSync mainline patch (local {ctx.kernel_version})...")
        apply_patch("NTSync", local_patch, ctx.kernel_src, fuzz=0)
    else:
        compat = f"ntsync_compat_{ctx.android_version}-{ctx.kernel_version}.patch"
        driver_src = ctx.kernel_src / "drivers" / "misc" / "ntsync.c"
        if driver_src.is_file() and "ntsync_perm_work" not in driver_src.read_text(errors="replace"):
            driver_src.unlink(missing_ok=True)
            (ctx.kernel_src / "include" / "uapi" / "linux" / "ntsync.h").unlink(missing_ok=True)
            log("NTSync: in-tree driver removed, replaced by the base patch")

        log(f"🪟 Applying NTSync patches (base + {compat})...")
        for patch_file in ("ntsync_base.patch", compat):
            apply_remote_patch(f"NTSync ({patch_file})", f"{NTSYNC_PATCHES_BASE}/{patch_file}", ctx.kernel_src)

    gki_defconfig_enable(ctx, "CONFIG_NTSYNC")
    log("NTSync driver integrated ✅")
    return True
