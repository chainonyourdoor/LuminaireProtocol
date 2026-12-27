# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🔭 CHECKPOINT — Candidate Scout
# ======================================================

from __future__ import annotations

import os
from pathlib import Path

from luminaire.ksu.checkpoint.manifest import _load_manifest, _resolve_component
from luminaire.ksu.mirrors import mirror_head_sha, mirror_latest_tag, mirror_tag_sha
from luminaire.proc import fail, github_env, log, warn
from luminaire.registry import Features


def run_scout(root_dir: Path) -> None:
    features = Features.load(root_dir)
    kernel_version = os.environ.get("KERNEL_VERSION", "").strip()
    if not kernel_version:
        fail("scout: KERNEL_VERSION not set")
    android_version = features.resolve_android_version(kernel_version)
    manifest_path = root_dir / "kernel" / "manifests" / f"{android_version}-{kernel_version}.json"
    if not manifest_path.is_file():
        warn(f"scout: no manifest yet for kernel {kernel_version} — treating as no pins/candidates yet")
    manifest = _load_manifest(manifest_path)

    variant = os.environ.get("KERNEL_VARIANT", "VANILLA").strip().upper()
    susfs_active = os.environ.get("SUSFS_ENABLED", "false").lower() == "true" and variant != "VANILLA"
    run_mode = os.environ.get("RUN_MODE", "Build").strip()

    def _emit(key: str, prefix: str, latest: str, label: str) -> None:
        if not latest and run_mode.upper() != "RELEASE":
            warn(f"scout: couldn't read latest {label} from the mirror — using pinned ref")
        ref, is_cand = _resolve_component(manifest, key, prefix, latest, run_mode)
        github_env(f"{prefix}_REF", ref)
        github_env(f"CANDIDATE_{prefix}", "true" if is_cand else "false")

    def _track_commit(key: str, prefix: str, label: str, branch: str) -> None:
        latest = "" if run_mode.upper() == "RELEASE" else mirror_head_sha(key, branch, features, kernel_version)
        _emit(key, prefix, latest, label)

    def _track_release(key: str, prefix: str, label: str, source_key: str) -> None:
        latest = ""
        if run_mode.upper() != "RELEASE":
            tag = mirror_latest_tag(source_key, features)
            if tag:
                latest = mirror_tag_sha(source_key, tag, features)
        _emit(key, prefix, latest, f"{label} release")

    def _track_susfs(key: str, prefix: str, label: str, suffix: str = "") -> None:
        branch = f"gki-{android_version}-{kernel_version}{suffix}"
        latest = "" if run_mode.upper() == "RELEASE" else mirror_head_sha(key, branch, features, kernel_version)
        _emit(key, prefix, latest, label)

    if variant == "VANILLA":
        log("scout: VANILLA — nothing to track")
        return

    token = variant.lower()
    meta = features.feature_meta("ksu", token)
    if not meta:
        fail(f"scout: unknown root solution '{variant}'")

    name = str(meta.get("name", variant))
    mirror = meta.get("mirror", {})
    extras = meta.get("extras", {})
    susfs_cfg = meta.get("susfs", {})

    susfs_key = str(mirror.get("susfs_key", ""))
    if susfs_active and susfs_key:
        susfs_branch = str(mirror.get("susfs_branch", "builtin"))
        _track_commit(susfs_key, susfs_key.upper(), f"{name} ({susfs_branch})", susfs_branch)
    elif mirror.get("track") == "release":
        source_key = susfs_key or token
        _track_release(token, token.upper(), name, source_key)
    else:
        branch = str(mirror.get("branch", "main"))
        _track_commit(token, token.upper(), f"{name} ({branch})", branch)

    if isinstance(extras, dict) and extras.get("key"):
        ekey = str(extras["key"])
        ebranch = str(extras.get("branch", "main"))
        _track_commit(ekey, ekey.upper(), f"{name} extras ({ebranch})", ebranch)

    if susfs_active:
        skey = f"susfs_{token}"
        suffix = str(susfs_cfg.get("branch_suffix", ""))
        _track_susfs(skey, skey.upper(), f"SuSFS ({name})", suffix)
