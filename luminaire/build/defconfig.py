# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# ⚙️ CONFIG — Luminaire Defconfig (Make & Kleaf)
# ======================================================

from __future__ import annotations

import re
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.proc import fail, log, ok, run, run_split, skip, warn

RE_CONFIG_SET = re.compile(r"^(CONFIG_[A-Za-z0-9_]+)=(.*)$")
RE_CONFIG_UNSET = re.compile(r"^# (CONFIG_[A-Za-z0-9_]+) is not set$")


def _scripts_config(ctx: BuildContext, *args: str) -> str:
    proc = run_split([str(ctx.kernel_src / "scripts" / "config"), "--file", str(ctx.out_dir / ".config"), *args])
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        fail(f"scripts/config {' '.join(args)} failed{f': {detail}' if detail else ''}")
    return proc.stdout.strip()


def apply_defconfig_make(ctx: BuildContext) -> None:
    fragment = ctx.root_dir / "kernel" / "luminaire.fragment"
    log("Merging luminaire.fragment...")
    run([
        str(ctx.kernel_src / "scripts" / "kconfig" / "merge_config.sh"),
        "-m",
        "-O",
        str(ctx.out_dir),
        str(ctx.out_dir / ".config"),
        str(fragment),
    ])
    ok("Fragment merged")

    if ctx.lto_mode == "THIN":
        _scripts_config(ctx, "--disable", "CONFIG_LTO_NONE")
        _scripts_config(ctx, "--disable", "CONFIG_LTO_CLANG_FULL")
        _scripts_config(ctx, "--enable", "CONFIG_LTO_CLANG_THIN")
        ok("LTO: THIN")
    elif ctx.lto_mode == "FULL":
        _scripts_config(ctx, "--disable", "CONFIG_LTO_NONE")
        _scripts_config(ctx, "--disable", "CONFIG_LTO_CLANG_THIN")
        _scripts_config(ctx, "--enable", "CONFIG_LTO_CLANG_FULL")
        _scripts_config(ctx, "--disable", "CONFIG_DEBUG_INFO_COMPRESSED_ZSTD")
        _scripts_config(ctx, "--enable", "CONFIG_DEBUG_INFO_COMPRESSED_NONE")
        ok("LTO: FULL")
    else:
        if ctx.lto_mode != "NONE":
            warn(f"Unknown LTO_MODE value '{ctx.lto_mode}', defaulting to NONE")
        _scripts_config(ctx, "--disable", "CONFIG_LTO_CLANG_FULL")
        _scripts_config(ctx, "--disable", "CONFIG_LTO_CLANG_THIN")
        _scripts_config(ctx, "--enable", "CONFIG_LTO_NONE")
        ok("LTO: NONE")

    _scripts_config(ctx, "--disable", "CONFIG_TRIM_UNUSED_KSYMS")

    ok("Luminaire defconfig applied")

    for module in ctx.lsm_append:
        current_lsm = _scripts_config(ctx, "--state", "CONFIG_LSM").strip('"')
        if not current_lsm or current_lsm == "undef":
            fail(f"LSM: CONFIG_LSM state unknown — cannot append {module}")
        if module in current_lsm.split(","):
            skip(f"LSM: {module} already in CONFIG_LSM")
        else:
            _scripts_config(ctx, "--set-str", "CONFIG_LSM", f"{current_lsm},{module}")
            ok(f"LSM: {module} appended to CONFIG_LSM")


def apply_fragment_to_defconfig(defconfig: Path, fragment: Path) -> None:
    lines = defconfig.read_text(encoding="utf-8", errors="replace").splitlines()
    for raw in fragment.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        m_set = RE_CONFIG_SET.match(line)
        m_unset = RE_CONFIG_UNSET.match(line)
        if m_set:
            key, val = m_set.group(1), m_set.group(2)
            replacement = f"# {key} is not set" if val == "n" else f"{key}={val}"
        elif m_unset:
            key = m_unset.group(1)
            replacement = f"# {key} is not set"
        else:
            continue
        lines = [
            existing
            for existing in lines
            if not (existing.startswith(f"{key}=") or existing == f"# {key} is not set")
        ]
        lines.append(replacement)
    defconfig.write_text("\n".join(lines) + "\n", encoding="utf-8")


def extract_default_lsm(security_kconfig: Path) -> str:
    if not security_kconfig.is_file():
        return ""
    in_lsm = False
    unconditional = ""
    fallback = ""
    for line in security_kconfig.read_text(encoding="utf-8", errors="replace").splitlines():
        if re.match(r"^config\s+LSM\s*$", line):
            in_lsm = True
            continue
        if in_lsm:
            if re.match(r"^(config|menuconfig|choice|endchoice|menu|endmenu|source)\b", line):
                break
            m = re.match(r'^\s+default\s+"([^"]+)"(?:\s+if\s+(.+))?\s*$', line)
            if m:
                val, cond = m.group(1), m.group(2)
                fallback = val
                if not cond:
                    unconditional = val
    return unconditional or fallback


def apply_defconfig_kleaf(ctx: BuildContext) -> None:
    fragment = ctx.root_dir / "kernel" / "luminaire.fragment"
    log("Applying Luminaire configs (fragment)...")
    apply_fragment_to_defconfig(ctx.defconfig_path, fragment)
    ok("Fragment applied")

    if ctx.lto_mode == "FULL":
        lines = [
            line
            for line in ctx.defconfig_path.read_text(encoding="utf-8", errors="replace").splitlines()
            if not (
                line.startswith("CONFIG_DEBUG_INFO_COMPRESSED_ZSTD=")
                or line == "# CONFIG_DEBUG_INFO_COMPRESSED_ZSTD is not set"
                or line.startswith("CONFIG_DEBUG_INFO_COMPRESSED_NONE=")
                or line == "# CONFIG_DEBUG_INFO_COMPRESSED_NONE is not set"
            )
        ]
        lines.extend([
            "# CONFIG_DEBUG_INFO_COMPRESSED_ZSTD is not set",
            "CONFIG_DEBUG_INFO_COMPRESSED_NONE=y",
        ])
        ctx.defconfig_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        ok("LTO: FULL (uncompressed debug info)")

    if not ctx.lsm_append:
        return

    log("LSM: patching CONFIG_LSM before config pass...")
    content = ctx.defconfig_path.read_text(encoding="utf-8", errors="replace")
    match = re.search(r'^CONFIG_LSM="([^"]+)"', content, re.M)
    current_lsm = match.group(1) if match else extract_default_lsm(ctx.kernel_src / "security" / "Kconfig")
    if not current_lsm:
        fail("LSM: could not determine CONFIG_LSM default from security/Kconfig!")

    modules = current_lsm.split(",")
    added: list[str] = []
    for module in ctx.lsm_append:
        if module in modules:
            skip(f"LSM: {module} already in CONFIG_LSM")
        else:
            modules.append(module)
            added.append(module)

    if not added:
        return

    lines = [line for line in content.splitlines() if not line.startswith("CONFIG_LSM=")]
    lines.append(f'CONFIG_LSM="{",".join(modules)}"')
    ctx.defconfig_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ok(f"LSM: {', '.join(added)} appended to CONFIG_LSM")
