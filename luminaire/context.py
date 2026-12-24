# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🧭 CONTEXT — Typed Build State & Paths
# ======================================================

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from luminaire.features import Features
from luminaire.proc import fail, warn

VARIANT_DISPLAY_NAMES = {
    "KSU": "KernelSU",
    "KOWSU": "KowSU",
    "KSUNEXT": "KernelSU-Next",
    "SUKISU": "SukiSU-Nova",
    "BAKASU": "BakaSU",
    "FINASU": "FinaSU",
    "MIDORISU": "MidoriSU",
    "VANILLA": "Vanilla",
}

MODE_EMOJIS = {
    "Dry Run": "🧪",
    "Warm Run": "🔥",
    "Build": "🔬",
    "Release": "🚀",
}


def variant_display_name(variant: str) -> str:
    return VARIANT_DISPLAY_NAMES.get(variant, variant)


def mode_emoji(run_mode: str) -> str:
    return MODE_EMOJIS.get(run_mode, "❓")


def parse_build_system(raw: str) -> tuple[str, str]:
    value = raw.strip() or "Make - Cirrus"
    if value in ("Kleaf - AOSP", "KLEAF"):
        return "KLEAF", "aosp"
    if value.startswith("Make - "):
        return "MAKE", value.removeprefix("Make - ").strip().lower()
    if value == "MAKE":
        return "MAKE", os.environ.get("CLANG_VARIANT", "cirrus").lower()
    warn(f"Unknown BUILD_SYSTEM input '{value}', defaulting to MAKE + cirrus")
    return "MAKE", "cirrus"


def format_ksu_version(tag: str, code: str = "", uapi: str = "") -> str:
    if not code:
        return tag
    suffix = f"/{uapi}" if uapi else ""
    return f"{tag} ({code}{suffix})"


