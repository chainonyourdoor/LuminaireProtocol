# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

import os
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.ksu.runner import ksu_integrate, ksu_publish_version, ksu_resolve_tag
from luminaire.patch import gki_defconfig_enable
from luminaire.proc import log


def apply(ctx: BuildContext, _feature_dir: Path) -> None:
    ksu_integrate(ctx, "KernelSU", os.environ.get("KSU_REF", ""), "ksu", ctx.kernel_src / "KernelSU")
    log("Branding skipped (official KernelSU exposes no version-tag string) ✅")
    ksu_resolve_tag(ctx, "v0.9.5")
    ksu_publish_version(ctx)
    gki_defconfig_enable(ctx, "CONFIG_KSU")
    log("KernelSU ready ✅")
