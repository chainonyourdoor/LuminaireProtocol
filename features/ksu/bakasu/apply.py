# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

import os
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.ksu.runner import ksu_integrate, ksu_publish_version, ksu_resolve_tag
from luminaire.patch import gki_defconfig_enable, read_snippet, replace_anchors
from luminaire.proc import ok, skip

FEATURE_DIR = Path(__file__).resolve().parent


def _patch_branding(kbuild: Path) -> None:
    version_line = "KSU_VERSION_FULL := $(subst %KSU_VERSION%,$(KSU_VERSION),$(KSU_VERSION_FULL))"
    edits = (
        (version_line, version_line + "\nKSU_VERSION_FULL := $(KSU_TAG_NAME) Luminaire", "VERSION_FULL"),
        (
            'ccflags-y += -DKSU_VERSION_FULL=\\"$(KSU_VERSION_FULL)\\"',
            """ccflags-y += -DKSU_VERSION_FULL='"$(KSU_VERSION_FULL)"'""",
            "ccflags VERSION_FULL",
        ),
    )
    if not replace_anchors(kbuild, "BakaSU branding", edits, marker="KSU_VERSION_FULL := $(KSU_TAG_NAME) Luminaire"):
        skip("Branding: already applied")
        return
    ok("Branding applied")


def _patch_multimanager(sign_path: Path, apk_path: Path) -> None:
    sign_anchor = (
        "// KOWX712/KernelSU\n"
        "#define EXPECTED_SIZE_KOWX712 0x375\n"
        '#define EXPECTED_HASH_KOWX712 "484fcba6e6c43b1fb09700633bf2fb4758f13cb0b2f4457b80d075084b26c588"'
    )
    signatures = read_snippet(FEATURE_DIR, "manager_signatures.h")
    replace_anchors(
        sign_path,
        "BakaSU multi-manager",
        ((sign_anchor, f"{sign_anchor}\n\n{signatures}", "KOWX712 signature"),),
        marker="EXPECTED_SIZE_KSUNEXT",
    )

    apk_entry = "    { EXPECTED_SIZE_KOWX712, EXPECTED_HASH_KOWX712 }, // KOWX712/KernelSU\n"
    apk_entries = (
        "    { EXPECTED_SIZE_KSUNEXT, EXPECTED_HASH_KSUNEXT }, // rifsxd/KernelSU-Next\n"
        "    { EXPECTED_SIZE_MAMBOSU, EXPECTED_HASH_MAMBOSU }, // rapli/MamboSU\n"
        "    { EXPECTED_SIZE_VORTEXSU, EXPECTED_HASH_VORTEXSU }, // vortexsu/VortexSU\n"
        "    { EXPECTED_SIZE_WILDKSU, EXPECTED_HASH_WILDKSU }, // twj/WildKSU\n"
    )
    replace_anchors(
        apk_path,
        "BakaSU multi-manager",
        ((f"{apk_entry}#ifdef EXPECTED_SIZE", f"{apk_entry}{apk_entries}#ifdef EXPECTED_SIZE", "signature table"),),
        marker="EXPECTED_SIZE_KSUNEXT",
    )
    ok("Multi-manager patched")


def _patch_ksunext_compat(dispatch_path: Path) -> None:
    edits = (
        ("// 101. HOOK_TYPE - Get hook type", read_snippet(FEATURE_DIR, "compat_handlers.c"), "handler"),
        ("    // downstream begin", read_snippet(FEATURE_DIR, "compat_table.c"), "IOCTL table"),
    )
    if not replace_anchors(dispatch_path, "BakaSU KSU-Next compat", edits, marker="ksunext_compat"):
        skip("dispatch.c: already patched")
        return
    ok("KSU-Next compat patched")


def apply(ctx: BuildContext, _feature_dir: Path) -> None:
    ksu_dir = ctx.kernel_src / "KernelSU"
    ksu_integrate(ctx, "BakaSU", os.environ.get("BAKASU_REF", ""), "bakasu", ksu_dir)
    _patch_branding(ksu_dir / "kernel" / "Kbuild")
    ksu_resolve_tag(ctx, "v4.1.0")
    ksu_publish_version(ctx)
    _patch_multimanager(ksu_dir / "kernel" / "manager" / "manager_sign.h", ksu_dir / "kernel" / "manager" / "apk_sign.c")
    _patch_ksunext_compat(ksu_dir / "kernel" / "supercall" / "dispatch.c")
    gki_defconfig_enable(ctx, "CONFIG_KSU")
    ok("BakaSU ready")
