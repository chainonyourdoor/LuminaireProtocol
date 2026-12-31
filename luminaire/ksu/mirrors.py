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
import urllib.parse
from pathlib import Path

from luminaire.net import git_remote
from luminaire.proc import fail, git, log, ok, run_split, warn
from luminaire.registry import Features

_DEFAULT_ROOT = Path(__file__).resolve().parent.parent.parent


def _resolve_features(features: Features | None = None) -> Features:
    return features if features is not None else Features.load(_DEFAULT_ROOT)


def mirror_owner() -> str:
    return os.environ.get("MIRROR_OWNER", "dikafarabian")


def mirror_repo(key: str, features: Features | None = None) -> str:
    entry = _resolve_features(features).mirror_catalog().get(key)
    name = entry.get("repo", "") if entry else ""
    return f"{mirror_owner()}/{name}" if name else ""


def mirror_clone_url(key: str, features: Features | None = None) -> str:
    repo = mirror_repo(key, features)
    return f"https://github.com/{repo}.git" if repo else ""


def mirror_source_url(key: str, features: Features | None = None, kernel_version: str = "") -> str:
    reg = _resolve_features(features)
    if key.startswith("susfs_") and kernel_version:
        override = reg.susfs_repo_override(key.removeprefix("susfs_"), kernel_version)
        if override:
            return override
    entry = reg.mirror_catalog().get(key)
    return entry.get("upstream", "") if entry else ""


def mirror_susfs_prefix(key: str, features: Features | None = None, kernel_version: str = "") -> str:
    if not key.startswith("susfs_"):
        return ""
    reg = _resolve_features(features)
    url = mirror_source_url(key, reg, kernel_version)
    default_url = reg.mirror_catalog().get(key, {}).get("upstream", "")
    if not url or url == default_url:
        return ""
    path = urllib.parse.urlparse(url).path.strip("/")
    owner = path.split("/", 1)[0] if path else ""
    return f"{owner}/" if owner else ""


def checkpoint_branch() -> str:
    return os.environ.get("CHECKPOINT_BRANCH") or os.environ.get("GITHUB_REF_NAME") or "main"


def setup_mirror_auth(root_dir: Path | None = None) -> None:
    token = os.environ.get("MIRROR_TOKEN", "").strip()
    if not token:
        fail("mirror access: MIRROR_TOKEN is not set")

    features = Features.load(root_dir or _DEFAULT_ROOT)
    catalog = features.mirror_catalog()
    auth = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
    print(f"::add-mask::{auth}", flush=True)

    for repo in sorted({mirror_repo(k, features) for k in catalog if mirror_repo(k, features)}):
        git("config", "--global", f"http.https://github.com/{repo}.git.extraheader", f"Authorization: Basic {auth}")

    probe_key = next(iter(features.tokens("ksu")), "ksu")
    probe = git_remote("ls-remote", "--heads", mirror_clone_url(probe_key, features), timeout=60)
    if probe.returncode != 0:
        fail(f"mirror access: {mirror_repo(probe_key, features)} not reachable with the token")
    ok("mirror access ready")


def _version_sort_key(tag: str) -> list[tuple[int, int | str]]:
    parts = re.split(r"(\d+)", tag)
    return [(0, int(p)) if p.isdigit() else (1, p) for p in parts if p]


def mirror_head_sha(key: str, branch: str, features: Features | None = None, kernel_version: str = "") -> str:
    reg = _resolve_features(features)
    url = mirror_clone_url(key, reg)
    if not url:
        return ""
    prefix = mirror_susfs_prefix(key, reg, kernel_version)
    proc = git_remote("ls-remote", "--heads", url, f"refs/heads/{prefix}{branch}", timeout=60)
    if proc.returncode != 0:
        return ""
    for line in proc.stdout.splitlines():
        parts = line.split()
        if parts:
            return parts[0]
    return ""


