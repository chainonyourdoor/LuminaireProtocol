# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🪞 KSU — Private Mirror Access & Operations
# ======================================================

from __future__ import annotations

import base64
import os
import re
import shutil
import tempfile
from pathlib import Path

from luminaire.registry import Features
from luminaire.proc import fail, git, git_quiet, log, retry_rc, run_split, warn

MIRROR_SOURCE_URL = {
    "bakasu": "https://github.com/Baka-SU/BakaSU",
    "sukisu_builtin": "https://git.nya.shirkneko.top:20003/shirkneko/SukiSU",
    "sukisu": "https://git.nya.shirkneko.top:20003/shirkneko/SukiSU",
    "ksunext": "https://github.com/pershoot/KernelSU-Next",
    "kowsu": "https://github.com/KOWX712/KernelSU",
    "finasu": "https://github.com/LyraVoid/FinaSU",
    "midorisu": "https://github.com/KOWX712/KernelSU",
    "midorisu_kow": "https://github.com/midori01/KernelSU",
    "ksu": "https://github.com/tiann/KernelSU",
    "susfs_bakasu": "https://gitlab.com/simonpunk/susfs4ksu.git",
    "susfs_sukisu": "https://gitlab.com/simonpunk/susfs4ksu.git",
    "susfs_ksunext": "https://gitlab.com/simonpunk/susfs4ksu.git",
    "susfs_kowsu": "https://gitlab.com/simonpunk/susfs4ksu.git",
    "susfs_finasu": "https://gitlab.com/simonpunk/susfs4ksu.git",
    "susfs_midorisu": "https://gitlab.com/simonpunk/susfs4ksu.git",
    "susfs_ksu": "https://gitlab.com/simonpunk/susfs4ksu.git",
}

MIRROR_VERSION_BRANCH = {
    "sukisu_builtin": "main",
    "sukisu": "main",
    "ksunext": "dev",
    "midorisu_kow": "main",
}

MIRROR_REPO_NAMES = {
    "bakasu": "BakaSU",
    "sukisu_builtin": "SukiSU-Nova",
    "sukisu": "SukiSU-Nova",
    "ksunext": "KernelSU-Next",
    "kowsu": "KowSU",
    "finasu": "FinaSU",
    "midorisu": "KowSU",
    "midorisu_kow": "MidoriSU",
    "ksu": "KernelSU",
    "susfs_bakasu": "susfs4ksu",
    "susfs_sukisu": "susfs4ksu",
    "susfs_ksunext": "susfs4ksu",
    "susfs_kowsu": "susfs4ksu",
    "susfs_finasu": "susfs4ksu",
    "susfs_midorisu": "susfs4ksu",
    "susfs_ksu": "susfs4ksu",
}


def mirror_owner() -> str:
    return os.environ.get("MIRROR_OWNER", "dikafarabian")


def mirror_repo(key: str) -> str:
    name = MIRROR_REPO_NAMES.get(key, "")
    return f"{mirror_owner()}/{name}" if name else ""


def mirror_clone_url(key: str) -> str:
    repo = mirror_repo(key)
    return f"https://github.com/{repo}.git" if repo else ""


def mirror_source_url(key: str, features: Features | None = None, kernel_version: str = "") -> str:
    if key.startswith("susfs_") and features is not None and kernel_version:
        override = features.susfs_repo_override(key.removeprefix("susfs_"), kernel_version)
        if override:
            return override
    return MIRROR_SOURCE_URL.get(key, "")


def mirror_susfs_prefix(key: str, features: Features | None = None, kernel_version: str = "") -> str:
    if not key.startswith("susfs_"):
        return ""
    url = mirror_source_url(key, features, kernel_version)
    if not url or url == MIRROR_SOURCE_URL.get(key, ""):
        return ""
    owner = url.removeprefix("https://gitlab.com/").split("/", 1)[0]
    return f"{owner}/"


def checkpoint_branch() -> str:
    return os.environ.get("CHECKPOINT_BRANCH") or os.environ.get("GITHUB_REF_NAME") or "main"


