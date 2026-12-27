# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.ksu.mirrors import mirror_branch_commit_count
from luminaire.ksu.runner import ksu_apply_pinned_commit, ksu_integrate, ksu_publish_version, ksu_resolve_tag
from luminaire.patch import gki_defconfig_enable
from luminaire.net import http_fetch_text
from luminaire.proc import fail, ok, run, skip, warn

SETUP_SCRIPT_URL = "https://raw.githubusercontent.com/midori01/gki_ksu_workflow/main/.github/scripts/setup_ksu.sh"
VERSION_BASE = 30999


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

    script_text = http_fetch_text(SETUP_SCRIPT_URL)
    if not re.search(r"^#!", script_text, re.M):
        fail("MidoriSU: setup_ksu.sh looks invalid (no shebang)!")
    timeout = int(os.environ.get("UPSTREAM_SETUP_TIMEOUT", "120"))
    try:
        proc = run(
            ["bash"],
            cwd=ctx.kernel_src,
            env={"KSU_VERSION": ctx.ksu_version_code},
            input_text=script_text,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        fail(f"MidoriSU: setup_ksu.sh timed out after {timeout}s!")
    if proc.returncode != 0:
        fail("MidoriSU: setup_ksu.sh failed!")
    ok("MidoriSU: manager and version configured")

    ksu_apply_pinned_commit(ctx, "midorisu_kow", 2, "MidoriSU extras (temp fix)")
    ksu_apply_pinned_commit(ctx, "midorisu_kow", 1, "MidoriSU extras")
    skip("Branding: MidoriSU ships its own manager identity")
    ksu_publish_version(ctx)
    gki_defconfig_enable(ctx, "CONFIG_KSU")
    ok("MidoriSU ready")
