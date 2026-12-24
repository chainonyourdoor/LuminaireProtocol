# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# ⚡ SETUP — ccache (ccache-ECS)
# ======================================================

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.proc import fail, git_quiet, github_env, log, retry_rc, run, run_quiet
from luminaire.setup.deps import wait_for_apt

CCACHE_ECS_REPO = "https://github.com/cctv18/ccache-ECS"
CCACHE_ECS_TAG = "ccache-ECS-v1.0"
CCACHE_SLOPPINESS = "sloppiness = include_file_ctime,include_file_mtime,pch_defines,file_macro,time_macros"


def _make_executable(path: Path) -> None:
    mode = path.stat().st_mode
    path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def setup_ccache(ctx: BuildContext) -> None:
    if ctx.build_system == "KLEAF":
        return

    cache_bin = ctx.home / "ccache-bin" / "ccache"
    ctx.tool_ccache_bin.parent.mkdir(parents=True, exist_ok=True)

    if cache_bin.is_file():
        log("Restoring ccache-ECS from cache...")
        shutil.copy2(cache_bin, ctx.tool_ccache_bin)
        _make_executable(ctx.tool_ccache_bin)
        log(f"ccache-ECS restored ✅ ({ctx.cache_freshness_note()})")
    else:
        wait_for_apt(ctx)
        log("Building ccache-ECS from source...")
        src_dir = Path("/tmp/ccache-ECS")
        build_dir = Path("/tmp/ccache-build")
        shutil.rmtree(src_dir, ignore_errors=True)
        shutil.rmtree(build_dir, ignore_errors=True)
        if not retry_rc(3, lambda: git_quiet("clone", "--depth=1", "-b", CCACHE_ECS_TAG, CCACHE_ECS_REPO, str(src_dir))):
            fail("Failed to clone ccache-ECS! (see output above)")
        if run_quiet([
            "cmake",
            "-S", str(src_dir),
            "-B", str(build_dir),
            "-GNinja",
            "-DCMAKE_BUILD_TYPE=Release",
            "-DZSTD_FROM_INTERNET=OFF",
            "-DENABLE_TESTING=OFF",
            "-DENABLE_DOCUMENTATION=OFF",
            "-DENABLE_IPO=ON",
            "-DREDIS_STORAGE_BACKEND=OFF",
            "-DHTTP_STORAGE_BACKEND=OFF",
        ]) != 0:
            fail("ccache-ECS: cmake configure failed!")
        if run_quiet(["cmake", "--build", str(build_dir), f"-j{os.cpu_count() or 1}"]) != 0:
            fail("ccache-ECS: build failed!")

        cache_bin.parent.mkdir(parents=True, exist_ok=True)
        built_bin = build_dir / "ccache"
        shutil.copy2(built_bin, cache_bin)
        shutil.copy2(built_bin, ctx.tool_ccache_bin)
        _make_executable(cache_bin)
        _make_executable(ctx.tool_ccache_bin)
        shutil.rmtree(src_dir, ignore_errors=True)
        shutil.rmtree(build_dir, ignore_errors=True)
        log("ccache-ECS built and cached ✅")

    if ctx.ccache_dir is None:
        fail("ccache: CCACHE_DIR is not set!")
    if not ctx.ccache_maxsize:
        fail("ccache: CCACHE_MAXSIZE is not set!")

    ccache_env = {
        "CCACHE_COMPILER": str(ctx.tool_clang_dir / "bin" / "clang"),
        "CCACHE_BASEDIR": str(ctx.kernel_src),
        "CCACHE_IS_KERNEL_COMPILING": "true",
        "CCACHE_COMPILERCHECK": "none",
        "CCACHE_NOHASHDIR": "true",
        "CCACHE_NOHARDLINK": "true",
        "CCACHE_COMPRESS": "1",
        "CCACHE_COMPRESSLEVEL": "1",
        "CCACHE_DIR": str(ctx.ccache_dir),
        "CCACHE_MAXSIZE": ctx.ccache_maxsize,
    }
    os.environ.update(ccache_env)
    for key, value in ccache_env.items():
        github_env(key, value)

    ctx.ccache_dir.mkdir(parents=True, exist_ok=True)
    conf_file = ctx.ccache_dir / "ccache.conf"
    existing = conf_file.read_text(encoding="utf-8", errors="replace").splitlines() if conf_file.is_file() else []
    if CCACHE_SLOPPINESS not in existing:
        with open(conf_file, "a", encoding="utf-8") as fh:
            fh.write(f"{CCACHE_SLOPPINESS}\n")

    run([str(ctx.tool_ccache_bin), "--zero-stats"], check=False, capture=True)
    log(f"ccache ready | dir: {ctx.ccache_dir} | max: {ctx.ccache_maxsize}")
