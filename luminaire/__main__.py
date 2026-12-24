# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# ✨ LUMINAIRE — CLI Entrypoint
# ======================================================

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from luminaire.build.branding import apply_branding
from luminaire.build.compile import compile_kernel
from luminaire.build.source import download_kernel_source
from luminaire.build.verify import verify_build
from luminaire.context import BuildContext, mode_emoji
from luminaire.features import Features, verify_kernel_branch
from luminaire.kernel.addons import run_addons
from luminaire.kernel.core import run_core
from luminaire.kernel.patches import run_device, run_patches
from luminaire.ksu.checkpoint import derive_checkpoint_components, run_checkpoint_engine, run_scout
from luminaire.ksu.mirrors import setup_mirror_auth
from luminaire.ksu.variants import run_variant
from luminaire.proc import LuminaireError, fail, github_output, group, log, mark_stage_ok, run_split
from luminaire.release.anykernel import package_anykernel, prepare_ak3_cache
from luminaire.release.telegram import run_post, stage_post
from luminaire.setup.ccache import setup_ccache
from luminaire.setup.clang import setup_clang
from luminaire.setup.deps import start_apt_install, wait_for_apt


def _root_dir() -> Path:
    return Path(os.environ.get("ROOT_DIR") or os.environ.get("GITHUB_WORKSPACE") or Path.cwd()).resolve()


def _ram_total() -> str:
    proc = run_split(["free", "-h"])
    for line in proc.stdout.splitlines():
        if line.startswith("Mem:"):
            parts = line.split()
            if len(parts) >= 2:
                return parts[1]
    return "N/A"


def cmd_matrix(_args: argparse.Namespace) -> None:
    root = _root_dir()
    features = Features.load(root)
    inputs = json.loads(os.environ.get("INPUTS_JSON", "{}"))
    susfs_enabled = os.environ.get("SUSFS_ENABLED", "false").lower() == "true"
    ref_name = os.environ.get("REF_NAME", "main")
    kernel_version = os.environ.get("KERNEL_VERSION", "").strip()
    branch_override = os.environ.get("KERNEL_BRANCH_OVERRIDE", "").strip()

    include = [
        {"kernel_variant": k.upper(), "susfs": susfs_enabled}
        for k in features.tokens("ksu")
        if inputs.get(k) is True
    ]
    if inputs.get("vanilla") is True:
        include.append({"kernel_variant": "VANILLA", "susfs": False})
    if not include:
        fail("No root solutions selected!")

    matrix_json = json.dumps({"include": include}, separators=(",", ":"))
    github_output("matrix", matrix_json)

    addons_data = features.data.get("addons", {})
    selected_addons = []
    for key, meta in addons_data.items():
        if meta.get("mountless"):
            if inputs.get("mountless_engine") == key:
                selected_addons.append(key)
        elif inputs.get(key) is True:
            selected_addons.append(key)
    github_output("addons", ",".join(selected_addons))
    github_output("safe_ref", ref_name.replace("/", "-"))

    resolved_branch = features.resolve_kernel_branch(kernel_version, branch_override)
    verify_kernel_branch(kernel_version, resolved_branch)
    github_output("resolved_kernel_branch", resolved_branch)
    log(f"Matrix: {len(include)} variant(s) | Branch: {resolved_branch} | Addons: {','.join(selected_addons) or 'none'} ✅")


def cmd_prepare(_args: argparse.Namespace) -> None:
    ctx = BuildContext.from_env(_root_dir())
    print("========================================", flush=True)
    print("  ✨ Luminaire Prepare ✨", flush=True)
    print("========================================", flush=True)
    print(f"  🏷️ {ctx.android_version}-{ctx.kernel_version}", flush=True)
    print(f"  🖥️ CPU: {os.cpu_count() or 1} cores", flush=True)
    print(f"  💾 RAM: {_ram_total()}", flush=True)
    print(f"  📅 {time.strftime('%c')}", flush=True)
    print("========================================", flush=True)

    with group("📦 Setup"):
        log(f"Paths configured ✅ (Build System: {ctx.build_system}, Clang: {ctx.clang_variant})")
        start_apt_install(ctx)
        setup_ccache(ctx)
        setup_clang(ctx)

    ctx.kernel_dir.mkdir(parents=True, exist_ok=True)
    ctx.out_dir.mkdir(parents=True, exist_ok=True)

    with group("📥 Pre-warm Caches"):
        download_kernel_source(ctx, prepare_only=True)
        prepare_ak3_cache(ctx)
        log("Caches pre-warmed ✅")

    with group("🏁 Finalize"):
        wait_for_apt(ctx)

    print("========================================", flush=True)
    print("  ✅ Environment Ready! ✅", flush=True)
    print(f"  🏷️ {ctx.android_version}-{ctx.kernel_version}", flush=True)
    print("========================================", flush=True)


