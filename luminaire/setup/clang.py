# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🧰 SETUP — Clang Toolchains (AOSP, Cirrus, Neutron, WeebX, ZyC)
# ======================================================

from __future__ import annotations

import gzip
import hashlib
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.proc import (
    download_file,
    fail,
    github_env,
    github_path,
    http_fetch_text,
    latest_release_asset_url,
    log,
    retry_rc,
    run,
    run_split,
    warn,
)

UBUNTU_POOL = "https://archive.ubuntu.com/ubuntu"
UBUNTU_XML_SUITE = "resolute"

CLANG_BRANDS = {
    "aosp": "AOSP Clang",
    "cirrus": "Cirrus Clang",
    "neutron": "Neutron Clang",
    "weebx": "WeebX Clang",
    "zyc": "ZyC Clang",
}


def _extract_tar(archive: Path, dest: Path, *, strip_components: int = 0) -> None:
    cmd = ["tar", "-xf", str(archive), "-C", str(dest)]
    if strip_components > 0:
        cmd.append(f"--strip-components={strip_components}")
    run(cmd)


def _download_aosp(dest: Path) -> None:
    log("Downloading AOSP Clang...")
    url = latest_release_asset_url("bachnxuan/aosp_clang_mirror", ".tar.gz")
    if not url:
        fail("AOSP: no .tar.gz asset found in latest release!")
    archive = Path("/tmp/clang.tar.gz")
    try:
        download_file(url, archive)
        _extract_tar(archive, dest)
    finally:
        archive.unlink(missing_ok=True)
    log("AOSP Clang downloaded ✅")


def _download_cirrus(dest: Path) -> None:
    log("Downloading Cirrus Clang...")
    url = latest_release_asset_url("greenforce-project/greenforce_clang", ".tar.gz")
    if not url:
        fail("Cirrus: no .tar.gz asset found in latest release!")
    archive = Path("/tmp/clang.tar.gz")
    try:
        download_file(url, archive)
        _extract_tar(archive, dest, strip_components=1)
    finally:
        archive.unlink(missing_ok=True)
    log("Cirrus Clang downloaded ✅")


