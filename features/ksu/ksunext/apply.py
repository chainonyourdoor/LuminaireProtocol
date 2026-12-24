# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

import os
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.ksu.runner import ksu_integrate, ksu_publish_version, ksu_resolve_tag
from luminaire.patch import gki_defconfig_enable
from luminaire.proc import fail, log, run_split


def _patch_branding(kbuild: Path) -> None:
    content = kbuild.read_text(encoding="utf-8", errors="replace")
    if "KSU_GIT_TAG) Luminaire" in content:
        log("Branding already applied, skipping.")
        return
    replacements = (
        ("$(eval KSU_VERSION_TAG=$(KSU_GIT_TAG))", "$(eval KSU_VERSION_TAG=$(KSU_GIT_TAG) Luminaire)", "VERSION_TAG"),
        ("KSU_VERSION_TAG_FALLBACK := v0.0.1", "KSU_VERSION_TAG_FALLBACK := v0.0.1 Luminaire", "VERSION_TAG fallback"),
        ('ccflags-y += -DKSU_VERSION_TAG=\\"$(KSU_VERSION_TAG)\\"', """ccflags-y += -DKSU_VERSION_TAG='"$(KSU_VERSION_TAG)"'""", "ccflags VERSION_TAG"),
        ('ccflags-y += -DKSU_VERSION_TAG=\\"$(KSU_VERSION_TAG_FALLBACK)\\"', """ccflags-y += -DKSU_VERSION_TAG='"$(KSU_VERSION_TAG_FALLBACK)"'""", "ccflags VERSION_TAG fallback"),
    )
    for old, _, label in replacements:
        if old not in content:
            fail(f"KernelSU-Next branding: {label} line not found!")
    for old, new, _ in replacements:
        content = content.replace(old, new)
    kbuild.write_text(content, encoding="utf-8")
    log("Branding applied ✅")


def apply(ctx: BuildContext, _feature_dir: Path) -> None:
    ksu_dir = ctx.kernel_src / "KernelSU-Next"
    ksu_integrate(ctx, "KernelSU-Next", os.environ.get("KSUNEXT_REF", "dev-susfs"), "ksunext", ksu_dir)
    if (ksu_dir / ".git" / "shallow").is_file():
        run_split(["git", "-C", str(ksu_dir), "fetch", "--unshallow"])

    log("Applying Luminaire branding...")
    _patch_branding(ksu_dir / "kernel" / "Kbuild")

    base_commit = "HEAD"
    for candidate_ref in ("refs/remotes/origin/dev", "refs/remotes/origin/main"):
        mb = run_split(["git", "-C", str(ksu_dir), "merge-base", "HEAD", candidate_ref])
        if mb.returncode == 0 and mb.stdout.strip():
            base_commit = mb.stdout.strip()
            break

    ksu_resolve_tag(ctx, "v0.0.1", base_commit)
    ksu_publish_version(ctx)
    gki_defconfig_enable(ctx, "CONFIG_KSU")
    log("KernelSU-Next ready ✅")
