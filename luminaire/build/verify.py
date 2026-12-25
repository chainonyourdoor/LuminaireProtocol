# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# ✅ VERIFY — Post-Build Kernel Verification
# ======================================================

from __future__ import annotations

import re
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.proc import fail, ok, skip, warn


def _find_kleaf_config(kleaf_out_dir: Path) -> Path | None:
    candidates = [
        kleaf_out_dir / ".config",
        kleaf_out_dir.parent / "kernel_aarch64_config" / "out_dir" / ".config",
        kleaf_out_dir.parent / "kernel_aarch64_config" / ".config",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    if kleaf_out_dir.is_dir():
        for child in kleaf_out_dir.iterdir():
            candidate = child / ".config"
            if candidate.is_file():
                return candidate
    return None


def _find_kleaf_release(kleaf_out_dir: Path) -> Path | None:
    candidates = [
        kleaf_out_dir / "include" / "config" / "kernel.release",
        kleaf_out_dir.parent / "kernel_aarch64_config" / "out_dir" / "include" / "config" / "kernel.release",
        kleaf_out_dir / "kernel.release",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _symbol_in_sysmap(sysmap_lines: list[str], symbol: str) -> bool:
    llvm_prefix = f"{symbol}.llvm."
    for line in sysmap_lines:
        parts = line.split()
        if len(parts) >= 3 and (parts[2] == symbol or parts[2].startswith(llvm_prefix)):
            return True
    return False


def verify_build(ctx: BuildContext) -> None:
    if ctx.dry_run:
        skip("Verify: dry run")
        return

    fragment_path = ctx.root_dir / "kernel" / "luminaire.fragment"

    if ctx.build_system == "KLEAF":
        verify_config = _find_kleaf_config(ctx.kleaf_out_dir)
        verify_sysmap = ctx.kleaf_out_dir / "System.map"
        release_file = _find_kleaf_release(ctx.kleaf_out_dir)
    else:
        verify_config = ctx.out_dir / ".config"
        verify_sysmap = ctx.out_dir / "System.map"
        release_file = ctx.out_dir / "include" / "config" / "kernel.release"

    if ctx.localversion:
        if release_file is not None:
            expected_release = f"{ctx.kernel_version}.{ctx.sublevel}{ctx.localversion}"
            actual_release = release_file.read_text(encoding="utf-8", errors="replace").strip() if release_file.is_file() else "<none>"
            if actual_release != expected_release:
                fail(f"Verify: kernel.release is '{actual_release}', expected '{expected_release}'")
            ok(f"Verify: kernel.release {actual_release}")
        else:
            warn("Verify: kernel.release not found — release check skipped")

    if verify_config is not None and verify_config.is_file():
        config_lines = set(verify_config.read_text(encoding="utf-8", errors="replace").splitlines())
        missing_configs = sorted(opt for opt in ctx.expected_configs if opt not in config_lines)
        if missing_configs:
            fail(f"Verify: enabled by the pipeline but absent from the final .config: {' '.join(missing_configs)}")
        ok(f"Verify: all {len(ctx.expected_configs)} feature configs active in .config")

        if fragment_path.is_file():
            missing_frag = []
            for line in fragment_path.read_text(encoding="utf-8", errors="replace").splitlines():
                if re.match(r"^CONFIG_[A-Za-z0-9_]+=y$", line) and line not in config_lines:
                    missing_frag.append(line.split("=", 1)[0])
            if missing_frag:
                warn(f"Verify: luminaire.fragment options not =y in the final .config: {' '.join(missing_frag)}")
    else:
        warn("Verify: final .config not found — config check skipped")

    probes = ctx.features.probes()
    if verify_sysmap.is_file() and probes:
        sysmap_lines = verify_sysmap.read_text(encoding="utf-8", errors="replace").splitlines()
        missing_symbols = []
        for feature in [*ctx.applied_patches, *ctx.applied_addons]:
            raw_probe = probes.get(feature)
            if not raw_probe:
                continue
            candidates = [raw_probe] if isinstance(raw_probe, str) else list(raw_probe)
            if not any(_symbol_in_sysmap(sysmap_lines, sym) for sym in candidates):
                missing_symbols.append(f"{feature}:{'|'.join(candidates)}")
        if missing_symbols:
            warn(f"Verify: patch symbols missing from System.map (may be inlined): {' '.join(missing_symbols)}")
        else:
            ok("Verify: patch symbols present in System.map")
    elif not verify_sysmap.is_file():
        warn("Verify: System.map not found — symbol check skipped")

    ok("Verify complete")