def _download_neutron(dest: Path) -> None:
    log("Downloading Neutron Clang via antman...")
    antman = dest / "antman"
    download_file("https://raw.githubusercontent.com/Neutron-Toolchains/antman/main/antman", antman)
    antman.chmod(antman.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    if not retry_rc(3, lambda: run([str(antman), "-S"], cwd=dest, check=False).returncode):
        fail("Neutron: antman sync failed!")
    if run([str(antman), "--patch=glibc"], cwd=dest, check=False).returncode != 0:
        warn("Neutron: glibc patch failed — continuing")

    clang_bin = dest / "bin" / "clang"
    if run_split([str(clang_bin), "--version"]).returncode != 0:
        warn("Neutron: clang binary not executable after glibc patch — retrying patch...")
        run([str(antman), "--patch=glibc"], cwd=dest, check=False)
        if run_split([str(clang_bin), "--version"]).returncode != 0:
            fail("Neutron: clang binary still not executable after retry — aborting!")
    log("Neutron Clang downloaded ✅")


def _download_weebx(dest: Path) -> None:
    log("Downloading WeebX Clang...")
    url = http_fetch_text("https://raw.githubusercontent.com/XSans0/WeebX-Clang/main/main/link.txt").strip()
    if not url:
        fail("WeebX: download URL is empty!")
    archive = Path("/tmp/clang.tar.gz")
    try:
        download_file(url, archive)
        _extract_tar(archive, dest, strip_components=1)
    finally:
        archive.unlink(missing_ok=True)
    log("WeebX Clang downloaded ✅")


def _download_zyc(dest: Path) -> None:
    log("Downloading ZyC Clang...")
    url = http_fetch_text("https://raw.githubusercontent.com/ZyCromerZ/Clang/main/Clang-main-link.txt").strip()
    if not url:
        fail("ZyC: download URL is empty!")
    archive = Path("/tmp/clang.tar.gz")
    try:
        download_file(url, archive)
        listing = run_split(["tar", "-tf", str(archive)]).stdout.splitlines()
        strip = 1
        for entry in listing:
            if entry.endswith("bin/clang"):
                depth = len(entry.strip("/").split("/"))
                strip = max(0, depth - 2)
                break
        _extract_tar(archive, dest, strip_components=strip)
    finally:
        archive.unlink(missing_ok=True)
    log("ZyC Clang downloaded ✅")


DOWNLOADERS = {
    "aosp": _download_aosp,
    "cirrus": _download_cirrus,
    "neutron": _download_neutron,
    "weebx": _download_weebx,
    "zyc": _download_zyc,
}


def _provide_lld_runtime(clang_dir: Path) -> None:
    lld = clang_dir / "bin" / "ld.lld"
    if not lld.is_file():
        return
    deps = run_split(["ldd", str(lld)])
    if "libxml2.so.16 => not found" not in (deps.stdout + deps.stderr):
        return

    log("Providing libxml2.so.16 for clang...")
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        pkg_gz = download_file(
            f"{UBUNTU_POOL}/dists/{UBUNTU_XML_SUITE}/main/binary-amd64/Packages.gz",
            tmp / "Packages.gz",
        )
        index_text = gzip.decompress(pkg_gz.read_bytes()).decode("utf-8", errors="replace")
        deb_path = ""
        deb_sha = ""
        for stanza in index_text.split("\n\n"):
            if stanza.startswith("Package: libxml2-16\n"):
                for line in stanza.splitlines():
                    if line.startswith("Filename: "):
                        deb_path = line.removeprefix("Filename: ").strip()
                    elif line.startswith("SHA256: "):
                        deb_sha = line.removeprefix("SHA256: ").strip()
                break
        if not deb_path or not deb_sha:
            fail("libxml2-16: package not found in index!")

        deb_file = download_file(f"{UBUNTU_POOL}/{deb_path}", tmp / "libxml2.deb")
        actual_sha = hashlib.sha256(deb_file.read_bytes()).hexdigest()
        if actual_sha != deb_sha:
            fail("libxml2-16: checksum mismatch!")

        extract_dir = tmp / "root"
        run(["dpkg", "-x", str(deb_file), str(extract_dir)])
        lib_dir = clang_dir / "lib"
        lib_dir.mkdir(parents=True, exist_ok=True)
        for lib in extract_dir.glob("usr/lib/*/libxml2.so.16*"):
            dest = lib_dir / lib.name
            if dest.exists() or dest.is_symlink():
                dest.unlink()
            if lib.is_symlink():
                dest.symlink_to(os.readlink(lib))
            else:
                shutil.copy2(lib, dest)

    if run_split([str(lld), "--version"]).returncode != 0:
        fail("ld.lld still fails after libxml2-16 install!")
    log("libxml2.so.16 ready ✅")


def _copy_tree(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    run(["cp", "-a", f"{src}/.", f"{dst}/"])


def setup_clang(ctx: BuildContext) -> None:
    if ctx.build_system == "KLEAF":
        return

    cache_dir = ctx.home / "clang-cache"
    neutron_home = ctx.home / ".neutron-tc"
    neutron_cache = cache_dir / ".neutron-tc-cache"

    clang_ready = False
    if ctx.use_clang_cache and (cache_dir / "bin").is_dir():
        log(f"Restoring Clang from cache ({ctx.clang_variant})...")
        _copy_tree(cache_dir, ctx.tool_clang_dir)
        for entry in (ctx.tool_clang_dir / "bin").iterdir():
            if entry.is_file():
                entry.chmod(entry.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        if neutron_cache.is_dir() and not neutron_home.exists():
            _copy_tree(neutron_cache, neutron_home)
        if run_split([str(ctx.tool_clang_dir / "bin" / "clang"), "--version"]).returncode == 0:
            clang_ready = True
            log(f"Clang restored ✅ ({ctx.cache_freshness_note()})")
        else:
            warn("Clang binary not executable after cache restore — re-downloading...")

    if not clang_ready:
        downloader = DOWNLOADERS.get(ctx.clang_variant)
        if downloader is None:
            fail(f"Clang variant not supported: {ctx.clang_variant}")
        shutil.rmtree(ctx.tool_clang_dir, ignore_errors=True)
        ctx.tool_clang_dir.mkdir(parents=True, exist_ok=True)
        downloader(ctx.tool_clang_dir)
        if not (ctx.tool_clang_dir / "bin").is_dir():
            fail(f"Clang binary missing after download — {ctx.clang_variant} downloader may have failed!")
        _provide_lld_runtime(ctx.tool_clang_dir)

        shutil.rmtree(cache_dir, ignore_errors=True)
        _copy_tree(ctx.tool_clang_dir, cache_dir)
        if neutron_home.is_dir():
            _copy_tree(neutron_home, neutron_cache)
        log("Clang downloaded and cached ✅")
    else:
        _provide_lld_runtime(ctx.tool_clang_dir)

    ver_out = run_split([str(ctx.tool_clang_dir / "bin" / "clang"), "--version"])
    match = re.search(r"clang version ([0-9]+\.[0-9]+\.[0-9]+)", ver_out.stdout + ver_out.stderr)
    brand = CLANG_BRANDS.get(ctx.clang_variant, f"{ctx.clang_variant} Clang")
    if match:
        ctx.compiler_string = f"{brand} {match.group(1)}"
    else:
        ctx.compiler_string = brand
        warn("Could not parse Clang version from --version output")

    os.environ["COMPILER_STRING"] = ctx.compiler_string
    github_env("COMPILER_STRING", ctx.compiler_string)
    os.environ["PATH"] = f"{ctx.tool_clang_dir / 'bin'}:{os.environ.get('PATH', '')}"
    github_path(ctx.tool_clang_dir / "bin")

    log("Setting up ccache wrappers...")
    ctx.tool_ccache_wrappers.mkdir(parents=True, exist_ok=True)
    for real_bin in sorted((ctx.tool_clang_dir / "bin").glob("clang*")):
        tool = real_bin.name
        if not re.match(r"^clang(\+\+)?(-[0-9]+)?$", tool):
            continue
        wrapper = ctx.tool_ccache_wrappers / tool
        wrapper.write_text(
            f'#!/usr/bin/env bash\nexec "{ctx.tool_ccache_bin}" "{real_bin}" "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    os.environ["PATH"] = f"{ctx.tool_ccache_wrappers}:{os.environ['PATH']}"
    github_path(ctx.tool_ccache_wrappers)
    log(f"Clang ready | {ctx.compiler_string} ✅")
