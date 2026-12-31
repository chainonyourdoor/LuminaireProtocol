# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

import os
import re
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.ksu.mirrors import mirror_branch_commit_count, mirror_branch_file
from luminaire.ksu.runner import ksu_apply_pinned_commit, ksu_integrate, ksu_publish_version, ksu_resolve_tag
from luminaire.patch import gki_defconfig_enable
from luminaire.proc import fail, ok, skip, warn

MANAGER_VARIABLES = ("KSU_PACKAGE_NAME", "KSU_EXPECTED_SIZE", "KSU_EXPECTED_HASH")
VERSION_BASE = 30999


def _manager_identity(ctx: BuildContext) -> dict[str, str]:
    source = mirror_branch_file("midorisu_kow", "kernel/Kbuild", ctx.features)
    identity = {}
    for name in MANAGER_VARIABLES:
        match = re.search(rf"^{name}\s*[:?]?=\s*(\S+)", source, re.M)
        if not match:
            fail(f"MidoriSU: {name} not found in the upstream Kbuild!")
        identity[name] = match.group(1)
    return identity


def _configure_kbuild(kbuild: Path, identity: dict[str, str], version_code: str) -> None:
    text = kbuild.read_text(encoding="utf-8", errors="replace")
    for name, value in identity.items():
        text, count = re.subn(rf"^{name}\s*[:?]?=.*$", f"{name} := {value}", text, flags=re.M)
        if not count:
            fail(f"MidoriSU: {name} not found in the KowSU Kbuild!")
    text, count = re.subn(r"^ccflags-y \+= -DKSU_VERSION=.*$", f"ccflags-y += -DKSU_VERSION={version_code}", text, flags=re.M)
    if not count:
        fail("MidoriSU: -DKSU_VERSION flag not found!")
    kbuild.write_text(text, encoding="utf-8")


def apply(ctx: BuildContext, _feature_dir: Path) -> None:
    ksu_dir = ctx.kernel_src / "KernelSU"
    ksu_integrate(ctx, "MidoriSU", os.environ.get("MIDORISU_REF", ""), "midorisu", ksu_dir)
    count_str = mirror_branch_commit_count("midorisu_kow", ctx.features)
    if not count_str.isdigit():
        warn(f"MidoriSU: commit count unavailable — version code falls back to {VERSION_BASE}")
        count = 0
    else:
        count = int(count_str)
    ctx.ksu_version_code = str(VERSION_BASE + count)
    ksu_resolve_tag(ctx, "v0.1.0")

    _configure_kbuild(ksu_dir / "kernel" / "Kbuild", _manager_identity(ctx), ctx.ksu_version_code)
    ok("MidoriSU: manager and version configured")

    ksu_apply_pinned_commit(ctx, "midorisu_kow", 1, "MidoriSU extras")
    skip("Branding: MidoriSU ships its own manager identity")
    ksu_publish_version(ctx)
    gki_defconfig_enable(ctx, "CONFIG_KSU")
    ok("MidoriSU ready")
