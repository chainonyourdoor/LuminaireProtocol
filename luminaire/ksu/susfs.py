# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🧬 KSU — SuSFS Integration, Quirks, De-inline & Compat
# ======================================================

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.ksu.mirrors import mirror_clone, mirror_clone_url, mirror_susfs_prefix
from luminaire.ksu.runner import ksu_apply_pinned_commit, ksu_fall_back_to_pin
from luminaire.patch import apply_patch, gki_defconfig_enable, patch_is_applied
from luminaire.proc import fail, git_quiet, log, ok, retry_rc, skip, warn

INPUT_HOOK_SYMBOL = "ksu_stop_input_hook_runtime"
INPUT_HOOK_DEF = re.compile(
    rf"^[ \t]*(?:(?:extern|static)[ \t]+)?(?:inline[ \t]+)?void[ \t]+{INPUT_HOOK_SYMBOL}[ \t]*\(",
    re.MULTILINE,
)
INPUT_HOOK_CALL = re.compile(rf"^([ \t]*){INPUT_HOOK_SYMBOL}\(\);[ \t]*$", re.MULTILINE)


def _strip_comment(line: str) -> str:
    s = line.strip()
    for marker in ("//", "/*"):
        idx = s.find(marker)
        if idx != -1:
            s = s[:idx].strip()
    return s


def _get_directive(line: str) -> str:
    s = _strip_comment(line)
    return s[1:].lstrip() if s.startswith("+") else ""


def _is_ksu_susfs_if(line: str) -> bool:
    return bool(
        re.match(
            r"^\+\s*#\s*if(?:def\s+CONFIG_KSU_SUSFS\b|\s+(?:defined\s*\(\s*|IS_ENABLED\s*\(\s*)?CONFIG_KSU_SUSFS\s*\)?)\s*$",
            line,
        )
    )


def _is_ksu_susfs_ifndef(line: str) -> bool:
    return bool(
        re.match(
            r"^\+\s*#\s*(?:ifndef\s+CONFIG_KSU_SUSFS\b|if\s+!(?:defined\s*\(\s*|IS_ENABLED\s*\(\s*)?CONFIG_KSU_SUSFS\s*\)?)\s*$",
            line,
        )
    )


def _deinline_body(body: list[str]) -> list[str]:
    result: list[str] = []
    i = 0
    while i < len(body):
        line = body[i]
        clean = _strip_comment(line)

        if _is_ksu_susfs_if(clean):
            block_end = i + 1
            depth = 1
            else_idx = -1
            else_is_elif = False
            endif_idx = -1
            has_include = False
            while block_end < len(body) and depth > 0:
                cur = body[block_end]
                d = _get_directive(cur)
                if d.startswith("#if"):
                    depth += 1
                elif (d.startswith("#else") or d.startswith("#elif")) and depth == 1 and else_idx == -1:
                    else_idx = block_end
                    else_is_elif = d.startswith("#elif")
                elif d.startswith("#endif"):
                    depth -= 1
                    if depth == 0:
                        endif_idx = block_end
                        break
                if "#include" in cur:
                    has_include = True
                block_end += 1

            if endif_idx == -1:
                endif_idx = block_end - 1

            block_text = "\n".join(body[i : endif_idx + 1])
            if has_include and else_idx == -1:
                if "CONFIG_KSU_SUSFS_" in "\n".join(body[endif_idx + 1 :]):
                    result.extend(body[i : endif_idx + 1])
                i = endif_idx + 1
                continue

            has_ksu = bool(re.search(r"\b(?:ksu_|__ksu_)", block_text))
            has_susfs = bool(re.search(r"\b(?:susfs_|SUSFS_)", block_text))
            if has_susfs and not has_ksu:
                result.extend(body[i : endif_idx + 1])
                i = endif_idx + 1
                continue

            if else_idx > 0 and endif_idx > 0:
                if else_is_elif:
                    result.append(re.sub(r"#\s*elif\b", "#if", body[else_idx], count=1))
                    result.extend(body[else_idx + 1 : endif_idx + 1])
                else:
                    result.extend(body[else_idx + 1 : endif_idx])
            i = endif_idx + 1
            continue

        if _is_ksu_susfs_ifndef(clean):
            block_end = i + 1
            depth = 1
            else_idx = -1
            endif_idx = -1
            while block_end < len(body) and depth > 0:
                cur = body[block_end]
                d = _get_directive(cur)
                if d.startswith("#if"):
                    depth += 1
                elif (d.startswith("#else") or d.startswith("#elif")) and depth == 1 and else_idx == -1:
                    else_idx = block_end
                elif d.startswith("#endif"):
                    depth -= 1
                    if depth == 0:
                        endif_idx = block_end
                        break
                block_end += 1

            if endif_idx == -1:
                endif_idx = block_end - 1

            if else_idx > 0 and endif_idx > 0:
                result.extend(body[i + 1 : else_idx])
            elif endif_idx > 0:
                result.extend(body[i + 1 : endif_idx])
            i = endif_idx + 1
            continue

        result.append(line)
        i += 1
    return result


