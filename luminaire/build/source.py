# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 📥 BUILD — Kernel Source Download (Make & Kleaf)
# ======================================================

from __future__ import annotations

import os
import shutil
import stat
import tempfile
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.registry import KERNEL_SOURCE_OWNER, kernel_source_repo, kernel_source_url
from luminaire.proc import download_file, fail, git, git_quiet, log, retry_rc, run, run_quiet


def _download_make_source(ctx: BuildContext) -> None:
    cache_common = ctx.home / "kernel-cache" / "common"
    if ctx.use_kernel_cache and cache_common.is_dir():
        log("Restoring kernel source from cache...")
        ctx.kernel_dir.mkdir(parents=True, exist_ok=True)
        run(["cp", "-a", f"{ctx.home / 'kernel-cache'}/.", f"{ctx.kernel_dir}/"])
        log(f"Kernel source restored ✅ ({ctx.cache_freshness_note()})")
        return

    log("Cloning kernel source...")
    url = kernel_source_url(ctx.kernel_version)
    log(f"Source: {url} @ {ctx.kernel_branch}")
    git("config", "--global", "http.lowSpeedLimit", "100", check=False)
    git("config", "--global", "http.lowSpeedTime", "300", check=False)
    ctx.kernel_dir.mkdir(parents=True, exist_ok=True)
    if not retry_rc(
        3,
        lambda: git_quiet(
            "clone", "-q", "--depth=1", "-b", ctx.kernel_branch, url, str(ctx.kernel_src)
        ),
    ):
        fail("Failed to clone kernel! (see output above)")

    log("Saving to cache...")
    cache_dir = ctx.home / "kernel-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    run(["rsync", "-a", "--delete", f"{ctx.kernel_dir}/", f"{cache_dir}/"])


def _ensure_repo_tool(ctx: BuildContext) -> str:
    existing = shutil.which("repo")
    if existing:
        return existing

    log("Installing repo tool...")
    with tempfile.NamedTemporaryFile(delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        download_file("https://storage.googleapis.com/git-repo-downloads/repo", tmp_path)
        tmp_path.chmod(tmp_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        target = Path("/usr/local/bin/repo")
        if run(["sudo", "install", "-m", "755", str(tmp_path), str(target)], check=False).returncode == 0:
            return str(target)
        local_bin = ctx.home / ".local" / "bin"
        local_bin.mkdir(parents=True, exist_ok=True)
        local_target = local_bin / "repo"
        shutil.copy2(tmp_path, local_target)
        local_target.chmod(local_target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        os.environ["PATH"] = f"{local_bin}:{os.environ.get('PATH', '')}"
        return str(local_target)
    finally:
        tmp_path.unlink(missing_ok=True)


def _download_kleaf_source(ctx: BuildContext) -> None:
    cache_bazel = ctx.home / "kernel-cache" / "tools" / "bazel"
    if ctx.use_kernel_cache and cache_bazel.is_file():
        log("Restoring Kleaf workspace from cache...")
        ctx.kernel_dir.mkdir(parents=True, exist_ok=True)
        run(["cp", "-a", f"{ctx.home / 'kernel-cache'}/.", f"{ctx.kernel_dir}/"])
        log(f"Kleaf workspace restored ✅ ({ctx.cache_freshness_note()})")
        return

    repo_bin = _ensure_repo_tool(ctx)
    log(f"Initializing Kleaf workspace ({ctx.kleaf_manifest_branch})...")
    ctx.kernel_dir.mkdir(parents=True, exist_ok=True)
    if not retry_rc(
        3,
        lambda: run_quiet(
            [
                repo_bin,
                "init",
                "-u",
                "https://android.googlesource.com/kernel/manifest",
                "-b",
                ctx.kleaf_manifest_branch,
                "--depth=1",
                "-q",
            ],
            cwd=ctx.kernel_dir,
        ),
    ):
        fail("repo init failed! (see output above)")

    repo_name = kernel_source_repo(ctx.kernel_version)
    log(f"Overriding common/ with {repo_name}...")
    local_manifests = ctx.kernel_dir / ".repo" / "local_manifests"
    local_manifests.mkdir(parents=True, exist_ok=True)
    (local_manifests / "luminaire.xml").write_text(
        "<manifest>\n"
        f'  <remote name="github" fetch="https://github.com/{KERNEL_SOURCE_OWNER}"/>\n'
        '  <remove-project name="kernel/common"/>\n'
        f'  <project name="{repo_name}"\n'
        '           path="common"\n'
        '           remote="github"\n'
        f'           revision="{ctx.kernel_branch}"/>\n'
        "</manifest>\n",
        encoding="utf-8",
    )

    log("Syncing workspace...")
    jobs = str(os.cpu_count() or 1)
    if not retry_rc(
        3,
        lambda: run_quiet(
            [repo_bin, "sync", "-c", f"-j{jobs}", "--no-tags", "--no-clone-bundle", "-q"],
            cwd=ctx.kernel_dir,
        ),
    ):
        fail("repo sync failed! (see output above)")


def download_kernel_source(ctx: BuildContext, *, prepare_only: bool = False) -> None:
    if ctx.build_system == "KLEAF":
        if prepare_only:
            log("Kleaf: workspace sync skipped in Prepare Environment (runner disk too small) — each build job syncs it directly")
            return
        _download_kleaf_source(ctx)
    else:
        _download_make_source(ctx)