def mirror_latest_tag(key: str, features: Features | None = None) -> str:
    url = mirror_clone_url(key, features)
    if not url:
        return ""
    proc = git_remote("ls-remote", "--tags", url, "refs/tags/v[0-9]*", timeout=60)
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


def mirror_tag_sha(key: str, tag: str, features: Features | None = None) -> str:
    url = mirror_clone_url(key, features)
    if not url:
        return ""
    proc = git_remote("ls-remote", "--tags", url, f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}", timeout=60)
    if proc.returncode != 0:
        return ""
    sha = ""
    for line in proc.stdout.splitlines():
        parts = line.split()
        if parts:
            sha = parts[0]
    return sha


def mirror_branch_commit_count(key: str, features: Features | None = None) -> str:
    reg = _resolve_features(features)
    branch = reg.mirror_catalog().get(key, {}).get("version_branch", "")
    url = mirror_clone_url(key, reg)
    if not branch or not url:
        return ""
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        if git_remote("clone", "-q", "--bare", "--filter=tree:0", "--single-branch", "-b", branch, url, str(tmp)).returncode != 0:
            return ""
        proc = run_split(["git", "-C", str(tmp), "rev-list", "--count", "HEAD"])
        return proc.stdout.strip() if proc.returncode == 0 else ""


def mirror_branch_file(key: str, path: str, features: Features | None = None) -> str:
    reg = _resolve_features(features)
    branch = reg.mirror_catalog().get(key, {}).get("version_branch", "")
    url = mirror_clone_url(key, reg)
    if not branch or not url:
        return ""
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        if git_remote("clone", "-q", "--bare", "--depth=1", "-b", branch, url, str(tmp)).returncode != 0:
            return ""
        proc = run_split(["git", "-C", str(tmp), "show", f"HEAD:{path}"])
        return proc.stdout if proc.returncode == 0 else ""


def mirror_clone(key: str, target_dir: Path, ref: str, features: Features | None = None) -> bool:
    if not ref or target_dir.exists():
        return False
    reg = _resolve_features(features)
    url = mirror_clone_url(key, reg)
    if not url:
        return False

    repo = mirror_repo(key, reg)
    log(f"mirror: cloning {key} from {repo}...")
    if git_remote("clone", "-q", "--no-checkout", url, str(target_dir)).returncode != 0:
        warn(f"mirror: {key} — {repo} not reachable")
        shutil.rmtree(target_dir, ignore_errors=True)
        return False

    if run_split(["git", "-C", str(target_dir), "checkout", "-q", ref]).returncode != 0:
        fetched = git_remote("-C", str(target_dir), "fetch", "-q", "origin", f"refs/pins/{ref[:12]}")
        checked = run_split(["git", "-C", str(target_dir), "checkout", "-q", ref]) if fetched.returncode == 0 else fetched
        if checked.returncode != 0:
            warn(f"mirror: {key} — ref {ref[:12]} not found on {repo}")
            shutil.rmtree(target_dir, ignore_errors=True)
            return False

    ok(f"mirror: {key} ready at {ref[:12]}")
    return True


def mirror_commit_patch(key: str, ref: str, offset: int = 0, features: Features | None = None) -> str:
    url = mirror_clone_url(key, features)
    if not url or not ref:
        return ""
    rev = ref if offset == 0 else f"{ref}~{offset}"
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        if git_remote("clone", "-q", "--bare", "--filter=blob:none", url, str(tmp)).returncode != 0:
            return ""
        proc = run_split(["git", "-C", str(tmp), "format-patch", "-1", "--stdout", rev])
        if proc.returncode != 0:
            fetched = git_remote("-C", str(tmp), "fetch", "-q", "origin", f"refs/pins/{ref[:12]}")
            if fetched.returncode == 0:
                proc = run_split(["git", "-C", str(tmp), "format-patch", "-1", "--stdout", rev])
        return proc.stdout if proc.returncode == 0 else ""
