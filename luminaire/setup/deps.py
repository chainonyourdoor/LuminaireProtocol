# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 📚 SETUP — Dependencies (apt packages)
# ======================================================

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.proc import fail, log, ok, run, run_split, skip, warn

PKGS_COMMON = (
    "git",
    "curl",
    "zip",
    "patch",
    "rsync",
    "python3",
    "ca-certificates",
    "cpio",
    "g++",
    "libzstd-dev",
)

PKGS_MAKE = (
    "bc",
    "bison",
    "flex",
    "libssl-dev",
    "libelf-dev",
    "libdw-dev",
    "dwarves",
    "cmake",
    "ninja-build",
    "gcc-arm-linux-gnueabi",
)


def _is_pkg_installed(pkg: str) -> bool:
    proc = run_split(["dpkg-query", "-W", "-f=${Status}", pkg])
    return proc.returncode == 0 and proc.stdout.strip() == "install ok installed"


def start_apt_install(ctx: BuildContext) -> None:
    pkgs = list(PKGS_COMMON) if ctx.build_system == "KLEAF" else list(PKGS_COMMON) + list(PKGS_MAKE)
    missing = [pkg for pkg in pkgs if not _is_pkg_installed(pkg)]

    if not missing:
        skip("All dependencies already installed")
        ctx.apt_proc = None
        return

    log(f"Installing missing packages (background): {' '.join(missing)}")
    apt_cache = ctx.home / ".apt-cache"
    if apt_cache.is_dir() and any(apt_cache.glob("*.deb")):
        run(["sudo", "cp", "-rn", f"{apt_cache}/.", "/var/cache/apt/archives/"], check=False)

    with open(ctx.apt_log, "w", encoding="utf-8") as log_fh:
        upd = subprocess.run(
            ["sudo", "apt-get", "-o", "DPkg::Lock::Timeout=60", "update", "-qq"],
            stdout=log_fh,
            stderr=subprocess.STDOUT,
        )
        if upd.returncode != 0:
            fail(f"apt-get update failed — see {ctx.apt_log}")

    log_fh = open(ctx.apt_log, "a", encoding="utf-8")
    proc = subprocess.Popen(
        [
            "sudo",
            "apt-get",
            "-o",
            "DPkg::Lock::Timeout=60",
            "install",
            "-y",
            "--no-install-recommends",
            *missing,
        ],
        stdout=log_fh,
        stderr=subprocess.STDOUT,
    )
    ctx.apt_proc = (proc, log_fh)


def _dump_apt_tail(apt_log: Path) -> None:
    if not apt_log.is_file():
        return
    warn(f"apt install log tail ({apt_log}):")
    for line in apt_log.read_text(encoding="utf-8", errors="replace").splitlines()[-50:]:
        print(line, flush=True)


def cleanup_apt_install(ctx: BuildContext) -> None:
    if ctx.apt_proc is None:
        return
    proc, log_fh = ctx.apt_proc
    if proc.poll() is None:
        run(["sudo", "kill", "-TERM", str(proc.pid)], check=False)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            run(["sudo", "kill", "-9", str(proc.pid)], check=False)
            proc.wait()
    log_fh.close()
    ctx.apt_proc = None


def wait_for_apt(ctx: BuildContext) -> None:
    if ctx.apt_proc is None:
        return
    proc, log_fh = ctx.apt_proc
    log(f"Waiting for background apt install (PID {proc.pid})...")
    deadline = time.monotonic() + 600
    while proc.poll() is None:
        if time.monotonic() >= deadline:
            run(["sudo", "kill", "-9", str(proc.pid)], check=False)
            log_fh.close()
            ctx.apt_proc = None
            _dump_apt_tail(ctx.apt_log)
            fail(f"Background apt install timed out after 600s — killed PID {proc.pid}")
        time.sleep(5)

    rc = proc.wait()
    log_fh.close()
    ctx.apt_proc = None

    if rc != 0:
        _dump_apt_tail(ctx.apt_log)
        fail("Background apt install failed!")

    apt_cache = ctx.home / ".apt-cache"
    apt_cache.mkdir(parents=True, exist_ok=True)
    archives = Path("/var/cache/apt/archives")
    if archives.is_dir():
        for deb in archives.glob("*.deb"):
            shutil.copy2(deb, apt_cache / deb.name)
    ok("Dependencies installed")
