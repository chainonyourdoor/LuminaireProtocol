# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

from pathlib import Path

from luminaire.context import BuildContext
from luminaire.patch import apply_remote_patch, gki_defconfig_enable, kconfig_add_source
from luminaire.net import github_api_json
from luminaire.proc import fail, log, ok, warn

RKPVB_PATCH_URL = "https://raw.githubusercontent.com/midori01/gki_ksu_workflow/main/.github/patches/rkpvb.patch"
RKPSCOPE_REPO = "midori01/RkpScope"


def apply(ctx: BuildContext, _feature_dir: Path) -> bool:
    log("Integrating RKP Boot State Green (rkpvb)...")
    apply_remote_patch("RKPVB", RKPVB_PATCH_URL, ctx.kernel_src, fuzz=0)

    misc_dir = ctx.kernel_src / "drivers" / "misc"
    misc_mk = misc_dir / "Makefile"
    mk_text = misc_mk.read_text(encoding="utf-8", errors="replace")
    if "CONFIG_RKPVB" not in mk_text:
        misc_mk.write_text(mk_text.rstrip("\n") + "\nobj-$(CONFIG_RKPVB) += rkpvb/\n", encoding="utf-8")

    misc_kc = misc_dir / "Kconfig"
    kconfig_add_source(misc_kc, "drivers/misc/rkpvb/Kconfig", "RKPVB")

    if (
        not (misc_dir / "rkpvb" / "rkpvb.c").is_file()
        or "CONFIG_RKPVB" not in misc_mk.read_text(errors="replace")
        or 'source "drivers/misc/rkpvb/Kconfig"' not in misc_kc.read_text(errors="replace")
    ):
        fail("RKPVB integration incomplete!")

    gki_defconfig_enable(ctx, "CONFIG_RKPVB")
    tag = ""
    try:
        rel = github_api_json(f"https://api.github.com/repos/{RKPSCOPE_REPO}/releases/latest")
        tag = str(rel.get("tag_name", "")).strip()
        if tag:
            ctx.addon_versions["rkpvb"] = tag
    except Exception:
        warn("RKPVB: couldn't fetch RkpScope latest release tag — falling back to Enable badge")
    ok(f"RKPVB: integrated{f' (RkpScope {tag})' if tag else ''}")
    return True
