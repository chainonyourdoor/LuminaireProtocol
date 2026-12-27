# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🚦 CHECKPOINT — Outcome Engine
# ======================================================

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from luminaire.ksu.checkpoint.manifest import _load_manifest
from luminaire.ksu.checkpoint.proposals import (
    _apply_and_push_worktree,
    _close_proposals,
    _commit_url,
    _component_label,
    _git_auth_env,
    _open_proposals,
    _proposal_prefix,
    _prune_proposal_branches,
    _push_proposal_branch,
)
from luminaire.ksu.mirrors import checkpoint_branch, mirror_latest_tag
from luminaire.proc import fail, log, run_split, warn
from luminaire.registry import Features

_DEFAULT_ROOT = Path(__file__).resolve().parents[3]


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