def _clean_hunks(body: list[str]) -> list[str]:
    cleaned: list[str] = []
    i = 0
    cumulative_delta = 0
    while i < len(body):
        line = body[i]
        if line.startswith("@@"):
            hunk_lines: list[str] = []
            j = i + 1
            while j < len(body) and not body[j].startswith(("@@", "diff --git")):
                hunk_lines.append(body[j])
                j += 1
            while hunk_lines and hunk_lines[-1] == "":
                hunk_lines.pop()

            ins_all = sum(1 for l in hunk_lines if l.startswith("+") and not l.startswith("+++"))
            dels_all = sum(1 for l in hunk_lines if l.startswith("-") and not l.startswith("---"))
            ins_real = sum(1 for l in hunk_lines if l.startswith("+") and not l.startswith("+++") and l.strip() != "+")
            dels_real = sum(1 for l in hunk_lines if l.startswith("-") and not l.startswith("---") and l.strip() != "-")
            if ins_real == 0 and dels_real == 0:
                i = j
                continue

            m = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)", line)
            if m:
                old_start = int(m.group(1))
                suffix = m.group(5)
                context = sum(1 for l in hunk_lines if l.startswith(" ") or l == "")
                old_total = dels_all + context
                new_total = ins_all + context
                new_start = old_start + cumulative_delta
                cumulative_delta += new_total - old_total
                old_str = f"-{old_start}" if old_total == 1 else f"-{old_start},{old_total}"
                new_str = f"+{new_start}" if new_total == 1 else f"+{new_start},{new_total}"
                cleaned.append(f"@@ {old_str} {new_str} @@{suffix}")
                cleaned.extend(hunk_lines)
                i = j
                continue

        cleaned.append(line)
        i += 1
    return cleaned


def deinline_patch(input_patch: Path, output_patch: Path) -> None:
    content = input_patch.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    parts = re.split(r"(?=^diff --git )", content, flags=re.MULTILINE)[1:]
    if not parts:
        fail("SuSFS deinline: no diff --git sections found in patch!")

    processed: list[str] = []
    for part in parts:
        lines = part.split("\n")
        target = next((l[6:].split("\t")[0].strip() for l in lines if l.startswith("+++ b/")), None)
        if not target or target.startswith("security/"):
            continue
        hunk_idx = next((idx for idx, l in enumerate(lines) if l.startswith("@@")), None)
        if hunk_idx is None:
            continue
        header, body = lines[:hunk_idx], lines[hunk_idx:]
        new_body = _clean_hunks(_deinline_body(body))
        has_changes = any(
            (l.startswith("+") and not l.startswith("+++") and l.strip() != "+")
            or (l.startswith("-") and not l.startswith("---") and l.strip() != "-")
            for l in new_body
        )
        if has_changes:
            processed.append("\n".join(header + new_body).rstrip("\n"))

    if not processed:
        fail("SuSFS deinline: no file patches remain after processing!")

    output_patch.parent.mkdir(parents=True, exist_ok=True)
    output_patch.write_text("\n".join(processed) + "\n", encoding="utf-8")
    ok(f"SuSFS de-inlined patch written ({len(processed)} file(s) kept)")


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