def cmd_build(_args: argparse.Namespace) -> None:
    ctx = BuildContext.from_env(_root_dir())
    emoji = mode_emoji(ctx.run_mode)
    print("========================================", flush=True)
    print("  ✨ Luminaire Protocol ✨", flush=True)
    print("========================================", flush=True)
    print(f"  🏷️ {ctx.variant_label}", flush=True)
    print(f"  {emoji} {ctx.run_mode}", flush=True)
    print(f"  🖥️ CPU: {os.cpu_count() or 1} cores", flush=True)
    print(f"  💾 RAM: {_ram_total()}", flush=True)
    print(f"  📅 {time.strftime('%c')}", flush=True)
    print("========================================", flush=True)

    with group("📦 Setup"):
        log(f"Paths configured ✅ (Build System: {ctx.build_system}, Clang: {ctx.clang_variant})")
        start_apt_install(ctx)
        setup_ccache(ctx)
        setup_clang(ctx)

    with group("⏳ Dependencies"):
        wait_for_apt(ctx)

    if not ctx.ksu_manifest_path.is_file():
        fail(
            f"Kernel version {ctx.kernel_version} is not yet supported — "
            f"missing {ctx.ksu_manifest_path} (no KSU/patches implemented for this version)"
        )

    ctx.kernel_dir.mkdir(parents=True, exist_ok=True)
    ctx.out_dir.mkdir(parents=True, exist_ok=True)

    with group("📥 Kernel Source"):
        download_kernel_source(ctx, prepare_only=False)
        log("Kernel source ready ✅")

    with group("🔖 Branding"):
        apply_branding(ctx)
    mark_stage_ok("CHECKPOINT_PRE_VARIANT_OK")

    run_variant(ctx)
    mark_stage_ok("CHECKPOINT_VARIANT_OK")

    run_core(ctx)
    run_patches(ctx)
    run_device(ctx)
    run_addons(ctx)
    mark_stage_ok("CHECKPOINT_ADDONS_OK")

    with group(f"🏗️ Build Kernel ({ctx.build_system})"):
        compile_kernel(ctx)
    mark_stage_ok("CHECKPOINT_BUILD_OK")

    with group("✅ Verify"):
        verify_build(ctx)

    if ctx.run_mode.upper() != "WARM RUN":
        with group("🚀 Release"):
            package_anykernel(ctx)
            stage_post(ctx)

    print("========================================", flush=True)
    print(f"  {emoji} {ctx.run_mode} Complete! {emoji}", flush=True)
    print(f"  🏷️ {ctx.variant_summary()}", flush=True)
    print("========================================", flush=True)


def cmd_mirror_auth(_args: argparse.Namespace) -> None:
    setup_mirror_auth()


def cmd_scout(_args: argparse.Namespace) -> None:
    run_scout(_root_dir())


def cmd_checkpoint(args: argparse.Namespace) -> None:
    components = list(args.components)
    if not components:
        variant = os.environ.get("KERNEL_VARIANT", "").strip().upper()
        susfs_enabled = os.environ.get("SUSFS_ENABLED", "false").lower() == "true"
        components = derive_checkpoint_components(variant, susfs_enabled)
    run_checkpoint_engine(_root_dir(), args.outcome, components)


def cmd_post(_args: argparse.Namespace) -> None:
    run_post(_root_dir())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="luminaire", description="Luminaire Protocol Build Framework")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("matrix").set_defaults(func=cmd_matrix)
    sub.add_parser("prepare").set_defaults(func=cmd_prepare)
    sub.add_parser("mirror-auth").set_defaults(func=cmd_mirror_auth)
    sub.add_parser("scout").set_defaults(func=cmd_scout)
    sub.add_parser("build").set_defaults(func=cmd_build)

    ckpt = sub.add_parser("checkpoint")
    ckpt.add_argument("outcome")
    ckpt.add_argument("components", nargs="*")
    ckpt.set_defaults(func=cmd_checkpoint)

    sub.add_parser("post").set_defaults(func=cmd_post)

    args = parser.parse_args(argv)
    try:
        args.func(args)
        return 0
    except LuminaireError:
        return 1


if __name__ == "__main__":
    sys.exit(main())
