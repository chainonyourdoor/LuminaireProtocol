# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.ksu.runner import ksu_integrate, ksu_publish_version, ksu_uapi_version
from luminaire.patch import gki_defconfig_enable
from luminaire.proc import fail, log, run_split, warn


def _patch_branding(kernel_dir: Path, branch: str) -> None:
    candidates = [kernel_dir / name for name in ("kbuild-config/version.mk", "Makefile", "Kbuild") if (kernel_dir / name).is_file()]
    version_full = (
        "KSU_VERSION_FULL := $(if $(call git_short_sha),v$(VERSION_TAG)-$(call git_short_sha)"
        "@$(call git_branch),v$(VERSION_TAG)-$(REPO_NAME)-unknown@unknown)"
    )
    branded = f"KSU_VERSION_FULL := v$(VERSION_TAG)-Luminaire ({branch}@$(or $(call git_short_sha),unknown))"
    if any(branded in p.read_text(errors="replace") for p in candidates):
        log("Branding already applied, skipping.")
        return
    target = next((p for p in candidates if version_full in p.read_text(errors="replace")), None)
    if target is None:
        fail("SukiSU-Nova branding: VERSION_FULL line not found!")
    content = target.read_text(encoding="utf-8", errors="replace")
    content, count = re.subn(r'(-DKSU_VERSION_FULL=)\\"\$\(KSU_VERSION_FULL\)\\"', r"""\1'"$(KSU_VERSION_FULL)"'""", content)
    if count == 0:
        fail("SukiSU-Nova branding: -DKSU_VERSION_FULL flag not found!")
    target.write_text(content.replace(version_full, branded), encoding="utf-8")
    log(f"Branding injected into {target.name} ✅")


def apply(ctx: BuildContext, _feature_dir: Path) -> None:
    ksu_dir = ctx.kernel_src / "KernelSU"
    branch = "builtin" if ctx.susfs_active else "main"
    mirror_key = "sukisu_builtin" if ctx.susfs_active else "sukisu"
    ref = os.environ.get("SUKISU_BUILTIN_REF", branch) if ctx.susfs_active else os.environ.get("SUKISU_REF", "")

    ksu_integrate(ctx, "SukiSU-Nova", ref, mirror_key, ksu_dir)
    log("Applying Luminaire branding...")
    _patch_branding(ksu_dir / "kernel", branch)

    tags_out = run_split(["git", "-C", str(ksu_dir), "tag", "-l", "v[0-9]*", "--sort=-v:refname"]).stdout.splitlines()
    release_tag = tags_out[0].strip() if tags_out else ""
    if not release_tag and ctx.ksu_manifest_path.is_file():
        manifest = json.loads(ctx.ksu_manifest_path.read_text(encoding="utf-8"))
        release_tag = manifest.get("sukisu_builtin", {}).get("tag", "")
        if release_tag:
            warn(f"SukiSU-Nova: no release tag on the mirror clone — using saved tag {release_tag}")
    ctx.ksu_tag_name = f"v{release_tag.removeprefix('v')}" if release_tag else "unknown"

    main_uapi_raw = run_split(["git", "-C", str(ksu_dir), "show", "refs/remotes/origin/main:uapi/supercall.h"]).stdout
    m = re.search(r"KERNEL_SU_UAPI_VERSION(?:\s*[=,]\s*|\s+)([0-9]+)", main_uapi_raw)
    manager_uapi = m.group(1) if m else ""
    current_uapi = ksu_uapi_version(ksu_dir)
    supercall_h = ksu_dir / "uapi" / "supercall.h"
    if not manager_uapi:
        warn(f"SukiSU-Nova: couldn't read manager UAPI from main — keeping source value {current_uapi or 'unknown'}")
    elif current_uapi != manager_uapi and supercall_h.is_file():
        real_path = supercall_h.resolve()
        updated = re.sub(
            r"(KERNEL_SU_UAPI_VERSION(?:\s*[=,]\s*|\s+))[0-9]+",
            rf"\g<1>{manager_uapi}",
            real_path.read_text(encoding="utf-8", errors="replace"),
        )
        real_path.write_text(updated, encoding="utf-8")
        log(f"SukiSU-Nova: UAPI {current_uapi or 'unknown'} -> {manager_uapi} (aligned to manager on main)")
        if ksu_uapi_version(ksu_dir) != manager_uapi:
            warn(f"SukiSU-Nova: UAPI alignment did not take effect (source says {ksu_uapi_version(ksu_dir) or 'unknown'})")

    ksu_publish_version(ctx)
    gki_defconfig_enable(ctx, "CONFIG_KSU", "CONFIG_KPM")
    log("SukiSU-Nova ready ✅")
