# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🚦 KSU — Checkpoint Scout & Engine
# ======================================================

from __future__ import annotations

import base64
import json
import os
import random
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from luminaire.ksu.mirrors import (
    checkpoint_branch,
    mirror_head_sha,
    mirror_latest_tag,
    mirror_source_url,
    mirror_tag_sha,
)
from luminaire.proc import fail, git, git_quiet, github_env, log, run_split, warn
from luminaire.registry import Features

_DEFAULT_ROOT = Path(__file__).resolve().parent.parent.parent


def _load_manifest(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _save_manifest(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _resolve_component(manifest: dict[str, Any], key: str, prefix: str, latest: str, run_mode: str) -> tuple[str, bool]:
    entry = manifest.get(key, {})
    pinned = entry.get("pin", "")
    skip_list = list(entry.get("skip", []))

    if run_mode.upper() == "RELEASE":
        if not pinned:
            fail(f"scout: RUN_MODE=Release but no {key} pin exists yet — run a Build first.")
        log(f"{prefix}: Release mode — pinned to {pinned[:12]} (no mirror check)")
        return pinned, False

    if not latest:
        log(f"{prefix}: no candidate available — using pin {pinned[:12]}")
        return pinned, False

    if latest == pinned:
        log(f"{prefix}: up to date at {pinned[:12]}")
        return pinned, False

    if latest in skip_list:
        if pinned:
            warn(f"{prefix}: latest {latest[:12]} is on the skip list — keeping pin {pinned[:12]}")
            return pinned, False
        warn(f"{prefix}: latest {latest[:12]} is on the skip list and no pin exists — retrying it as a last-resort candidate to break the deadlock")
        return latest, True

    log(f"{prefix}: new candidate {latest[:12]} (pin: {pinned or 'none'}) — will verify this build")
    return latest, True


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


def _failure_stage() -> str:
    if os.environ.get("CHECKPOINT_PRE_VARIANT_OK", "false") != "true":
        return "setup"
    if os.environ.get("CHECKPOINT_VARIANT_OK", "false") == "true" and os.environ.get("CHECKPOINT_ADDONS_OK", "false") != "true":
        return "core_addons"
    if os.environ.get("CHECKPOINT_ADDONS_OK", "false") == "true" and os.environ.get("CHECKPOINT_BUILD_OK", "false") == "true":
        return "release"
    return "candidate"


def _is_candidate(key: str) -> bool:
    return os.environ.get(f"CANDIDATE_{key.upper()}", "false") == "true"


def _candidate_ref(key: str) -> str:
    return os.environ.get(f"{key.upper()}_REF", "")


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


def derive_checkpoint_components(variant: str, susfs_enabled: bool, features: Features | None = None) -> list[str]:
    reg = features if features is not None else Features.load(_DEFAULT_ROOT)
    variant_key = variant.lower()
    meta = reg.feature_meta("ksu", variant_key)
    mirror = meta.get("mirror", {})
    extras = meta.get("extras", {})
    if susfs_enabled:
        fork_key = str(mirror.get("susfs_key") or variant_key)
        components = [fork_key, f"susfs_{variant_key}"]
    else:
        components = [variant_key]
    if isinstance(extras, dict) and extras.get("key"):
        components.append(str(extras["key"]))
    return components


def _release_tag_components(features: Features, components: list[str]) -> list[str]:
    tracked: list[str] = []
    for _, meta in features.data.get("ksu", {}).items():
        mirror = meta.get("mirror", {})
        susfs_key = str(mirror.get("susfs_key", ""))
        if mirror.get("track") == "release" and susfs_key and susfs_key in components:
            tracked.append(susfs_key)
    return tracked


def run_checkpoint_engine(root_dir: Path, raw_outcome: str, components: list[str]) -> None:
    features = Features.load(root_dir)
    kernel_version = os.environ.get("KERNEL_VERSION", "").strip()
    if not kernel_version:
        fail("checkpoint: KERNEL_VERSION not set")

    android_version = features.resolve_android_version(kernel_version)
    manifest_rel = f"kernel/manifests/{android_version}-{kernel_version}.json"
    branch = checkpoint_branch()
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("PERSONAL_TOKEN", "")
    if not token:
        fail(f"checkpoint: PERSONAL_TOKEN not set — cannot push to {repo}")

    outcome = raw_outcome if raw_outcome in ("success", "failure") else "inconclusive"
    remote_url = f"https://github.com/{repo}.git"
    git_env = _git_auth_env(token)

    candidates = [(k, _candidate_ref(k)) for k in components if _is_candidate(k)]

    tag_updates: dict[str, str] = {}
    if outcome == "success":
        for tag_key in _release_tag_components(features, components):
            tag = mirror_latest_tag(tag_key, features)
            if re.match(r"^[A-Za-z0-9._-]+$", tag):
                tag_updates[tag_key] = tag
            else:
                warn(f"checkpoint: {tag_key} release tag unreadable from the mirror — keeping the saved one")

    final_ver_raw = os.environ.get("FINAL_KSU_VERSION_CODE", "").strip()
    final_ver = int(final_ver_raw) if (outcome == "success" and final_ver_raw.isdigit()) else None
    primary_key = components[0] if components else ""

    promoted: list[tuple[str, str]] = []

    if outcome == "success":
        def _mutate_success(data: dict[str, Any]) -> list[str]:
            promoted.clear()
            msgs: list[str] = []
            for tag_key, new_tag in tag_updates.items():
                entry = data.get(tag_key, {})
                if entry.get("pin") and entry.get("tag", "") != new_tag:
                    entry["tag"] = new_tag
                    msgs.append(f"CHECKPOINT: tag {_component_label(tag_key, features)} {new_tag} ({kernel_version})")

            if final_ver is not None and primary_key:
                entry = data.setdefault(primary_key, {"pin": "", "skip": []})
                prev_ver = entry.get("version")
                if isinstance(prev_ver, int) and final_ver < prev_ver:
                    warn(f"checkpoint: {primary_key} version code DROPPED {prev_ver} -> {final_ver} — last good value kept")
                elif prev_ver != final_ver:
                    entry["version"] = final_ver
                    msgs.append(f"CHECKPOINT: version {_component_label(primary_key, features)} {final_ver} ({kernel_version})")

            for key, ref in candidates:
                entry = data.setdefault(key, {"pin": "", "skip": []})
                prev_pin = entry.get("pin", "")
                if prev_pin == ref and ref not in entry.get("skip", []):
                    continue
                log(f"checkpoint: promoting {key} pin to {ref[:12]} (kernel {kernel_version})")
                entry["pin"] = ref
                entry["skip"] = [s for s in entry.get("skip", []) if s != ref]
                for partner in components:
                    if partner != key and partner in data:
                        data[partner]["skip"] = []
                if prev_pin:
                    msgs.append(f"CHECKPOINT: pin {_component_label(key, features)} {prev_pin[:7]} -> {ref[:7]} ({kernel_version})")
                else:
                    msgs.append(f"CHECKPOINT: pin {_component_label(key, features)} {ref[:7]} ({kernel_version})")
                promoted.append((key, ref))
            return msgs

        _apply_and_push_worktree(root_dir, remote_url, branch, manifest_rel, git_env, _mutate_success)

        for key, ref in promoted:
            _close_proposals(repo, _proposal_prefix(branch, key, kernel_version), f"Closed: a newer build passed, pin moved to `{ref[:7]}`.")
            for partner in components:
                if partner == key:
                    continue
                _close_proposals(
                    repo,
                    _proposal_prefix(branch, partner, kernel_version),
                    f"Closed: {_component_label(key, features)} moved to pin `{ref[:7]}`, skip list reset.",
                )

    _prune_proposal_branches(repo, remote_url, git_env)

    if not candidates:
        log("checkpoint: no candidate ref used this run — nothing to update")
        return

    if outcome == "inconclusive":
        log(f"checkpoint: build ended '{raw_outcome}' (cancelled, timed out or skipped) — candidates left untouched")
        return

    if outcome == "failure":
        stage = _failure_stage()
        tail = f"not in ksu/compile (kernel {kernel_version})"
        local_manifest = _load_manifest(root_dir / manifest_rel)
        stage_label = "kernel compile" if os.environ.get("CHECKPOINT_VARIANT_OK", "false") == "true" else "root solution / SuSFS setup"
        server_url = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
        run_id = os.environ.get("GITHUB_RUN_ID", "")
        run_url = f"{server_url}/{repo}/actions/runs/{run_id}"

        for key, ref in candidates:
            if stage == "setup":
                log(f"checkpoint: {key} candidate {ref[:12]} left untouched — build failed before root solution (setup/source), {tail}")
                continue
            if stage == "core_addons":
                log(f"checkpoint: {key} candidate {ref[:12]} left untouched — build failed in an unrelated stage (patch/addons), {tail}")
                continue
            if stage == "release":
                log(f"checkpoint: {key} candidate {ref[:12]} left untouched — build failed in an unrelated stage (verify/package), {tail}")
                continue
            if key.startswith("susfs_") and os.environ.get("CHECKPOINT_ROOT_OK", "false") != "true":
                log(f"checkpoint: {key} candidate {ref[:12]} left untouched — build failed in the root solution step before SuSFS was applied, {tail}")
                continue
            if ref in local_manifest.get(key, {}).get("skip", []):
                log(f"checkpoint: {key} candidate {ref[:12]} is already in the skip list — skipping duplicate proposal")
                continue

            warn(f"checkpoint: {key} candidate {ref[:12]} failed on kernel {kernel_version} — not skipped yet, opening proposal for approval")
            prefix = _proposal_prefix(branch, key, kernel_version)
            prop_branch = f"{prefix}{ref[:12]}"
            existing = _open_proposals(repo, prefix)
            if any(b == prop_branch for _, b in existing):
                log(f"checkpoint: proposal for {key} {ref[:12]} is already open")
                continue

            _close_proposals(repo, prefix, f"Superseded by `{ref[:7]}`.", keep_branch=prop_branch)
            if not _push_proposal_branch(root_dir, remote_url, branch, manifest_rel, key, ref, prop_branch, kernel_version, git_env, features):
                warn(f"checkpoint: couldn't push proposal branch for {key}")
                continue

            label = _component_label(key, features)
            pin = local_manifest.get(key, {}).get("pin", "")
            pin_display = f"`{pin[:7]}`" if pin else "none"
            commit_link = _commit_url(key, ref, features, kernel_version)

            lines = [
                f"**{label}** `{ref[:7]}` failed to build on {kernel_version} ({stage_label}).",
                "",
                f"- Current pin: {pin_display}",
            ]
            if commit_link:
                lines.append(f"- Commit: {commit_link}")
            lines.extend([
                f"- Run: [{run_id}]({run_url})",
                "",
                "- Merge = skip this commit in future builds.",
                "- Close = leave it, it will be retried.",
            ])
            if pin:
                lines.extend(["", f"The pin stays on `{pin[:7]}` either way."])

            others = [f"- {_component_label(ok_key, features)} `{oref[:7]}`" for ok_key, oref in candidates if ok_key != key]
            if others:
                lines.extend(["", "Also tested in this run (cause could be any):", *others])

            proc = run_split([
                "gh", "pr", "create", "--repo", repo, "--base", branch, "--head", prop_branch,
                "--title", f"Skip {label} {ref[:7]} ({kernel_version})", "--body", "\n".join(lines),
            ])
            if proc.returncode != 0:
                warn(f"checkpoint: couldn't open proposal for {key}")
