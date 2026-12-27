# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 📜 CONTRACT — Metadata & Workflow Consistency
# ======================================================

from __future__ import annotations

import json
import re
from pathlib import Path

MAX_WORKFLOW_INPUTS = 25
COMMON_REQUIRED = {"name", "order", "versions"}
FEATURE_KEYS = {
    "patches": COMMON_REQUIRED | {"patch_pattern", "fuzz", "defconfig", "version_prefix", "probe"},
    "addons": COMMON_REQUIRED | {"link", "mountless", "listed_as_patch", "probe"},
    "ksu": COMMON_REQUIRED | {"link", "kbuild_version_label", "mirror", "susfs", "extras"},
}
NESTED_KEYS = {
    "mirror": {"repo", "upstream", "branch", "version_branch", "track", "susfs_key", "susfs_branch"},
    "susfs": {"mode", "repo_override", "inline_kconfig", "branch_suffix"},
    "extras": {"key", "repo", "upstream", "branch", "version_branch"},
}
DEVICE_REQUIRED = {"name", "soc", "kernel", "patches"}
DEVICE_PATCH_KEYS = {"name", "versions", "configs", "hidden", "kleaf_only", "disable"}
VERSION_KEYS = {"android", "android_number", "telegram_thread", "kabi"}


def _keys(where: str, data: dict, allowed: set[str], required: set[str]) -> list[str]:
    errors = [f"{where}: unknown key '{key}'" for key in sorted(set(data) - allowed)]
    errors += [f"{where}: missing key '{key}'" for key in sorted(required - set(data))]
    return errors


def _known_versions(where: str, listed: list, known: set[str]) -> list[str]:
    return [f"{where}: kernel version '{v}' is not in kernel/versions.json" for v in listed if v not in known]


def _workflow_inputs(text: str) -> dict[str, str]:
    block = text.split("\n    inputs:\n", 1)[1].split("\npermissions:", 1)[0]
    parts = re.split(r"(?m)^      ([A-Za-z0-9_]+):\s*$", block)
    return dict(zip(parts[1::2], parts[2::2]))


def _options(body: str) -> list[str]:
    return re.findall(r'(?m)^          - "([^"]*)"', body)


def _mismatch(where: str, actual: set[str], expected: set[str]) -> list[str]:
    errors = [f"build.yml: {where} is missing '{item}'" for item in sorted(expected - actual)]
    errors += [f"build.yml: {where} has stale '{item}'" for item in sorted(actual - expected)]
    return errors


def validate(root: Path) -> list[str]:
    errors: list[str] = []
    versions_data = json.loads((root / "kernel" / "versions.json").read_text(encoding="utf-8"))["versions"]
    versions = set(versions_data)
    for version, entry in versions_data.items():
        errors += _keys(f"versions.json {version}", entry, VERSION_KEYS, VERSION_KEYS)
        errors += [
            f"versions.json {version}: kernel/kabi/{patch}.patch not found"
            for patch in entry.get("kabi", [])
            if not (root / "kernel" / "kabi" / f"{patch}.patch").is_file()
        ]

    metas: dict[str, dict[str, dict]] = {}
    for kind, allowed in FEATURE_KEYS.items():
        metas[kind] = {}
        for folder in sorted(p for p in (root / "features" / kind).iterdir() if p.is_dir()):
            where = f"features/{kind}/{folder.name}"
            if not (folder / "meta.json").is_file():
                errors.append(f"{where}: meta.json not found")
                continue
            meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
            metas[kind][folder.name] = meta
            errors += _keys(where, meta, allowed, COMMON_REQUIRED)
            errors += _known_versions(where, meta.get("versions", []), versions)
            for field, nested in NESTED_KEYS.items():
                if field in meta:
                    errors += _keys(f"{where} {field}", meta[field], nested, set())
            if not (folder / "README.md").is_file():
                errors.append(f"{where}: README.md not found")

    devices: list[str] = []
    for folder in sorted(p for p in (root / "devices").iterdir() if p.is_dir()):
        where = f"devices/{folder.name}"
        devices.append(folder.name)
        device = json.loads((folder / "device.json").read_text(encoding="utf-8"))
        errors += _keys(where, device, DEVICE_REQUIRED, DEVICE_REQUIRED)
        errors += _known_versions(where, [device.get("kernel")], versions)
        for patch_id, patch in device.get("patches", {}).items():
            errors += _keys(f"{where} patch {patch_id}", patch, DEVICE_PATCH_KEYS, {"name", "versions"})
            errors += _known_versions(f"{where} patch {patch_id}", patch.get("versions", []), versions)

    text = (root / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    inputs = _workflow_inputs(text)
    if len(inputs) > MAX_WORKFLOW_INPUTS:
        errors.append(f"build.yml: {len(inputs)} inputs, GitHub allows {MAX_WORKFLOW_INPUTS}")
    mountless = {k for k, m in metas["addons"].items() if m.get("mountless")}
    toggles = set(metas["ksu"]) | (set(metas["addons"]) - mountless) | {"vanilla"}
    booleans = {k for k, body in inputs.items() if "type: boolean" in body}
    errors += _mismatch("toggles", booleans, toggles)
    errors += _mismatch("mountless_engine", set(_options(inputs.get("mountless_engine", ""))), mountless | {"none"})
    errors += _mismatch("device", set(_options(inputs.get("device", ""))), set(devices) | {"GKI"})
    errors += _mismatch("kernel_version", set(_options(inputs.get("kernel_version", ""))), versions | {"Auto"})
    errors += [
        f"build.yml: 'inputs.{name}' is used but not declared"
        for name in sorted(set(re.findall(r"\binputs\.([A-Za-z0-9_]+)", text)) - set(inputs))
    ]
    return errors
