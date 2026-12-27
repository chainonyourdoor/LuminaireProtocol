# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

from pathlib import Path

from luminaire.context import BuildContext
from luminaire.patch import gki_defconfig_enable, run_upstream_setup
from luminaire.proc import fail, log, ok


def apply(ctx: BuildContext, _feature_dir: Path) -> None:
    log("Setting up Baseband Guard (BBG)...")
    run_upstream_setup("BBG", "https://raw.githubusercontent.com/vc-teahouse/Baseband-guard/main/setup.sh", ctx.kernel_src)
    if not (ctx.kernel_src / "security" / "baseband-guard").is_symlink():
        fail("BBG: inject failed — security/baseband-guard symlink not found!")
    gki_defconfig_enable(ctx, "CONFIG_BBG")
    if "baseband_guard" not in ctx.lsm_append:
        ctx.lsm_append.append("baseband_guard")
    ok("BBG: integrated (CONFIG_LSM deferred to defconfig)")
