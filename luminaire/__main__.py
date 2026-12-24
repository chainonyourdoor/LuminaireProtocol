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
from luminaire.proc import (
    LuminaireError,
    fail,
    github_output,
    github_summary,
    group,
    log,
    mark_stage_ok,
    run_split,
)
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


def _format_duration(seconds: int) -> str:
    if seconds <= 0:
        return "—"
    mins, secs = divmod(seconds, 60)
    return f"{mins}m {secs}s" if mins else f"{secs}s"


def _stage_setup(ctx: BuildContext) -> None:
    log(
        f"{ctx.variant_label} | {ctx.run_mode} | {ctx.android_version}-{ctx.kernel_version} | "
        f"{ctx.build_system} ({ctx.clang_variant}) | CPU: {os.cpu_count() or 1} | RAM: {_ram_total()}"
    )
    if not ctx.ksu_manifest_path.is_file():
        fail(
            f"Kernel version {ctx.kernel_version} is not yet supported — "
            f"missing {ctx.ksu_manifest_path} (no KSU/patches implemented for this version)"
        )
    with group("📦 Toolchain & Dependencies"):
        start_apt_install(ctx)
        setup_ccache(ctx)
        setup_clang(ctx)
        wait_for_apt(ctx)
    ctx.kernel_dir.mkdir(parents=True, exist_ok=True)
    ctx.out_dir.mkdir(parents=True, exist_ok=True)
    ctx.save_state()


def _stage_source(ctx: BuildContext) -> None:
    with group("📥 Kernel Source"):
        download_kernel_source(ctx, prepare_only=False)
        log("Kernel source ready ✅")
    with group("🔖 Branding"):
        apply_branding(ctx)
    mark_stage_ok("CHECKPOINT_PRE_VARIANT_OK")
    ctx.save_state()


def _stage_ksu(ctx: BuildContext) -> None:
    run_variant(ctx)
    mark_stage_ok("CHECKPOINT_VARIANT_OK")
    ctx.save_state()


def _stage_patch(ctx: BuildContext) -> None:
    run_core(ctx)
    run_patches(ctx)
    run_device(ctx)
    run_addons(ctx)
    mark_stage_ok("CHECKPOINT_ADDONS_OK")
    ctx.save_state()


def _stage_compile(ctx: BuildContext) -> None:
    compile_kernel(ctx)
    mark_stage_ok("CHECKPOINT_BUILD_OK")
    ctx.save_state()


def _stage_verify(ctx: BuildContext) -> None:
    verify_build(ctx)
    ctx.save_state()


def _stage_package(ctx: BuildContext) -> None:
    if ctx.run_mode.upper() == "WARM RUN":
        log("Warm Run: skipping AnyKernel3 packaging")
        return
    with group("📦 AnyKernel3"):
        package_anykernel(ctx)
    with group("📤 Stage Post"):
        stage_post(ctx)
    ctx.save_state()


def _stage_summary(ctx: BuildContext, status: str) -> None:
    icon = "✅" if status == "success" else ("⚠️" if status == "cancelled" else "❌")
    emoji = mode_emoji(ctx.run_mode)
    linux_ver = f"{ctx.kernel_version}.{ctx.sublevel}" if ctx.sublevel else ctx.kernel_version
    patches = ", ".join(ctx.applied_patches) or "—"
    addons = ", ".join(ctx.applied_addons) or "—"
    artifact = f"`{ctx.zip_name}`" if ctx.zip_name else "—"

    summary_md = "\n".join([
        f"### {icon} {ctx.variant_summary()} — {emoji} {ctx.run_mode}",
        "",
        "| Field | Value |",
        "| :--- | :--- |",
        f"| **Status** | `{status}` |",
        f"| **Device** | `{ctx.features.device_data.get('name') or 'GKI'}` |",
        f"| **Kernel** | `{linux_ver}{ctx.localversion}` (`{ctx.kernel_branch}`) |",
        f"| **Toolchain** | `{ctx.compiler_string or ctx.build_system}` · LTO `{ctx.lto_mode}` |",
        f"| **Compile Time** | `{_format_duration(ctx.build_seconds)}` |",
        f"| **Patches** | {patches} |",
        f"| **Addons** | {addons} |",
        f"| **Artifact** | {artifact} |",
    ])
    github_summary(summary_md)

    if ctx.build_system != "KLEAF":
        ccache_bin = ctx.home / "ccache-bin" / "ccache"
        if ccache_bin.is_file():
            with group("⚡ ccache Stats"):
                proc = run_split([str(ccache_bin), "--show-stats"])
                if proc.stdout:
                    print(proc.stdout.rstrip(), flush=True)

    log(f"{icon} {ctx.run_mode} ({status}) | {ctx.variant_summary()} | {_format_duration(ctx.build_seconds)}")


