# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 📋 REGISTRY — Auto-Discovery for Features, Devices & Versions
# ======================================================

from __future__ import annotations

import importlib.util
import json
import os
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

from luminaire.net import git_remote
from luminaire.proc import fail

KERNEL_SOURCE_OWNER = "chainonyourdoor"
SUSFS_MIRROR_REPO = "susfs4ksu"
SUSFS_UPSTREAM_URL = "https://gitlab.com/simonpunk/susfs4ksu.git"


def _discover_category(root_dir: Path, kind: str) -> dict[str, dict[str, Any]]:
    base = root_dir / "features" / kind
    if not base.is_dir():
        return {}
    items: list[tuple[int, str, dict[str, Any]]] = []
    for entry in base.iterdir():
        if not entry.is_dir():
            continue
        meta_path = entry / "meta.json"
        if not meta_path.is_file():
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        order = int(meta.get("order", 999))
        items.append((order, entry.name, meta))
    items.sort(key=lambda item: (item[0], item[1]))
    return {token: meta for _, token, meta in items}


def load_feature_module(feature_dir: Path) -> ModuleType | None:
    apply_path = feature_dir / "apply.py"
    if not apply_path.is_file():
        return None
    mod_name = f"luminaire_feature_{feature_dir.parent.name}_{feature_dir.name}"
    spec = importlib.util.spec_from_file_location(mod_name, apply_path)
    if spec is None or spec.loader is None:
        fail(f"Failed to load feature script: {apply_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@dataclass(frozen=True)
class Features:
    root_dir: Path
    data: dict[str, Any]
    device_name: str
    device_data: dict[str, Any]

    @classmethod
    def load(cls, root_dir: Path, device: str = "") -> "Features":
        versions_path = root_dir / "kernel" / "versions.json"
        if not versions_path.is_file():
            fail(f"Versions catalog not found: {versions_path}")
        base_data = json.loads(versions_path.read_text(encoding="utf-8"))
        data: dict[str, Any] = {
            "versions": base_data.get("versions", {}),
            "core": base_data.get("core", []),
            "patches": _discover_category(root_dir, "patches"),
            "addons": _discover_category(root_dir, "addons"),
            "ksu": _discover_category(root_dir, "ksu"),
        }

        device_name = (device or os.environ.get("DEVICE_NAME", "").strip()).strip()
        if device_name.upper() == "GKI":
            device_name = ""
        device_data: dict[str, Any] = {}
        if device_name:
            manifest = root_dir / "devices" / device_name / "device.json"
            if not manifest.is_file():
                fail(f"Device '{device_name}' requested but {manifest} doesn't exist.")
            device_data = json.loads(manifest.read_text(encoding="utf-8"))
        return cls(root_dir=root_dir, data=data, device_name=device_name, device_data=device_data)

    def feature_dir(self, kind: str, token: str) -> Path:
        return self.root_dir / "features" / kind / token

    def feature_meta(self, kind: str, token: str) -> dict[str, Any]:
        section = self.data.get(kind, {})
        return dict(section.get(token, {})) if isinstance(section, dict) else {}

    def resolve_kernel_version(self, raw: str) -> str:
        val = raw.strip()
        if not val or val.lower() == "auto":
            return str(self.device_data.get("kernel") or "6.1")
        return val

    def tokens(self, kind: str) -> list[str]:
        entry = self.data.get(kind, [])
        if isinstance(entry, list):
            return list(entry)
        if isinstance(entry, dict):
            return list(entry.keys())
        return []

    def supports_version(self, kind: str, feature: str, kernel_version: str) -> bool:
        section = self.data.get(kind, {})
        if not isinstance(section, dict):
            return False
        versions = section.get(feature, {}).get("versions", [])
        return kernel_version in versions

    def resolve_android_version(self, kernel_version: str) -> str:
        entry = self.data.get("versions", {}).get(kernel_version)
        if not entry or not entry.get("android"):
            fail(f"Unknown kernel version: {kernel_version}")
        return entry["android"]

    def resolve_android_number(self, kernel_version: str) -> str:
        return self.data.get("versions", {}).get(kernel_version, {}).get("android_number", "?")

    def telegram_thread(self, kernel_version: str) -> str:
        return self.data.get("versions", {}).get(kernel_version, {}).get("telegram_thread", "")

    def kabi_patches(self, kernel_version: str) -> list[str]:
        entry = self.data.get("versions", {}).get(kernel_version)
        if not entry or "kabi" not in entry:
            fail(f"KaBI: kernel {kernel_version} has no kabi entry in kernel/versions.json")
        return list(entry["kabi"])

    def resolve_kernel_branch(self, kernel_version: str, override: str = "") -> str:
        base = f"{self.resolve_android_version(kernel_version)}-{kernel_version}"
        if not override or override == "base":
            return base
        return f"{base}-{override}"

    def device_disables(self, kind: str, feature: str) -> bool:
        if not self.device_data:
            return False
        disabled = self.device_data.get("disable", {}).get(kind, [])
        return feature in disabled

    def device_patches(self) -> dict[str, Any]:
        return dict(self.device_data.get("patches", {}))

    def susfs_repo_override(self, variant_lower: str, kernel_version: str) -> str:
        return (
            self.data.get("ksu", {})
            .get(variant_lower, {})
            .get("susfs", {})
            .get("repo_override", {})
            .get(kernel_version, "")
        )

    def variant_display_name(self, variant: str) -> str:
        upper = variant.upper()
        if upper == "VANILLA":
            return "Vanilla"
        entry = self.data.get("ksu", {}).get(variant.lower())
        if entry and entry.get("name"):
            return str(entry["name"])
        return variant

    def variant_order(self) -> list[str]:
        return [token.upper() for token in self.tokens("ksu")] + ["VANILLA"]

    def mirror_catalog(self) -> dict[str, dict[str, str]]:
        catalog: dict[str, dict[str, str]] = {}
        for token, meta in self.data.get("ksu", {}).items():
            mirror = meta.get("mirror", {})
            repo = str(mirror.get("repo", ""))
            upstream = str(mirror.get("upstream", ""))
            version_branch = str(mirror.get("version_branch", ""))
            if repo:
                entry = {"repo": repo, "upstream": upstream, "version_branch": version_branch}
                catalog[token] = entry
                susfs_key = str(mirror.get("susfs_key", ""))
                if susfs_key:
                    catalog[susfs_key] = dict(entry)
            extras = meta.get("extras", {})
            if isinstance(extras, dict) and extras.get("key") and extras.get("repo"):
                catalog[str(extras["key"])] = {
                    "repo": str(extras["repo"]),
                    "upstream": str(extras.get("upstream", "")),
                    "version_branch": str(extras.get("version_branch", "")),
                }
            catalog[f"susfs_{token}"] = {
                "repo": SUSFS_MIRROR_REPO,
                "upstream": SUSFS_UPSTREAM_URL,
                "version_branch": "",
            }
        return catalog

    def mountless_tokens(self) -> tuple[str, ...]:
        return tuple(k for k, d in self.data.get("addons", {}).items() if d.get("mountless"))

    def patch_listed_addons(self) -> tuple[str, ...]:
        return tuple(k for k, d in self.data.get("addons", {}).items() if d.get("listed_as_patch"))

    def addon_display_name(self, token: str) -> str:
        entry = self.data.get("addons", {}).get(token)
        if entry and entry.get("name"):
            return entry["name"]
        return " ".join(w.capitalize() for w in token.split("_"))

    def patch_display_name(self, token: str) -> str:
        combined = {**self.data.get("patches", {}), **self.device_patches()}
        entry = combined.get(token)
        if entry and entry.get("name"):
            return entry["name"]
        return " ".join(w.capitalize() for w in token.split("_"))

    def patch_order(self) -> list[str]:
        return list(self.data.get("patches", {}).keys()) + list(self.device_patches().keys())

    def probes(self) -> dict[str, str | list[str]]:
        out: dict[str, str | list[str]] = {}
        for kind in ("patches", "addons"):
            for token, meta in self.data.get(kind, {}).items():
                if meta.get("probe"):
                    out[token] = meta["probe"]
        return out

    def telegram_links(self) -> dict[str, dict[str, str]]:
        variants: dict[str, str] = {}
        mountless: dict[str, str] = {}
        addons: dict[str, str] = {}
        for token, meta in self.data.get("ksu", {}).items():
            if meta.get("link"):
                variants[token.upper()] = meta["link"]
        for token, meta in self.data.get("addons", {}).items():
            if not meta.get("link"):
                continue
            if meta.get("mountless"):
                mountless[meta.get("name", token)] = meta["link"]
            else:
                addons[token] = meta["link"]
        return {"variants": variants, "mountless": mountless, "addons": addons}


def kernel_source_repo(kernel_version: str) -> str:
    return f"LuminaireKernel-{kernel_version}"


def kernel_source_url(kernel_version: str) -> str:
    return f"https://github.com/{KERNEL_SOURCE_OWNER}/{kernel_source_repo(kernel_version)}"


def verify_kernel_branch(kernel_version: str, branch: str) -> None:
    proc = git_remote("ls-remote", "--exit-code", "--heads", kernel_source_url(kernel_version), f"refs/heads/{branch}")
    if proc.returncode != 0:
        fail(f"Kernel branch {branch} not found in {kernel_source_repo(kernel_version)}")
