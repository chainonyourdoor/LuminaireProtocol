# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🔑 KSU — Shared Integration Helpers & Feature Runner
# ======================================================

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from luminaire.context import BuildContext, format_ksu_version
from luminaire.ksu.mirrors import mirror_clone, mirror_commit_patch
from luminaire.patch import apply_patch
from luminaire.proc import fail, github_env, group, log, mark_stage_ok, run_split, warn
from luminaire.registry import load_feature_module

KBUILD_VERSION_LABELS = {
    "KSU": "KernelSU version",
    "KOWSU": "KernelSU version",
    "KSUNEXT": "KernelSU-Next version",
    "SUKISU": r"SukiSU(?:-Nova)? version",
    "BAKASU": "BakaSU version code",
    "FINASU": "KernelSU version",
}


def verify_pinned_ref(label: str, repo_dir: Path, expected: str) -> None:
    if not re.match(r"^[0-9a-f]{7,40}$", expected):
        return
    actual = run_split(["git", "-C", str(repo_dir), "rev-parse", "HEAD"]).stdout.strip()
    if not actual or not actual.startswith(expected):
        fail(
            f"{label}: pinned ref {expected} did not check out (HEAD is {actual or 'unknown'}) — "
            "pin is likely stale/unreachable upstream, needs re-pin in the manifest"
        )
    log(f"{label}: pin verified at {actual[:12]} ✅")


def ksu_fall_back_to_pin(ctx: BuildContext, key: str, target_dir: Path) -> str:
    ref_var = f"{key.upper()}_REF"
    cand_var = f"CANDIDATE_{key.upper()}"
    if os.environ.get(cand_var, "false") != "true":
        return ""
    if not ctx.ksu_manifest_path.is_file():
        return ""
    manifest = json.loads(ctx.ksu_manifest_path.read_text(encoding="utf-8"))
    pin = manifest.get(key, {}).get("pin", "")
    if not pin:
        return ""
    warn(f"{key}: candidate {os.environ.get(ref_var, '')[:12]} unreachable — falling back to pin {pin[:12]}")
    shutil.rmtree(target_dir, ignore_errors=True)
    os.environ[ref_var] = pin
    os.environ[cand_var] = "false"
    github_env(ref_var, pin)
    github_env(cand_var, "false")
    return pin


def ksu_wire(ctx: BuildContext, ksu_dir: Path) -> None:
    driver_dir = next(
        (d for d in (ctx.kernel_src / "common" / "drivers", ctx.kernel_src / "drivers", ctx.kernel_src / "aosp" / "drivers") if d.is_dir()),
        None,
    )
    if driver_dir is None:
        fail("KernelSU: drivers/ directory not found!")
    if not (ksu_dir / "kernel").is_dir():
        fail(f"KernelSU: {ksu_dir.name}/kernel not found!")

    link_path = driver_dir / "kernelsu"
    if link_path.is_symlink() or link_path.is_file():
        link_path.unlink()
    elif link_path.is_dir():
        shutil.rmtree(link_path)
    rel_target = os.path.relpath(ksu_dir / "kernel", driver_dir)
    link_path.symlink_to(rel_target)

    driver_makefile = driver_dir / "Makefile"
    mk_text = driver_makefile.read_text(encoding="utf-8", errors="replace")
    if "kernelsu" not in mk_text:
        driver_makefile.write_text(mk_text.rstrip("\n") + "\nobj-$(CONFIG_KSU) += kernelsu/\n", encoding="utf-8")

    driver_kconfig = driver_dir / "Kconfig"
    kc_text = driver_kconfig.read_text(encoding="utf-8", errors="replace")
    if 'source "drivers/kernelsu/Kconfig"' not in kc_text:
        driver_kconfig.write_text(kc_text.replace("endmenu", 'source "drivers/kernelsu/Kconfig"\nendmenu', 1), encoding="utf-8")

    if (
        not link_path.is_symlink()
        or not (link_path / "Kconfig").exists()
        or "kernelsu" not in driver_makefile.read_text(errors="replace")
        or 'source "drivers/kernelsu/Kconfig"' not in driver_kconfig.read_text(errors="replace")
    ):
        fail("KernelSU: driver wiring failed!")


def ksu_integrate(ctx: BuildContext, name: str, ref: str, key: str, ksu_dir: Path) -> None:
    log(f"Integrating {name}...")
    ctx.ksu_dir = ksu_dir
    if ksu_dir.exists():
        shutil.rmtree(ksu_dir)
    if not mirror_clone(key, ksu_dir, ref):
        fallback = ksu_fall_back_to_pin(ctx, key, ksu_dir)
        if not fallback:
            fail(f"{name}: {ref[:12]} not found on the mirror!")
        ref = fallback
        if not mirror_clone(key, ksu_dir, ref):
            fail(f"{name}: pin {ref[:12]} not found on the mirror!")

    ksu_wire(ctx, ksu_dir)
    verify_pinned_ref(name, ksu_dir, ref)
    log(f"{name} integrated ✅")


