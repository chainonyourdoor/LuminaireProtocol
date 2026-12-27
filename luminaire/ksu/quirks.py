# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🩹 SUSFS — Version Quirks & Compat Guards
# ======================================================

from __future__ import annotations

import re
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.proc import fail, log, skip, warn

INPUT_HOOK_SYMBOL = "ksu_stop_input_hook_runtime"

INPUT_HOOK_DEF = re.compile(
    rf"^[ \t]*(?:(?:extern|static)[ \t]+)?(?:inline[ \t]+)?void[ \t]+{INPUT_HOOK_SYMBOL}[ \t]*\(",
    re.MULTILINE,
)

INPUT_HOOK_CALL = re.compile(rf"^([ \t]*){INPUT_HOOK_SYMBOL}\(\);[ \t]*$", re.MULTILINE)


def align_input_hook(ksu_dir: Path) -> None:
    kernel_dir = ksu_dir / "kernel"
    sources = [*kernel_dir.rglob("*.c"), *kernel_dir.rglob("*.h")]
    contents = {p: p.read_text(encoding="utf-8", errors="replace") for p in sources}
    if any(INPUT_HOOK_DEF.search(text) for text in contents.values()):
        skip("KernelSU still declares the input hook stop helper")
        return
    replaced = 0
    for path, text in contents.items():
        updated, count = INPUT_HOOK_CALL.subn(r"\1(void)0;", text)
        if count:
            path.write_text(updated, encoding="utf-8")
            replaced += count
    if replaced:
        log(f"Input hook stop helper removed by SuSFS, {replaced} call(s) neutralised.")
    else:
        skip("No calls to the input hook stop helper")


def _remove_blk_include_if_needed(ctx: BuildContext, kernel_patch: Path) -> bool:
    if ctx.kernel_version not in ("5.15", "6.1"):
        return False
    ns_c = ctx.kernel_src / "fs" / "namespace.c"
    if not ns_c.is_file():
        return False
    ns_text = ns_c.read_text(encoding="utf-8", errors="replace")
    if "#include <trace/hooks/blk.h>" not in ns_text:
        return False
    if ctx.kernel_version == "6.1":
        patch_lines = kernel_patch.read_text(encoding="utf-8", errors="replace").splitlines()
        if " #include <trace/hooks/blk.h>" in patch_lines:
            return False
    log("Pre-patch: removing blk.h from namespace.c for context match...")
    updated = "\n".join(l for l in ns_text.splitlines() if l != "#include <trace/hooks/blk.h>") + "\n"
    ns_c.write_text(updated, encoding="utf-8")
    return True


def _restore_blk_include(ctx: BuildContext) -> None:
    ns_c = ctx.kernel_src / "fs" / "namespace.c"
    log("Post-patch: restoring blk.h to namespace.c...")
    lines = ns_c.read_text(encoding="utf-8", errors="replace").splitlines()
    out: list[str] = []
    restored = False
    for line in lines:
        out.append(line)
        if line == '#include "internal.h"':
            out.append("#include <trace/hooks/blk.h>")
            restored = True
    ns_c.write_text("\n".join(out) + "\n", encoding="utf-8")
    if not restored:
        fail("SuSFS: failed to restore blk.h include in namespace.c — internal.h anchor may have changed upstream!")


def align_fuse_dirent_hook(kernel_src: Path, ksu_dir: Path) -> None:
    path_hide = ksu_dir / "kernel" / "feature" / "path_hide.c"
    if not path_hide.is_file():
        return
    text = path_hide.read_text(encoding="utf-8", errors="replace")
    extern_decl = "extern bool susfs_is_fuse_dirent_sus_path(struct super_block *sb, u64 ino);"
    if extern_decl not in text:
        return
    susfs_c = kernel_src / "fs" / "susfs.c"
    if susfs_c.is_file() and re.search(r"\bsusfs_is_fuse_dirent_sus_path\s*\(", susfs_c.read_text(encoding="utf-8", errors="replace")):
        log("SuSFS defines susfs_is_fuse_dirent_sus_path, keeping native call.")
        return
    stub = "static inline bool susfs_is_fuse_dirent_sus_path(struct super_block *sb, u64 ino) { return false; }"
    path_hide.write_text(text.replace(extern_decl, stub, 1), encoding="utf-8")
    warn("SuSFS lacks susfs_is_fuse_dirent_sus_path — stubbed fallback in path_hide.c")


def _after_ksu_enable_quirks(ctx: BuildContext, ksu_dir: Path) -> None:
    if ctx.kernel_version == "6.6":
        kbuild = ksu_dir / "kernel" / "Kbuild"
        if kbuild.is_file():
            text = kbuild.read_text(encoding="utf-8", errors="replace")
            if "Wno-pointer-bool-conversion" not in text:
                kbuild.write_text(text.rstrip("\n") + "\nccflags-y += -Wno-pointer-bool-conversion\n", encoding="utf-8")