@dataclass
class BuildContext:
    root_dir: Path
    features: Features
    kernel_version: str
    android_version: str
    kernel_branch: str
    build_system: str
    clang_variant: str
    kernel_variant: str
    susfs_enabled: bool
    lto_mode: str
    run_mode: str
    dry_run: bool
    addons_requested: list[str]
    localversion_override: str
    build_identity_override: str
    cache_refreshed: bool
    use_kernel_cache: bool
    use_ak3_cache: bool
    use_clang_cache: bool
    ccache_dir: Path | None
    ccache_maxsize: str
    github_run_number: str

    sublevel: str = ""
    kmi_generation: str = ""
    build_user: str = ""
    build_host: str = ""
    localversion: str = ""
    build_timestamp: str = ""
    compiler_string: str = ""
    branding_kleaf_args: list[str] = field(default_factory=list)

    ksu_dir: Path | None = None
    ksu_tag_name: str = ""
    ksu_version_code: str = ""
    ksu_uapi_version: str = ""
    variant_version_display: str = ""

    bbg_enabled: bool = False
    applied_patches: list[str] = field(default_factory=list)
    skipped_patches: list[str] = field(default_factory=list)
    applied_addons: list[str] = field(default_factory=list)
    skipped_addons: list[str] = field(default_factory=list)
    patch_versions: dict[str, str] = field(default_factory=dict)
    addon_versions: dict[str, str] = field(default_factory=dict)
    expected_configs: set[str] = field(default_factory=set)

    kbuild_log: Path | None = None
    build_seconds: int = 0
    zip_path: Path | None = None
    zip_name: str = ""
    apt_proc: object | None = None
    apt_log: Path = Path("/tmp/luminaire-apt-install.log")

    @classmethod
    def from_env(cls, root_dir: Path | None = None) -> "BuildContext":
        root = (root_dir or Path(os.environ.get("ROOT_DIR") or os.environ.get("GITHUB_WORKSPACE") or Path.cwd())).resolve()
        features = Features.load(root)
        kernel_version = os.environ.get("KERNEL_VERSION", "").strip()
        if not kernel_version:
            fail("KERNEL_VERSION is not set")
        android_version = features.resolve_android_version(kernel_version)
        branch_override = os.environ.get("KERNEL_BRANCH_OVERRIDE", "").strip()
        kernel_branch = features.resolve_kernel_branch(kernel_version, branch_override)
        build_system, clang_variant = parse_build_system(os.environ.get("BUILD_SYSTEM", "Make - Cirrus"))
        kernel_variant = os.environ.get("KERNEL_VARIANT", "VANILLA").strip().upper()
        susfs_enabled = os.environ.get("SUSFS_ENABLED", "false").lower() == "true"
        run_mode = os.environ.get("RUN_MODE", "Build").strip()
        dry_run = os.environ.get("DRY_RUN", "false").lower() == "true" or run_mode == "Dry Run"
        raw_addons = os.environ.get("ADDONS", "")
        addons_requested = [a.strip() for a in raw_addons.split(",") if a.strip()]
        ccache_raw = os.environ.get("CCACHE_DIR", "").strip()
        ccache_dir = Path(ccache_raw) if ccache_raw else None

        os.environ["GIT_CLONE_PROTECTION_ACTIVE"] = "false"
        os.environ["KCFLAGS"] = "-w"

        return cls(
            root_dir=root,
            features=features,
            kernel_version=kernel_version,
            android_version=android_version,
            kernel_branch=kernel_branch,
            build_system=build_system,
            clang_variant=clang_variant,
            kernel_variant=kernel_variant,
            susfs_enabled=susfs_enabled,
            lto_mode=os.environ.get("LTO_MODE", "NONE").strip().upper(),
            run_mode=run_mode,
            dry_run=dry_run,
            addons_requested=addons_requested,
            localversion_override=os.environ.get("LOCALVERSION_OVERRIDE", ""),
            build_identity_override=os.environ.get("BUILD_IDENTITY_OVERRIDE", ""),
            cache_refreshed=os.environ.get("CACHE_REFRESHED", "false").lower() == "true",
            use_kernel_cache=os.environ.get("USE_KERNEL_CACHE", "false").lower() == "true",
            use_ak3_cache=os.environ.get("USE_AK3_CACHE", "false").lower() == "true",
            use_clang_cache=os.environ.get("USE_CLANG_CACHE", "false").lower() == "true",
            ccache_dir=ccache_dir,
            ccache_maxsize=os.environ.get("CCACHE_MAXSIZE", "").strip(),
            github_run_number=os.environ.get("GITHUB_RUN_NUMBER", "0"),
        )

    @property
    def home(self) -> Path:
        return Path.home()

    @property
    def workspace_dir(self) -> Path:
        return self.root_dir / "workspace"

    @property
    def kernel_dir(self) -> Path:
        return self.workspace_dir / "kernel"

    @property
    def kernel_src(self) -> Path:
        return self.kernel_dir / "common"

    @property
    def out_dir(self) -> Path:
        return self.workspace_dir / "out"

    @property
    def kleaf_out_dir(self) -> Path:
        return self.kernel_dir / "bazel-bin" / "common" / "kernel_aarch64"

    @property
    def lto_cache_dir(self) -> Path:
        return Path("/dev/shm/ldcache")

    @property
    def arch(self) -> str:
        return "arm64"

    @property
    def defconfig_name(self) -> str:
        return "gki_defconfig"

    @property
    def defconfig_path(self) -> Path:
        return self.kernel_src / "arch" / "arm64" / "configs" / "gki_defconfig"

    @property
    def kleaf_manifest_branch(self) -> str:
        return f"common-{self.android_version}-{self.kernel_version}-lts"

    @property
    def tool_clang_dir(self) -> Path:
        return self.root_dir / "clang"

    @property
    def tool_ak3_dir(self) -> Path:
        return self.workspace_dir / "AnyKernel3"

    @property
    def tool_ccache_bin(self) -> Path:
        return self.root_dir / "ccache-bin" / "ccache"

    @property
    def tool_ccache_wrappers(self) -> Path:
        return self.root_dir / "ccache-wrappers"

    @property
    def cross_compile(self) -> str:
        return "aarch64-linux-gnu-"

    @property
    def cross_compile_compat(self) -> str:
        return "arm-linux-gnueabi-"

    @property
    def ksu_manifest_path(self) -> Path:
        return self.root_dir / "kernel" / "ksu" / "manifests" / f"{self.android_version}-{self.kernel_version}.json"

    @property
    def susfs_active(self) -> bool:
        return self.susfs_enabled and self.kernel_variant != "VANILLA"

    @property
    def variant_label(self) -> str:
        return f"{self.kernel_variant}+SUSFS" if self.susfs_active else self.kernel_variant

    @property
    def variant_key(self) -> str:
        return f"{self.kernel_variant}_SUSFS" if self.susfs_active else self.kernel_variant

    def cache_freshness_note(self) -> str:
        if self.cache_refreshed:
            return "pre-warmed fresh by Prepare Environment this run"
        return "existing cache, no refresh requested — set 'Refresh Cache' to force"

    def susfs_version_tag(self) -> str:
        susfs_h = self.kernel_src / "include" / "linux" / "susfs.h"
        if not susfs_h.is_file():
            return ""
        match = re.search(r'^#define\s+SUSFS_VERSION\s+"([^"]+)"', susfs_h.read_text(errors="replace"), re.M)
        return match.group(1) if match else ""

    def variant_summary(self) -> str:
        summary = variant_display_name(self.kernel_variant)
        if self.variant_version_display:
            summary = f"{summary} {self.variant_version_display}"
        if self.susfs_active:
            tag = self.susfs_version_tag()
            summary += f" · SuSFS{f' {tag}' if tag else ''}"
        return summary