def ksu_uapi_version(ksu_dir: Path) -> str:
    supercall_h = ksu_dir / "uapi" / "supercall.h"
    if not supercall_h.is_file():
        return ""
    match = re.search(r"KERNEL_SU_UAPI_VERSION(?:\s*[=,]\s*|\s+)([0-9]+)", supercall_h.read_text(errors="replace"))
    return match.group(1) if match else ""


def ksu_resolve_tag(ctx: BuildContext, default_tag: str, rev: str = "HEAD") -> None:
    assert ctx.ksu_dir is not None
    proc = run_split(["git", "-C", str(ctx.ksu_dir), "describe", "--tags", "--abbrev=0", rev])
    ctx.ksu_tag_name = proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else default_tag


def ksu_publish_version(ctx: BuildContext) -> None:
    assert ctx.ksu_dir is not None
    ctx.ksu_uapi_version = ksu_uapi_version(ctx.ksu_dir)
    ctx.variant_version_display = format_ksu_version(ctx.ksu_tag_name, ctx.ksu_version_code, ctx.ksu_uapi_version)
    log(f"Version: {ctx.variant_version_display}")


def ksu_apply_pinned_commit(ctx: BuildContext, key: str, offset: int, label: str) -> None:
    assert ctx.ksu_dir is not None
    ref = os.environ.get(f"{key.upper()}_REF", "")
    if not ref:
        fail(f"{label}: no {key} ref resolved!")
    suffix = "" if offset == 0 else f"~{offset}"
    patch_text = mirror_commit_patch(key, ref, offset)
    if not patch_text.strip():
        fail(f"{label}: failed to read {ref[:12]}{suffix} from the mirror!")
    log(f"{label}: {ref[:12]}{suffix} from mirror")
    with tempfile.NamedTemporaryFile(mode="w", suffix=".patch", delete=False, encoding="utf-8") as tmp:
        tmp.write(patch_text)
        patch_path = Path(tmp.name)
    try:
        apply_patch(label, patch_path, ctx.ksu_dir, fuzz=3)
    finally:
        patch_path.unlink(missing_ok=True)


def correct_version_display(ctx: BuildContext) -> None:
    label_pattern = KBUILD_VERSION_LABELS.get(ctx.kernel_variant, "")
    if not label_pattern or not ctx.ksu_tag_name or ctx.kbuild_log is None or not ctx.kbuild_log.is_file():
        return
    text = ctx.kbuild_log.read_text(encoding="utf-8", errors="replace")
    matches = re.findall(rf"-- {label_pattern}: ([0-9]+)", text)
    if not matches:
        warn(f"No '{label_pattern}' line in the kernel build log — keeping {ctx.variant_version_display or 'unset'}")
        return
    real_code = matches[-1]
    real_display = format_ksu_version(ctx.ksu_tag_name, real_code, ctx.ksu_uapi_version)
    if real_display != ctx.variant_version_display:
        log(f"Correcting VARIANT_VERSION_DISPLAY to match real Kbuild-computed version: {real_display} (was: {ctx.variant_version_display or 'unset'})")
    ctx.variant_version_display = real_display


def finalize_version_display(ctx: BuildContext) -> None:
    correct_version_display(ctx)
    match = re.search(r"\(([0-9]+)[/)]", ctx.variant_version_display)
    if match:
        github_env("FINAL_KSU_VERSION_CODE", match.group(1))


def run_variant(ctx: BuildContext) -> None:
    if ctx.kernel_variant == "VANILLA":
        drivers_kc = ctx.kernel_src / "drivers" / "Kconfig"
        hook = ctx.kernel_src / "drivers" / "kernelsu" / "Kconfig"
        if drivers_kc.is_file() and 'source "drivers/kernelsu/Kconfig"' in drivers_kc.read_text(errors="replace") and not hook.is_file():
            warn("Kernel source pre-wires a drivers/kernelsu/Kconfig hook with no root solution selected — stubbing an empty Kconfig.")
            hook.parent.mkdir(parents=True, exist_ok=True)
            hook.write_text("# Stub — no root solution selected for this VANILLA build.\n", encoding="utf-8")
        return

    token = ctx.kernel_variant.lower()
    if not ctx.features.supports_version("ksu", token, ctx.kernel_version):
        fail(f"Root solution '{ctx.kernel_variant}' is not available for kernel {ctx.kernel_version}.")

    feature_dir = ctx.features.feature_dir("ksu", token)
    mod = load_feature_module(feature_dir)
    if mod is None or not hasattr(mod, "apply"):
        fail(f"Root solution '{ctx.kernel_variant}' has no apply() entrypoint in {feature_dir / 'apply.py'}")

    with group(f"🍀 Root Solution ({ctx.kernel_variant})"):
        mod.apply(ctx, feature_dir)
    mark_stage_ok("CHECKPOINT_ROOT_OK")

    if ctx.susfs_active:
        from luminaire.ksu.susfs import apply_susfs

        with group("🧬 SuSFS"):
            apply_susfs(ctx)
