# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🩹 SUSFS — Version Quirks & Compat Guards
# ======================================================

from __future__ import annotations

from pathlib import Path

from luminaire.context import BuildContext
from luminaire.proc import fail, log

STATX_GETATTR = "\terror = vfs_getattr(&path, stat, request_mask, flags);\n"
STATX_ERROR_CHECK = "\tif (error)\n\t\tgoto out_path;\n"


def strip_statx_error_check(ctx: BuildContext, kernel_patch: Path) -> bool:
    if ctx.kernel_version not in ("5.10", "5.15"):
        return False
    stat_c = ctx.kernel_src / "fs" / "stat.c"
    if not stat_c.is_file():
        return False
    text = stat_c.read_text(encoding="utf-8", errors="replace")
    block = STATX_GETATTR + STATX_ERROR_CHECK
    if block not in text:
        return False
    patch_context = "".join(f" {line}\n" for line in block.splitlines())
    if patch_context in kernel_patch.read_text(encoding="utf-8", errors="replace"):
        return False
    log("Pre-patch: lifting the vfs_getattr error check in stat.c for context match...")
    stat_c.write_text(text.replace(block, STATX_GETATTR, 1), encoding="utf-8")
    return True


def restore_statx_error_check(ctx: BuildContext) -> None:
    stat_c = ctx.kernel_src / "fs" / "stat.c"
    log("Post-patch: restoring the vfs_getattr error check in stat.c...")
    text = stat_c.read_text(encoding="utf-8", errors="replace")
    if STATX_GETATTR not in text:
        fail("SuSFS: failed to restore the vfs_getattr error check in stat.c — anchor changed upstream!")
    stat_c.write_text(text.replace(STATX_GETATTR, STATX_GETATTR + STATX_ERROR_CHECK, 1), encoding="utf-8")


def _after_ksu_enable_quirks(ctx: BuildContext, ksu_dir: Path) -> None:
    if ctx.kernel_version == "6.6":
        kbuild = ksu_dir / "kernel" / "Kbuild"
        if kbuild.is_file():
            text = kbuild.read_text(encoding="utf-8", errors="replace")
            if "Wno-pointer-bool-conversion" not in text:
                kbuild.write_text(text.rstrip("\n") + "\nccflags-y += -Wno-pointer-bool-conversion\n", encoding="utf-8")
