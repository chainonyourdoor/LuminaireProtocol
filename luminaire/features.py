# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 📋 FEATURES — kernel/features.json & device.json Reader
# ======================================================

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from luminaire.proc import fail, run_split

KERNEL_SOURCE_OWNER = "chainonyourdoor"


@dataclass(frozen=True)
class Features:
    root_dir: Path
    data: dict[str, Any]
    device_name: str
    device_data: dict[str, Any]

    @classmethod
    def load(cls, root_dir: Path, device: str = "") -> "Features":
        features_path = root_dir / "kernel" / "features.json"
        if not features_path.is_file():
            fail(f"Features file not found: {features_path}")
        data = json.loads(features_path.read_text(encoding="utf-8"))
        device_name = (device or os.environ.get("DEVICE_NAME", "").strip() or data.get("device") or "").strip()
        if device_name.upper() == "GKI":
            device_name = ""
        device_data: dict[str, Any] = {}
        if device_name:
            manifest = root_dir / "device" / device_name / "device.json"
            if not manifest.is_file():
                fail(f"Device '{device_name}' requested but {manifest} doesn't exist.")
            device_data = json.loads(manifest.read_text(encoding="utf-8"))
        return cls(root_dir=root_dir, data=data, device_name=device_name, device_data=device_data)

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
            fail(f"KaBI: kernel {kernel_version} has no kabi entry in kernel/features.json")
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
            .get("susfs_repo", {})
            .get(kernel_version, "")
        )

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

    def toggle_addon_order(self) -> list[str]:
        excluded = set(self.mountless_tokens()) | set(self.patch_listed_addons())
        return [t for t in self.tokens("addons") if t not in excluded]


def kernel_source_repo(kernel_version: str) -> str:
    return f"LuminaireKernel-{kernel_version}"


def kernel_source_url(kernel_version: str) -> str:
    return f"https://github.com/{KERNEL_SOURCE_OWNER}/{kernel_source_repo(kernel_version)}"


def verify_kernel_branch(kernel_version: str, branch: str) -> None:
    proc = run_split(["git", "ls-remote", "--exit-code", "--heads", kernel_source_url(kernel_version), f"refs/heads/{branch}"])
    if proc.returncode != 0:
        fail(f"Kernel branch {branch} not found in {kernel_source_repo(kernel_version)}")
