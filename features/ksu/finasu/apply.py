# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

import os
import re
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.ksu.runner import ksu_integrate, ksu_publish_version, ksu_resolve_tag
from luminaire.patch import gki_defconfig_enable
from luminaire.proc import fail, log

MANAGER_SIGNATURE_SIZE = "0x2cc"
MANAGER_SIGNATURE_HASH = "2d89b50aaf1db013c2b6738f973f48b62ea21a3a8d7216bfec3521065d448458"


def apply(ctx: BuildContext, _feature_dir: Path) -> None:
    ksu_dir = ctx.kernel_src / "FinaSU"
    ksu_integrate(ctx, "FinaSU", os.environ.get("FINASU_REF", ""), "finasu", ksu_dir)
    kbuild = ksu_dir / "kernel" / "Kbuild"
    text = kbuild.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"^KSU_EXPECTED_SIZE := .*$", f"KSU_EXPECTED_SIZE := {MANAGER_SIGNATURE_SIZE}", text, flags=re.M)
    text = re.sub(r"^KSU_EXPECTED_HASH := .*$", f"KSU_EXPECTED_HASH := {MANAGER_SIGNATURE_HASH}", text, flags=re.M)
    kbuild.write_text(text, encoding="utf-8")
    if f"KSU_EXPECTED_SIZE := {MANAGER_SIGNATURE_SIZE}" not in text or f"KSU_EXPECTED_HASH := {MANAGER_SIGNATURE_HASH}" not in text:
        fail("FinaSU manager signature patch failed!")
    log("Manager signature set to FinaSU release key ✅")
    log("Branding skipped (FinaSU exposes no Luminaire version field) ✅")
    ksu_resolve_tag(ctx, "v0.1.0")
    ksu_publish_version(ctx)
    gki_defconfig_enable(ctx, "CONFIG_KSU")
    log("FinaSU ready ✅")
