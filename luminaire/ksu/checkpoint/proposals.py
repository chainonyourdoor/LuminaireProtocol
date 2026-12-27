# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🗳️ CHECKPOINT — Skip Proposals & Manifest Push
# ======================================================

from __future__ import annotations

import base64
import json
import random
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from luminaire.ksu.checkpoint.manifest import _load_manifest, _save_manifest
from luminaire.ksu.mirrors import mirror_source_url
from luminaire.proc import fail, git, git_quiet, run_split, warn
from luminaire.registry import Features


def _component_label(key: str, features: Features) -> str:
    if key.startswith("susfs_"):
        fork = key.removeprefix("susfs_")
        return f"SuSFS ({features.variant_display_name(fork)})"
    for _, meta in features.data.get("ksu", {}).items():
        name = str(meta.get("name", key))
        mirror = meta.get("mirror", {})
        if mirror.get("susfs_key") == key:
            return f"{name} ({mirror.get('susfs_branch', 'builtin')})"
        extras = meta.get("extras", {})
        if isinstance(extras, dict) and extras.get("key") == key:
            return f"{name} (extras)"
    return features.variant_display_name(key)


def _commit_url(key: str, ref: str, features: Features, kernel_version: str) -> str:
    base = mirror_source_url(key, features, kernel_version).removesuffix(".git")
    if not base:
        return ""
    if "gitlab.com" in base:
        return f"{base}/-/commit/{ref}"
    return f"{base}/commit/{ref}"


def _git_auth_env(token: str) -> dict[str, str]:
    auth = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {auth}",
        "GIT_AUTHOR_NAME": "luminaire-bot",
        "GIT_AUTHOR_EMAIL": "luminaire-bot@users.noreply.github.com",
        "GIT_COMMITTER_NAME": "luminaire-bot",
        "GIT_COMMITTER_EMAIL": "luminaire-bot@users.noreply.github.com",
    }


def _proposal_prefix(branch: str, key: str, kernel_version: str) -> str:
    scope = "" if branch == "main" else f"{branch.replace('/', '-')}/"
    return f"skip/{scope}{key}-{kernel_version}-"


def _open_proposals(repo: str, prefix: str) -> list[tuple[str, str]]:
    proc = run_split([
        "gh", "pr", "list", "--repo", repo, "--state", "open", "--limit", "100",
        "--json", "number,headRefName",
    ])
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    out: list[tuple[str, str]] = []
    for item in json.loads(proc.stdout):
        head = item.get("headRefName", "")
        if head.startswith(prefix):
            out.append((str(item["number"]), head))
    return out


def _close_proposals(repo: str, prefix: str, comment: str, keep_branch: str = "") -> None:
    for number, branch in _open_proposals(repo, prefix):
        if branch == keep_branch:
            continue
        proc = run_split(["gh", "pr", "close", number, "--repo", repo, "--delete-branch", "--comment", comment])
        if proc.returncode != 0:
            warn(f"checkpoint: couldn't close proposal #{number}")


def _prune_proposal_branches(repo: str, remote_url: str, git_env: dict[str, str]) -> None:
    open_proc = run_split(["gh", "pr", "list", "--repo", repo, "--state", "open", "--limit", "100", "--json", "headRefName"])
    all_proc = run_split(["gh", "pr", "list", "--repo", repo, "--state", "all", "--limit", "200", "--json", "headRefName,state"])
    open_set = {p["headRefName"] for p in json.loads(open_proc.stdout)} if open_proc.returncode == 0 and open_proc.stdout.strip() else set()
    finished_set = (
        {p["headRefName"] for p in json.loads(all_proc.stdout) if p.get("state") != "OPEN"}
        if all_proc.returncode == 0 and all_proc.stdout.strip()
        else set()
    )
    ls_proc = run_split(["git", "ls-remote", "--heads", remote_url, "refs/heads/skip/*"], env=git_env)
    if ls_proc.returncode != 0:
        return
    for line in ls_proc.stdout.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        branch = parts[1].removeprefix("refs/heads/")
        if branch in open_set or branch not in finished_set:
            continue
        if run_split(["git", "push", "-q", remote_url, "--delete", branch], env=git_env).returncode != 0:
            still_there = run_split(["git", "ls-remote", "--exit-code", "--heads", remote_url, branch], env=git_env)
            if still_there.returncode == 0:
                warn(f"checkpoint: couldn't delete stale branch {branch}")


