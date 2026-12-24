# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

import re
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.patch import gki_defconfig_enable, run_upstream_setup
from luminaire.proc import log, warn


def apply(ctx: BuildContext, _feature_dir: Path) -> bool:
    ref = "master"
    url = f"https://raw.githubusercontent.com/maxsteeel/nomount/refs/heads/{ref}/kernel/setup.sh"
    fs_dir = ctx.kernel_src / "fs"
    if not fs_dir.is_dir():
        alt = ctx.kernel_src / "common" / "fs"
        if alt.is_dir():
            fs_dir = alt
        else:
            warn(f"NoMount: fs/ directory not found under {ctx.kernel_src} — skipping")
            return False

    log("Integrating NoMount (built-in)...")
    if not run_upstream_setup("NoMount", url, ctx.kernel_src, ref, required=False):
        warn("NoMount setup script failed — skipping")
        return False

    makefile_ok = (fs_dir / "Makefile").is_file() and "nomount" in (fs_dir / "Makefile").read_text(errors="replace")
    kconfig_ok = (fs_dir / "Kconfig").is_file() and 'source "fs/nomount/Kconfig"' in (fs_dir / "Kconfig").read_text(errors="replace")
    if not (fs_dir / "nomount").is_symlink() or not makefile_ok or not kconfig_ok:
        warn("NoMount integration incomplete — kernel will build without NoMount")
        return False
    log("NoMount integrated ✅")

    log("Enabling NoMount config...")
    gki_defconfig_enable(ctx, "CONFIG_NOMOUNT")

    prop = ctx.kernel_src / "NoMount" / "module" / "module.prop"
    if prop.is_file():
        m = re.search(r"^version=(.+)$", prop.read_text(errors="replace"), re.M)
        if m:
            ver = m.group(1).strip()
            ctx.addon_versions["nomount"] = ver
            log(f"NoMount version: {ver}")

    log("NoMount setup done ✅")
    return True