def setup_mirror_auth() -> None:
    token = os.environ.get("MIRROR_TOKEN", "").strip()
    if not token:
        fail("mirror access: MIRROR_TOKEN is not set")

    auth = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
    print(f"::add-mask::{auth}", flush=True)

    for repo in sorted({mirror_repo(k) for k in MIRROR_REPO_NAMES}):
        git("config", "--global", f"http.https://github.com/{repo}.git.extraheader", f"Authorization: Basic {auth}")

    probe = run_split(["git", "ls-remote", "--heads", mirror_clone_url("ksu")], timeout=60)
    if probe.returncode != 0:
        fail(f"mirror access: {mirror_repo('ksu')} not reachable with the token")
    log("mirror access ready ✅")


def _version_sort_key(tag: str) -> list[tuple[int, int | str]]:
    parts = re.split(r"(\d+)", tag)
    return [(0, int(p)) if p.isdigit() else (1, p) for p in parts if p]


def mirror_head_sha(key: str, branch: str, features: Features | None = None, kernel_version: str = "") -> str:
    url = mirror_clone_url(key)
    if not url:
        return ""
    prefix = mirror_susfs_prefix(key, features, kernel_version)
    proc = run_split(["git", "ls-remote", "--heads", url, f"refs/heads/{prefix}{branch}"], timeout=60)
    if proc.returncode != 0:
        return ""
    for line in proc.stdout.splitlines():
        parts = line.split()
        if parts:
            return parts[0]
    return ""


def mirror_latest_tag(key: str) -> str:
    url = mirror_clone_url(key)
    if not url:
        return ""
    proc = run_split(["git", "ls-remote", "--tags", url, "refs/tags/v[0-9]*"], timeout=60)
    if proc.returncode != 0:
        return ""
    tags: set[str] = set()
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        tag = parts[1].removeprefix("refs/tags/").removesuffix("^{}")
        if tag:
            tags.add(tag)
    if not tags:
        return ""
    return sorted(tags, key=_version_sort_key)[-1]


def mirror_tag_sha(key: str, tag: str) -> str:
    url = mirror_clone_url(key)
    if not url:
        return ""
    proc = run_split(["git", "ls-remote", "--tags", url, f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}"], timeout=60)
    if proc.returncode != 0:
        return ""
    sha = ""
    for line in proc.stdout.splitlines():
        parts = line.split()
        if parts:
            sha = parts[0]
    return sha


def mirror_branch_commit_count(key: str) -> str:
    branch = MIRROR_VERSION_BRANCH.get(key, "")
    url = mirror_clone_url(key)
    if not branch or not url:
        return ""
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        if git_quiet("clone", "-q", "--bare", "--filter=tree:0", "--single-branch", "-b", branch, url, str(tmp)) != 0:
            return ""
        proc = run_split(["git", "-C", str(tmp), "rev-list", "--count", "HEAD"])
        return proc.stdout.strip() if proc.returncode == 0 else ""


def mirror_clone(key: str, target_dir: Path, ref: str) -> bool:
    if not ref or target_dir.exists():
        return False
    url = mirror_clone_url(key)
    if not url:
        return False

    log(f"mirror: cloning {key} from {mirror_repo(key)}...")
    if not retry_rc(3, lambda: git_quiet("clone", "-q", "--no-checkout", url, str(target_dir))):
        warn(f"mirror: {key} — {mirror_repo(key)} not reachable")
        shutil.rmtree(target_dir, ignore_errors=True)
        return False

    if run_split(["git", "-C", str(target_dir), "checkout", "-q", ref]).returncode != 0:
        fetched = run_split(["git", "-C", str(target_dir), "fetch", "-q", "origin", f"refs/pins/{ref[:12]}"])
        checked = run_split(["git", "-C", str(target_dir), "checkout", "-q", ref]) if fetched.returncode == 0 else fetched
        if checked.returncode != 0:
            warn(f"mirror: {key} — ref {ref[:12]} not found on {mirror_repo(key)}")
            shutil.rmtree(target_dir, ignore_errors=True)
            return False

    log(f"mirror: {key} ready at {ref[:12]} ✅")
    return True


def mirror_commit_patch(key: str, ref: str, offset: int = 0) -> str:
    url = mirror_clone_url(key)
    if not url:
        return ""
    rev = ref if offset == 0 else f"{ref}~{offset}"
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        if not retry_rc(3, lambda: git_quiet("clone", "-q", "--bare", "--filter=blob:none", url, str(tmp))):
            return ""
        proc = run_split(["git", "-C", str(tmp), "format-patch", "-1", "--stdout", rev])
        return proc.stdout if proc.returncode == 0 else ""
