# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🏗️ BUILD — Compile (Make Kbuild & Kleaf Bazel)
# ======================================================

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Sequence

from luminaire.build.defconfig import apply_defconfig_kleaf, apply_defconfig_make
from luminaire.context import BuildContext
from luminaire.kernel.patches import apply_kabi_patches
from luminaire.ksu.variants import finalize_version_display
from luminaire.proc import fail, log, run, run_split, warn


def write_dry_run_image(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("Luminaire Protocol — dry-run placeholder, not a real kernel image\n", encoding="utf-8")
    log(f"🧪 DRY RUN — wrote placeholder image to {path} (compile skipped)")


def _run_and_tee(cmd: Sequence[str], log_path: Path, *, cwd: Path | None = None, env: dict[str, str] | None = None) -> int:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    with open(log_path, "w", encoding="utf-8") as log_fh:
        proc = subprocess.Popen(
            list(cmd),
            cwd=str(cwd) if cwd else None,
            env=merged_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            log_fh.write(line)
        return proc.wait()


def _compile_make(ctx: BuildContext) -> None:
    cpus = os.cpu_count() or 1
    make_args = [
        "make",
        "-C", str(ctx.kernel_src),
        f"O={ctx.out_dir}",
        f"ARCH={ctx.arch}",
        f"CROSS_COMPILE={ctx.cross_compile}",
        f"CROSS_COMPILE_COMPAT={ctx.cross_compile_compat}",
        f"CC_COMPAT={ctx.cross_compile_compat}gcc",
        "LLVM=1",
        "LLVM_IAS=1",
        f"BRANCH={ctx.kernel_branch}",
        f"KMI_GENERATION={ctx.kmi_generation}",
        f"LOCALVERSION={ctx.localversion}",
        f"KBUILD_BUILD_USER={ctx.build_user}",
        f"KBUILD_BUILD_HOST={ctx.build_host}",
        f"-j{cpus}",
    ]

    ctx.lto_cache_dir.mkdir(parents=True, exist_ok=True)
    ld_jobs = max(1, cpus // 2)

    needs_wrapper = ctx.lto_mode in ("THIN", "FULL") or (
        ctx.lto_mode == "NONE" and ctx.kernel_version.startswith("5.")
    )
    if needs_wrapper:
        ld_wrapper = ctx.kernel_src / "ld-wrapper"
        if ctx.lto_mode == "THIN":
            body = (
                "#!/usr/bin/env bash\n"
                f'exec ld.lld "$@" --thinlto-cache-dir={ctx.lto_cache_dir} --thinlto-jobs={ld_jobs} --threads={ld_jobs}\n'
            )
            log(f"ThinLTO ld-wrapper enabled (cache: {ctx.lto_cache_dir}, jobs/threads: {ld_jobs}) ✅")
        else:
            body = '#!/usr/bin/env bash\nexec ld.lld "$@" --threads=1\n'
            log(f"ld-wrapper enabled: kernel {ctx.kernel_version} + LTO_MODE={ctx.lto_mode} (threads: 1, memory-bounded link) ✅")
        ld_wrapper.write_text(body, encoding="utf-8")
        ld_wrapper.chmod(ld_wrapper.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        make_args.extend([f"LD={ld_wrapper}", f"HOSTLD={ld_wrapper}"])

    (ctx.kernel_src / ".scmversion").touch()

    log("Generating defconfig...")
    if run([*make_args, ctx.defconfig_name], check=False).returncode != 0:
        fail("Defconfig failed!")

    log("Applying Luminaire configs...")
    apply_defconfig_make(ctx)

    log("Syncing config...")
    if run([*make_args, "olddefconfig"], check=False).returncode != 0:
        fail("olddefconfig failed!")

    log("Debug-info config:")
    dot_config = ctx.out_dir / ".config"
    if dot_config.is_file():
        for line in dot_config.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith(("CONFIG_DEBUG_INFO", "# CONFIG_DEBUG_INFO")):
                log(f"  {line}")

    log("Applying KaBI patches...")
    apply_kabi_patches(ctx)

    cc_arg = str(ctx.tool_ccache_wrappers / "clang")

    if ctx.dry_run:
        write_dry_run_image(ctx.out_dir / "arch" / ctx.arch / "boot" / "Image")
        ctx.build_seconds = 0
        return

    log("Building kernel...")
    start = time.monotonic()
    ctx.kbuild_log = ctx.out_dir / ".luminaire_kbuild.log"
    make_env = None
    if ctx.lto_mode == "FULL":
        make_env = {
            "MALLOC_ARENA_MAX": "2",
            "MALLOC_MMAP_THRESHOLD_": "131072",
        }
    rc = _run_and_tee([*make_args, f"CC={cc_arg}", "KALLSYMS_EXTRA_PASS=1"], ctx.kbuild_log, env=make_env)
    if rc != 0:
        fail("Build failed!")

    ctx.build_seconds = int(time.monotonic() - start)
    log(f"Build completed in {ctx.build_seconds}s ✅")
    finalize_version_display(ctx)


def _detect_kleaf_clang(ctx: BuildContext) -> None:
    log("Detecting AOSP Clang version used by Kleaf...")
    clang_root = ctx.kernel_dir / "prebuilts" / "clang" / "host" / "linux-x86"
    clang_bin = next(clang_root.glob("*/bin/clang"), None) if clang_root.is_dir() else None
    if clang_bin is None or not clang_bin.is_file():
        warn("AOSP Clang binary not found — COMPILER_STRING will be unset")
        return
    ver_out = run_split([str(clang_bin), "--version"])
    match = re.search(r"clang version ([0-9]+\.[0-9]+\.[0-9]+)", ver_out.stdout + ver_out.stderr)
    if match:
        ctx.compiler_string = f"AOSP Clang {match.group(1)}"
    else:
        ctx.compiler_string = "AOSP Clang"
        warn("Could not parse AOSP Clang version from --version output")
    os.environ["COMPILER_STRING"] = ctx.compiler_string
    log(f"Compiler: {ctx.compiler_string} ✅")


def build_kleaf_args(ctx: BuildContext) -> list[str]:
    args = [
        "tools/bazel",
        "build",
        "--config=fast",
        "--notrim",
        f"--lto={ctx.lto_mode.lower()}",
        *ctx.branding_kleaf_args,
    ]
    if ctx.lto_mode == "FULL":
        args.extend([
            "--action_env=MALLOC_ARENA_MAX=2",
            "--action_env=MALLOC_MMAP_THRESHOLD_=131072",
        ])
    return args


def _compile_kleaf(ctx: BuildContext) -> None:
    if not ctx.branding_kleaf_args:
        fail("BRANDING_KLEAF_ARGS is empty — branding may not have run correctly!")

    kleaf_env = os.environ.copy()
    kleaf_env.pop("JAVA_HOME", None)
    if ctx.lto_mode == "FULL":
        kleaf_env["MALLOC_ARENA_MAX"] = "2"
        kleaf_env["MALLOC_MMAP_THRESHOLD_"] = "131072"

    kleaf_args = build_kleaf_args(ctx)

    ctx.lto_cache_dir.mkdir(parents=True, exist_ok=True)
    apply_defconfig_kleaf(ctx)

    log("Running config pass to canonicalize gki_defconfig...")
    probe_log = ctx.lto_cache_dir / "config_probe.log"
    with open(probe_log, "w", encoding="utf-8") as fh:
        probe_rc = subprocess.run(
            [*kleaf_args, "//common:kernel_aarch64_config"],
            cwd=str(ctx.kernel_dir),
            env=kleaf_env,
            stdout=fh,
            stderr=subprocess.STDOUT,
        ).returncode
    if probe_rc != 0:
        warn("config pass reported a defconfig mismatch (expected on first pass) — adopting generated canonical defconfig")

    out_root = ctx.kernel_dir / "out"
    canonical = next((p for p in out_root.rglob("defconfig") if p.parent.name == "common"), None) if out_root.is_dir() else None
    if canonical is None:
        if probe_log.is_file():
            for line in probe_log.read_text(encoding="utf-8", errors="replace").splitlines()[-50:]:
                print(line, flush=True)
        fail("Canonical defconfig not found — config pass may have failed early")

    shutil.copy2(canonical, ctx.defconfig_path)
    log(f"gki_defconfig canonicalized ✅ (from {canonical.parent.name}/defconfig)")

    log("Applying KaBI patches...")
    apply_kabi_patches(ctx)

    log("Building kernel with Kleaf (Bazel)...")
    if ctx.dry_run:
        write_dry_run_image(ctx.kleaf_out_dir / "Image")
        ctx.build_seconds = 0
    else:
        start = time.monotonic()
        ctx.kbuild_log = ctx.workspace_dir / ".luminaire_kbuild.log"
        rc = _run_and_tee([*kleaf_args, "//common:kernel_aarch64"], ctx.kbuild_log, cwd=ctx.kernel_dir, env=kleaf_env)
        if rc != 0:
            fail("Kleaf build failed!")
        ctx.build_seconds = int(time.monotonic() - start)
        log(f"Kleaf build completed in {ctx.build_seconds}s ✅")
        finalize_version_display(ctx)

        log("Diagnostic: inspecting version-string sources...")
        scm = ctx.kernel_src / ".scmversion"
        if scm.is_file():
            log(f"  common/.scmversion exists -> '{scm.read_text(errors='replace').strip()}'")
        else:
            log("  common/.scmversion NOT present")
        for rel_file in ctx.kernel_dir.rglob("kernel.release"):
            if rel_file.is_file():
                log(f"  kernel.release @ {rel_file.relative_to(ctx.kernel_dir)} -> {rel_file.read_text(errors='replace').strip()}")
        for search_root in (ctx.kernel_dir / "bazel-bin", ctx.kernel_dir / "bazel-out"):
            if not search_root.is_dir():
                continue
            for cfg in search_root.rglob("*.config"):
                if not cfg.is_file():
                    continue
                for line in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
                    if line.startswith("CONFIG_LOCALVERSION="):
                        log(f"  .config match: {cfg.relative_to(ctx.kernel_dir)}:{line}")

    _detect_kleaf_clang(ctx)


def compile_kernel(ctx: BuildContext) -> None:
    if ctx.build_system == "KLEAF":
        _compile_kleaf(ctx)
    else:
        _compile_make(ctx)
