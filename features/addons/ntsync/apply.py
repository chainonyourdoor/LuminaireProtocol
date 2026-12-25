# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

from pathlib import Path

from luminaire.context import BuildContext
from luminaire.patch import apply_remote_patch, gki_defconfig_enable
from luminaire.proc import log, ok

NTSYNC_PATCHES_BASE = "https://github.com/WildKernels/kernel_patches/raw/main/common/ntsync"


def apply(ctx: BuildContext, _feature_dir: Path) -> bool:
    compat = f"ntsync_compat_{ctx.android_version}-{ctx.kernel_version}.patch"
    driver_src = ctx.kernel_src / "drivers" / "misc" / "ntsync.c"
    if driver_src.is_file() and "ntsync_perm_work" not in driver_src.read_text(errors="replace"):
        driver_src.unlink(missing_ok=True)
        (ctx.kernel_src / "include" / "uapi" / "linux" / "ntsync.h").unlink(missing_ok=True)
        log("NTSync: in-tree driver removed, replaced by the base patch")

    log(f"Applying NTSync patches (base + {compat})...")
    for patch_file in ("ntsync_base.patch", compat):
        apply_remote_patch(f"NTSync ({patch_file})", f"{NTSYNC_PATCHES_BASE}/{patch_file}", ctx.kernel_src, fuzz=3)

    gki_defconfig_enable(ctx, "CONFIG_NTSYNC")
    ok("NTSync: integrated")
    return True