def _apply_and_push_worktree(
    root_dir: Path,
    remote_url: str,
    branch: str,
    manifest_rel: str,
    git_env: dict[str, str],
    mutator: Callable[[dict[str, Any]], list[str]],
) -> None:
    max_attempts = 12
    for attempt in range(1, max_attempts + 1):
        if git_quiet("fetch", remote_url, branch, cwd=root_dir, env=git_env) != 0:
            warn(f"checkpoint: fetch failed (attempt {attempt}/{max_attempts}) — retrying...")
            time.sleep(random.uniform(2, 6))
            continue

        tree = Path(tempfile.mkdtemp(prefix="luminaire-ckpt-"))
        try:
            git("worktree", "add", "-q", "--detach", str(tree), "FETCH_HEAD", cwd=root_dir)
            manifest_file = tree / manifest_rel
            data = _load_manifest(manifest_file)
            messages = mutator(data)
            if not messages:
                return
            _save_manifest(manifest_file, data)
            commit_msg = messages[0] if len(messages) == 1 else "\n".join([messages[0], "", *messages[1:]])

            git("add", manifest_rel, cwd=tree, env=git_env)
            if run_split(["git", "diff", "--cached", "--quiet"], cwd=tree, env=git_env).returncode == 0:
                return
            git("commit", "-q", "--no-gpg-sign", "-m", commit_msg, cwd=tree, env=git_env)
            if run_split(["git", "push", "-q", remote_url, f"HEAD:{branch}"], cwd=tree, env=git_env).returncode == 0:
                return
            warn(f"checkpoint: push conflict (attempt {attempt}/{max_attempts}) — retrying...")
        finally:
            run_split(["git", "worktree", "remove", "--force", str(tree)], cwd=root_dir)
            shutil.rmtree(tree, ignore_errors=True)
        time.sleep(random.uniform(2, 7))

    fail(f"checkpoint: failed to push manifest update after {max_attempts} attempts")


def _push_proposal_branch(
    root_dir: Path,
    remote_url: str,
    base_branch: str,
    manifest_rel: str,
    key: str,
    ref: str,
    proposal_branch: str,
    kernel_version: str,
    git_env: dict[str, str],
    features: Features,
) -> bool:
    if git_quiet("fetch", remote_url, base_branch, cwd=root_dir, env=git_env) != 0:
        return False
    tree = Path(tempfile.mkdtemp(prefix="luminaire-prop-"))
    try:
        git("worktree", "add", "-q", "--detach", str(tree), "FETCH_HEAD", cwd=root_dir)
        git("checkout", "-q", "-b", proposal_branch, cwd=tree, env=git_env)
        manifest_file = tree / manifest_rel
        data = _load_manifest(manifest_file)
        entry = data.setdefault(key, {"pin": "", "skip": []})
        if ref in entry.get("skip", []):
            return False
        skip = list(dict.fromkeys([*entry.get("skip", []), ref]))
        entry["skip"] = skip
        _save_manifest(manifest_file, data)
        git("add", manifest_rel, cwd=tree, env=git_env)
        if run_split(["git", "diff", "--cached", "--quiet"], cwd=tree, env=git_env).returncode == 0:
            return False
        git(
            "commit", "-q", "--no-gpg-sign",
            "-m", f"CHECKPOINT: skip {_component_label(key, features)} {ref[:7]} ({kernel_version})",
            cwd=tree, env=git_env,
        )
        return run_split(["git", "push", "-q", "--force", remote_url, proposal_branch], cwd=tree, env=git_env).returncode == 0
    finally:
        run_split(["git", "worktree", "remove", "--force", str(tree)], cwd=root_dir)
        shutil.rmtree(tree, ignore_errors=True)