def apply_susfs(ctx: BuildContext) -> None:
    ksu_dir = ctx.ksu_dir or (ctx.kernel_src / "KernelSU")
    token = ctx.kernel_variant.lower()
    meta = ctx.features.feature_meta("ksu", token)
    susfs_cfg = meta.get("susfs", {})
    susfs_mode = str(susfs_cfg.get("mode", "builtin"))
    branch_suffix = str(susfs_cfg.get("branch_suffix", ""))
    inline_kconfig = str(susfs_cfg.get("inline_kconfig", ""))

    susfs_dir = Path("/tmp/susfs4ksu")
    susfs_key = f"susfs_{token}"
    susfs_ref = os.environ.get(f"SUSFS_{ctx.kernel_variant}_REF", "")
    susfs_branch = f"gki-{ctx.android_version}-{ctx.kernel_version}{branch_suffix}"

    if meta.get("mirror", {}).get("susfs_key") and not susfs_ref:
        warn(f"SuSFS+{meta.get('name', ctx.kernel_variant)}: no pin resolved — build will likely fail")

    shutil.rmtree(susfs_dir, ignore_errors=True)
    if susfs_ref:
        if not mirror_clone(susfs_key, susfs_dir, susfs_ref, ctx.features):
            fallback = ksu_fall_back_to_pin(ctx, susfs_key, susfs_dir)
            if not fallback or not mirror_clone(susfs_key, susfs_dir, fallback, ctx.features):
                fail(f"SuSFS: {susfs_ref} not found on the mirror!")
    else:
        log(f"Cloning SuSFS ({susfs_branch}) from the mirror...")
        prefix = mirror_susfs_prefix(susfs_key, ctx.features, ctx.kernel_version)
        if not retry_rc(
            3,
            lambda: git_quiet(
                "clone", "-q", "--depth=1", "-b", f"{prefix}{susfs_branch}", mirror_clone_url(susfs_key, ctx.features), str(susfs_dir)
            ),
        ):
            fail("SuSFS clone failed after 3 attempts!")

    try:
        log("Copying SuSFS source files...")
        shutil.copy2(susfs_dir / "kernel_patches" / "fs" / "susfs.c", ctx.kernel_src / "fs" / "susfs.c")
        shutil.copy2(susfs_dir / "kernel_patches" / "include" / "linux" / "susfs.h", ctx.kernel_src / "include" / "linux" / "susfs.h")
        shutil.copy2(susfs_dir / "kernel_patches" / "include" / "linux" / "susfs_def.h", ctx.kernel_src / "include" / "linux" / "susfs_def.h")
        ok("SuSFS source files copied")

        log("Applying SuSFS kernel patch...")
        kernel_patch = susfs_dir / "kernel_patches" / f"50_add_susfs_in_gki-{ctx.android_version}-{ctx.kernel_version}.patch"
        deinlined = susfs_mode == "deinlined"
        if deinlined:
            deinlined_patch = susfs_dir / "kernel_patches" / "deinlined.patch"
            deinline_patch(kernel_patch, deinlined_patch)
            kernel_patch = deinlined_patch

        if patch_is_applied(kernel_patch, ctx.kernel_src, ("--fuzz=3",)):
            skip("SuSFS kernel patch already applied")
        else:
            blk_removed = _remove_blk_include_if_needed(ctx, kernel_patch)
            apply_patch("SuSFS kernel", kernel_patch, ctx.kernel_src, fuzz=3)
            if blk_removed:
                _restore_blk_include(ctx)

        if deinlined:
            extras_key = str(meta.get("extras", {}).get("key", f"{token}_kow"))
            ksu_apply_pinned_commit(ctx, extras_key, 0, f"SuSFS de-inlined ({ctx.kernel_variant})")
            _after_ksu_enable_quirks(ctx, ksu_dir)
        elif susfs_mode == "enable_patch":
            local_enable = ctx.features.feature_dir("ksu", token) / "patches" / f"10_enable_susfs_for_{token}.patch"
            ksu_patch = local_enable if local_enable.is_file() else (susfs_dir / "kernel_patches" / "KernelSU" / "10_enable_susfs_for_ksu.patch")
            apply_patch(f"SuSFS 10_enable ({ctx.kernel_variant})", ksu_patch, ksu_dir, fuzz=3)
            _after_ksu_enable_quirks(ctx, ksu_dir)

        align_input_hook(ksu_dir)
        align_fuse_dirent_hook(ctx.kernel_src, ksu_dir)
    finally:
        shutil.rmtree(susfs_dir, ignore_errors=True)

    ksu_kconfig = ksu_dir / "kernel" / "Kconfig"
    kc_text = ksu_kconfig.read_text(encoding="utf-8", errors="replace") if ksu_kconfig.is_file() else ""
    if not re.search(r"^config KSU_SUSFS$", kc_text, re.M):
        fail(f"SuSFS: KSU_SUSFS Kconfig symbol missing in {ctx.kernel_variant}!")
    ok("KSU_SUSFS Kconfig declaration verified")

    log("Enabling SuSFS configs...")
    gki_defconfig_enable(
        ctx,
        "CONFIG_KSU_SUSFS",
        "CONFIG_KSU_SUSFS_SUS_PATH",
        "CONFIG_KSU_SUSFS_SUS_MOUNT",
        "CONFIG_KSU_SUSFS_SUS_KSTAT",
        "CONFIG_KSU_SUSFS_SPOOF_UNAME",
        "CONFIG_KSU_SUSFS_ENABLE_LOG",
        "CONFIG_KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS",
        "CONFIG_KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG",
        "CONFIG_KSU_SUSFS_OPEN_REDIRECT",
        "CONFIG_KSU_SUSFS_SUS_MAP",
    )

    if re.search(r"^config KSU_SUSFS_PRIORITY_UID_FILTER$", kc_text, re.M):
        gki_defconfig_enable(ctx, "CONFIG_KSU_SUSFS_PRIORITY_UID_FILTER")
    else:
        warn(f"SuSFS: {ctx.kernel_variant} has no priority uid filter support — 9/10 features")

    if inline_kconfig:
        sym = inline_kconfig.removeprefix("CONFIG_")
        if re.search(rf"^config {re.escape(sym)}$", kc_text, re.M):
            gki_defconfig_enable(ctx, inline_kconfig)
            ok(f"{meta.get('name', ctx.kernel_variant)} hook backend: SuSFS inline")
        else:
            warn(f"SuSFS: {meta.get('name', ctx.kernel_variant)} has no inline hook backend — staying on tracepoint")

    ok("SuSFS integrated")
