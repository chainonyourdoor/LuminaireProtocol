# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 📦 RELEASE — AnyKernel3 Packaging & Cache
# ======================================================

from __future__ import annotations

import shutil
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.proc import fail, git_quiet, log, ok, retry_rc, run, skip

AK3_REPO_URL = "https://github.com/chainonyourdoor/AnyKernel3-Luminaire.git"


def prepare_ak3_cache(ctx: BuildContext) -> None:
    ak3_cache = ctx.home / "ak3-cache"
    if ctx.use_ak3_cache and (ak3_cache / "anykernel.sh").is_file():
        skip(f"AnyKernel3 cache already warm ({ctx.cache_freshness_note()})")
        return
    log("Preparing AnyKernel3 cache...")
    shutil.rmtree(ak3_cache, ignore_errors=True)
    if not retry_rc(3, lambda: git_quiet("clone", "-q", "--depth=1", AK3_REPO_URL, str(ak3_cache))):
        fail("Failed to clone AnyKernel3 for cache! (see output above)")
    ok("AnyKernel3 cached")


def package_anykernel(ctx: BuildContext) -> None:
    if not ctx.sublevel:
        fail("SUBLEVEL is not set — branding may not have run correctly!")

    ctx.zip_name = f"Ak3-{ctx.kernel_version}.{ctx.sublevel}-{ctx.variant_label}-R{ctx.github_run_number}.zip"
    ak3_cache = ctx.home / "ak3-cache"

    shutil.rmtree(ctx.tool_ak3_dir, ignore_errors=True)
    if ctx.use_ak3_cache and ak3_cache.is_dir() and any(ak3_cache.iterdir()):
        ctx.tool_ak3_dir.mkdir(parents=True, exist_ok=True)
        run(["cp", "-a", f"{ak3_cache}/.", f"{ctx.tool_ak3_dir}/"])
        ok(f"AnyKernel3 restored from cache ({ctx.cache_freshness_note()})")
    else:
        if not retry_rc(3, lambda: git_quiet("clone", "-q", "--depth=1", AK3_REPO_URL, str(ctx.tool_ak3_dir))):
            fail("Failed to clone AK3! (see output above)")
        ak3_cache.mkdir(parents=True, exist_ok=True)
        run(["cp", "-a", f"{ctx.tool_ak3_dir}/.", f"{ak3_cache}/"])

    if not ctx.tool_ak3_dir.is_dir():
        fail("AK3 directory missing after clone/cache restore — aborting packaging")

    search_dir = ctx.kleaf_out_dir if ctx.build_system == "KLEAF" else (ctx.out_dir / "arch" / ctx.arch / "boot")
    kernel_img: Path | None = None
    for name in ("Image", "Image.gz", "Image.gz-dtb", "Image-dtb"):
        candidate = search_dir / name
        if candidate.is_file():
            kernel_img = candidate
            log(f"Kernel image: {name} (from {ctx.build_system})")
            break
    if kernel_img is None:
        fail(f"Kernel image not found! Searched {search_dir}/ for: Image, Image.gz, Image.gz-dtb, Image-dtb")

    shutil.copy2(kernel_img, ctx.tool_ak3_dir / kernel_img.name)

    zip_path = Path("/tmp") / ctx.zip_name
    zip_path.unlink(missing_ok=True)
    if run(
        ["zip", "-r9", str(zip_path), ".", "-x", "*.git*", "-x", "*.github*", "-x", "*.md", "-x", "LICENSE"],
        cwd=ctx.tool_ak3_dir,
        check=False,
    ).returncode != 0:
        fail("ZIP creation failed!")
    if not zip_path.is_file():
        fail("ZIP file not found after creation!")

    ctx.zip_path = zip_path
    ok(f"ZIP ready: {ctx.zip_name}")