def cmd_matrix(_args: argparse.Namespace) -> None:
    root = _root_dir()
    features = Features.load(root)
    inputs = json.loads(os.environ.get("INPUTS_JSON", "{}"))
    susfs_enabled = os.environ.get("SUSFS_ENABLED", "false").lower() == "true"
    ref_name = os.environ.get("REF_NAME", "main")
    kernel_version = features.resolve_kernel_version(os.environ.get("KERNEL_VERSION", "").strip())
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
    device_slug = features.device_name or "gki"
    device_label = features.device_data.get("name") or "GKI"
    github_output("addons", ",".join(selected_addons))
    github_output("safe_ref", f"{ref_name.replace('/', '-')}-{device_slug}")
    github_output("resolved_kernel_version", kernel_version)

    resolved_branch = features.resolve_kernel_branch(kernel_version, branch_override)
    verify_kernel_branch(kernel_version, resolved_branch)
    github_output("resolved_kernel_branch", resolved_branch)

    variants_list = ", ".join(
        f"`{item['kernel_variant']}+SUSFS`" if item["susfs"] else f"`{item['kernel_variant']}`"
        for item in include
    )
    github_summary(
        "\n".join([
            "### ✨ Luminaire Build Matrix",
            "",
            "| Field | Value |",
            "| :--- | :--- |",
            f"| **Device** | `{device_label}` |",
            f"| **Branch** | `{resolved_branch}` (`{kernel_version}`) |",
            f"| **Build System** | `{inputs.get('build_system', 'N/A')}` · LTO `{inputs.get('lto_mode', 'N/A')}` |",
            f"| **Run Mode** | `{inputs.get('run_mode', 'N/A')}` |",
            f"| **Variants ({len(include)})** | {variants_list} |",
            f"| **Addons** | {', '.join(f'`{a}`' for a in selected_addons) or '—'} |",
        ])
    )
    log(f"Matrix: {len(include)} variant(s) | Device: {device_label} | Branch: {resolved_branch} | Addons: {','.join(selected_addons) or 'none'} ✅")


def cmd_prepare(_args: argparse.Namespace) -> None:
    ctx = BuildContext.from_env(_root_dir())
    log(
        f"Prepare | {ctx.android_version}-{ctx.kernel_version} | "
        f"{ctx.build_system} ({ctx.clang_variant}) | CPU: {os.cpu_count() or 1} | RAM: {_ram_total()}"
    )

    with group("📦 Setup"):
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

    log(f"Environment ready ✅ ({ctx.android_version}-{ctx.kernel_version})")


def cmd_step(args: argparse.Namespace) -> None:
    root = _root_dir()
    stage = args.stage
    if stage == "setup":
        ctx = BuildContext.from_env(root)
        _stage_setup(ctx)
        return

    ctx = BuildContext.load_state(root)
    if stage == "source":
        _stage_source(ctx)
    elif stage == "ksu":
        _stage_ksu(ctx)
    elif stage == "patch":
        _stage_patch(ctx)
    elif stage == "compile":
        _stage_compile(ctx)
    elif stage == "verify":
        _stage_verify(ctx)
    elif stage == "package":
        _stage_package(ctx)
    elif stage == "summary":
        _stage_summary(ctx, args.status or "success")
    else:
        fail(f"Unknown build stage: {stage}")


def cmd_build(_args: argparse.Namespace) -> None:
    ctx = BuildContext.from_env(_root_dir())
    _stage_setup(ctx)
    _stage_source(ctx)
    _stage_ksu(ctx)
    _stage_patch(ctx)
    with group(f"🏗️ Compile Kernel ({ctx.build_system})"):
        _stage_compile(ctx)
    with group("✅ Verify"):
        _stage_verify(ctx)
    _stage_package(ctx)
    _stage_summary(ctx, "success")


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

    step = sub.add_parser("step")
    step.add_argument("stage", choices=["setup", "source", "ksu", "patch", "compile", "verify", "package", "summary"])
    step.add_argument("status", nargs="?", default="success")
    step.set_defaults(func=cmd_step)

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
