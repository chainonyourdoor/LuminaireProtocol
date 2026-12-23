# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🔑 KSU — Root Solutions & Shared Integration
# ======================================================

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from luminaire.context import BuildContext, format_ksu_version
from luminaire.ksu.mirrors import mirror_branch_commit_count, mirror_clone, mirror_commit_patch
from luminaire.patch import apply_patch, gki_defconfig_enable
from luminaire.proc import fail, git, github_env, group, http_fetch_text, log, mark_stage_ok, run, run_split, warn

KBUILD_VERSION_LABELS = {
    "KSU": "KernelSU version",
    "KOWSU": "KernelSU version",
    "KSUNEXT": "KernelSU-Next version",
    "SUKISU": r"SukiSU(?:-Nova)? version",
    "BAKASU": "BakaSU version code",
    "FINASU": "KernelSU version",
}

MIDORISU_SETUP_SCRIPT_URL = "https://raw.githubusercontent.com/midori01/gki_ksu_workflow/main/.github/scripts/setup_ksu.sh"
MIDORISU_VERSION_BASE = 30999

FINASU_MANAGER_SIGNATURE_SIZE = "0x2cc"
FINASU_MANAGER_SIGNATURE_HASH = "2d89b50aaf1db013c2b6738f973f48b62ea21a3a8d7216bfec3521065d448458"

BAKASU_KSUNEXT_COMPAT_FUNCS = """\
// KSU-Next compat: GET_VERSION_TAG (IOCTL 99)
static int do_ksunext_compat_version_tag(void __user *arg)
{
    struct {
        char tag[32];
    } cmd = { 0 };

#if LINUX_VERSION_CODE >= KERNEL_VERSION(4, 13, 0)
    strscpy(cmd.tag, KSU_VERSION_FULL, sizeof(cmd.tag));
#else
    strlcpy(cmd.tag, KSU_VERSION_FULL, sizeof(cmd.tag));
#endif

    if (copy_to_user(arg, &cmd, sizeof(cmd))) {
        pr_err("ksunext_compat_version_tag: copy_to_user failed\\n");
        return -EFAULT;
    }

    return 0;
}

// KSU-Next compat: GET_HOOK_MODE (IOCTL 98)
static int do_ksunext_compat_hook_mode(void __user *arg)
{
    struct {
        char mode[16];
    } cmd = { 0 };

#if defined(CONFIG_KSU_TRACEPOINT_HOOK)
    const char *mode = "Tracepoint";
#elif defined(CONFIG_KSU_MANUAL_HOOK)
    const char *mode = "Manual";
#elif defined(CONFIG_KSU_SUSFS)
    const char *mode = "Inline (SuSFS)";
#else
    const char *mode = "Unknown";
#endif

#if LINUX_VERSION_CODE >= KERNEL_VERSION(4, 13, 0)
    strscpy(cmd.mode, mode, sizeof(cmd.mode));
#else
    strlcpy(cmd.mode, mode, sizeof(cmd.mode));
#endif

    if (copy_to_user(arg, &cmd, sizeof(cmd))) {
        pr_err("ksunext_compat_hook_mode: copy_to_user failed\\n");
        return -EFAULT;
    }

    return 0;
}

// 101. HOOK_TYPE - Get hook type"""

BAKASU_KSUNEXT_COMPAT_TABLE = """\
    // KSU-Next manager compat
    {
        .cmd = _IOC(_IOC_READ, 'K', 98, 0),
        .name = "GET_HOOK_MODE_COMPAT",
        .handler = do_ksunext_compat_hook_mode,
        .perm_check = always_allow
    },
    {
        .cmd = _IOC(_IOC_READ, 'K', 99, 0),
        .name = "GET_VERSION_TAG_COMPAT",
        .handler = do_ksunext_compat_version_tag,
        .perm_check = always_allow
    },
    // downstream begin"""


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


def _patch_ksunext_branding(kbuild: Path) -> None:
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


def _patch_sukisu_branding(kernel_dir: Path, branch: str) -> None:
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


def _patch_bakasu_branding(kbuild: Path) -> None:
    content = kbuild.read_text(encoding="utf-8", errors="replace")
    if "KSU_VERSION_FULL := $(KSU_TAG_NAME) Luminaire" in content:
        log("Branding already applied, skipping.")
        return
    old1 = "KSU_VERSION_FULL := $(subst %KSU_VERSION%,$(KSU_VERSION),$(KSU_VERSION_FULL))"
    new1 = old1 + "\nKSU_VERSION_FULL := $(KSU_TAG_NAME) Luminaire"
    old2 = 'ccflags-y += -DKSU_VERSION_FULL=\\"$(KSU_VERSION_FULL)\\"'
    new2 = """ccflags-y += -DKSU_VERSION_FULL='"$(KSU_VERSION_FULL)"'"""
    if old1 not in content or old2 not in content:
        fail("BakaSU branding: expected VERSION_FULL lines not found!")
    kbuild.write_text(content.replace(old1, new1).replace(old2, new2), encoding="utf-8")
    log("Branding applied ✅")


def _patch_bakasu_multimanager(sign_path: Path, apk_path: Path) -> None:
    sign_content = sign_path.read_text(encoding="utf-8", errors="replace")
    if "EXPECTED_SIZE_KSUNEXT" not in sign_content:
        old_sign = (
            "// KOWX712/KernelSU\n"
            "#define EXPECTED_SIZE_KOWX712 0x375\n"
            '#define EXPECTED_HASH_KOWX712 "484fcba6e6c43b1fb09700633bf2fb4758f13cb0b2f4457b80d075084b26c588"'
        )
        new_sign = (
            old_sign
            + "\n\n// rifsxd/KernelSU-Next\n"
            "#define EXPECTED_SIZE_KSUNEXT 0x3e6\n"
            '#define EXPECTED_HASH_KSUNEXT "79e590113c4c4c0c222978e413a5faa801666957b1212a328e46c00c69821bf7"\n\n'
            "// rapli/MamboSU\n"
            "#define EXPECTED_SIZE_MAMBOSU 0x384\n"
            '#define EXPECTED_HASH_MAMBOSU "a9462b8b98ea1ca7901b0cbdcebfaa35f0aa95e51b01d66e6b6d2c81b97746d8"\n\n'
            "// vortexsu/VortexSU\n"
            "#define EXPECTED_SIZE_VORTEXSU 0x381\n"
            '#define EXPECTED_HASH_VORTEXSU "67eec44718428adad14e6a9dca57822759aba7e77a8cad7071f6f6704df8bb48"\n\n'
            "// twj/WildKSU\n"
            "#define EXPECTED_SIZE_WILDKSU 0x381\n"
            '#define EXPECTED_HASH_WILDKSU "52d52d8c8bfbe53dc2b6ff1c613184e2c03013e090fe8905d8e3d5dc2658c2e4"'
        )
        if old_sign not in sign_content:
            fail("BakaSU multi-manager: target block not found in manager_sign.h!")
        sign_path.write_text(sign_content.replace(old_sign, new_sign), encoding="utf-8")

    apk_content = apk_path.read_text(encoding="utf-8", errors="replace")
    if "EXPECTED_SIZE_KSUNEXT" not in apk_content:
        old_apk = "    { EXPECTED_SIZE_KOWX712, EXPECTED_HASH_KOWX712 }, // KOWX712/KernelSU\n#ifdef EXPECTED_SIZE"
        new_apk = (
            "    { EXPECTED_SIZE_KOWX712, EXPECTED_HASH_KOWX712 }, // KOWX712/KernelSU\n"
            "    { EXPECTED_SIZE_KSUNEXT, EXPECTED_HASH_KSUNEXT }, // rifsxd/KernelSU-Next\n"
            "    { EXPECTED_SIZE_MAMBOSU, EXPECTED_HASH_MAMBOSU }, // rapli/MamboSU\n"
            "    { EXPECTED_SIZE_VORTEXSU, EXPECTED_HASH_VORTEXSU }, // vortexsu/VortexSU\n"
            "    { EXPECTED_SIZE_WILDKSU, EXPECTED_HASH_WILDKSU }, // twj/WildKSU\n"
            "#ifdef EXPECTED_SIZE"
        )
        if old_apk not in apk_content:
            fail("BakaSU multi-manager: target block not found in apk_sign.c!")
        apk_path.write_text(apk_content.replace(old_apk, new_apk), encoding="utf-8")
    log("Multi-manager patched ✅")


def _patch_bakasu_ksunext_compat(dispatch_path: Path) -> None:
    content = dispatch_path.read_text(encoding="utf-8", errors="replace")
    if "ksunext_compat" in content:
        log("dispatch.c already patched, skipping.")
        return
    old_funcs = "// 101. HOOK_TYPE - Get hook type"
    old_table = "    // downstream begin"
    if old_funcs not in content or old_table not in content:
        fail("BakaSU KSU-Next compat: target anchors not found in dispatch.c!")
    content = content.replace(old_funcs, BAKASU_KSUNEXT_COMPAT_FUNCS).replace(old_table, BAKASU_KSUNEXT_COMPAT_TABLE)
    dispatch_path.write_text(content, encoding="utf-8")
    log("KSU-Next compat patched ✅")


def _setup_ksu(ctx: BuildContext) -> None:
    ksu_integrate(ctx, "KernelSU", os.environ.get("KSU_REF", ""), "ksu", ctx.kernel_src / "KernelSU")
    log("Branding skipped (official KernelSU exposes no version-tag string) ✅")
    ksu_resolve_tag(ctx, "v0.9.5")
    ksu_publish_version(ctx)
    gki_defconfig_enable(ctx, "CONFIG_KSU")
    log("KernelSU ready ✅")


def _setup_kowsu(ctx: BuildContext) -> None:
    ksu_integrate(ctx, "KowSU", os.environ.get("KOWSU_REF", ""), "kowsu", ctx.kernel_src / "KernelSU")
    ksu_resolve_tag(ctx, "v0.0.1")
    ksu_publish_version(ctx)
    gki_defconfig_enable(ctx, "CONFIG_KSU")
    log("KowSU ready ✅")


def _setup_ksunext(ctx: BuildContext) -> None:
    ksu_dir = ctx.kernel_src / "KernelSU-Next"
    ksu_integrate(ctx, "KernelSU-Next", os.environ.get("KSUNEXT_REF", "dev-susfs"), "ksunext", ksu_dir)
    if (ksu_dir / ".git" / "shallow").is_file():
        run_split(["git", "-C", str(ksu_dir), "fetch", "--unshallow"])

    log("Applying Luminaire branding...")
    _patch_ksunext_branding(ksu_dir / "kernel" / "Kbuild")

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


def _setup_sukisu(ctx: BuildContext) -> None:
    ksu_dir = ctx.kernel_src / "KernelSU"
    branch = "builtin" if ctx.susfs_active else "main"
    mirror_key = "sukisu_builtin" if ctx.susfs_active else "sukisu"
    ref = os.environ.get("SUKISU_BUILTIN_REF", branch) if ctx.susfs_active else os.environ.get("SUKISU_REF", "")

    ksu_integrate(ctx, "SukiSU-Nova", ref, mirror_key, ksu_dir)
    log("Applying Luminaire branding...")
    _patch_sukisu_branding(ksu_dir / "kernel", branch)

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


def _setup_bakasu(ctx: BuildContext) -> None:
    ksu_dir = ctx.kernel_src / "KernelSU"
    ksu_integrate(ctx, "BakaSU", os.environ.get("BAKASU_REF", ""), "bakasu", ksu_dir)
    log("Applying Luminaire branding...")
    _patch_bakasu_branding(ksu_dir / "kernel" / "Kbuild")
    ksu_resolve_tag(ctx, "v4.1.0")
    ksu_publish_version(ctx)
    log("Patching multi-manager support...")
    _patch_bakasu_multimanager(ksu_dir / "kernel" / "manager" / "manager_sign.h", ksu_dir / "kernel" / "manager" / "apk_sign.c")
    log("Patching KSU-Next manager compat...")
    _patch_bakasu_ksunext_compat(ksu_dir / "kernel" / "supercall" / "dispatch.c")
    gki_defconfig_enable(ctx, "CONFIG_KSU")
    log("BakaSU ready ✅")


def _setup_finasu(ctx: BuildContext) -> None:
    ksu_dir = ctx.kernel_src / "FinaSU"
    ksu_integrate(ctx, "FinaSU", os.environ.get("FINASU_REF", ""), "finasu", ksu_dir)
    kbuild = ksu_dir / "kernel" / "Kbuild"
    text = kbuild.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"^KSU_EXPECTED_SIZE := .*$", f"KSU_EXPECTED_SIZE := {FINASU_MANAGER_SIGNATURE_SIZE}", text, flags=re.M)
    text = re.sub(r"^KSU_EXPECTED_HASH := .*$", f"KSU_EXPECTED_HASH := {FINASU_MANAGER_SIGNATURE_HASH}", text, flags=re.M)
    kbuild.write_text(text, encoding="utf-8")
    if f"KSU_EXPECTED_SIZE := {FINASU_MANAGER_SIGNATURE_SIZE}" not in text or f"KSU_EXPECTED_HASH := {FINASU_MANAGER_SIGNATURE_HASH}" not in text:
        fail("FinaSU manager signature patch failed!")
    log("Manager signature set to FinaSU release key ✅")
    log("Branding skipped (FinaSU exposes no Luminaire version field) ✅")
    ksu_resolve_tag(ctx, "v0.1.0")
    ksu_publish_version(ctx)
    gki_defconfig_enable(ctx, "CONFIG_KSU")
    log("FinaSU ready ✅")


def _setup_midorisu(ctx: BuildContext) -> None:
    ksu_dir = ctx.kernel_src / "KernelSU"
    ksu_integrate(ctx, "MidoriSU", os.environ.get("MIDORISU_REF", ""), "midorisu", ksu_dir)
    count_str = mirror_branch_commit_count("midorisu_kow")
    if not count_str.isdigit():
        warn(f"MidoriSU: commit count unavailable — version code falls back to {MIDORISU_VERSION_BASE}")
        count = 0
    else:
        count = int(count_str)
    ctx.ksu_version_code = str(MIDORISU_VERSION_BASE + count)
    ksu_resolve_tag(ctx, "v0.1.0")

    script_text = http_fetch_text(MIDORISU_SETUP_SCRIPT_URL)
    if not re.search(r"^#!", script_text, re.M):
        fail("MidoriSU: setup_ksu.sh looks invalid (no shebang)!")
    timeout = int(os.environ.get("UPSTREAM_SETUP_TIMEOUT", "120"))
    try:
        proc = run(
            ["bash"],
            cwd=ctx.kernel_src,
            env={"KSU_VERSION": ctx.ksu_version_code},
            input_text=script_text,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        fail(f"MidoriSU: setup_ksu.sh timed out after {timeout}s!")
    if proc.returncode != 0:
        fail("MidoriSU: setup_ksu.sh failed!")
    log("MidoriSU: manager and version set up ✅")

    ksu_apply_pinned_commit(ctx, "midorisu_kow", 2, "MidoriSU extras (temp fix)")
    ksu_apply_pinned_commit(ctx, "midorisu_kow", 1, "MidoriSU extras")
    log("Branding skipped (MidoriSU ships its own manager identity) ✅")
    ksu_publish_version(ctx)
    gki_defconfig_enable(ctx, "CONFIG_KSU")
    log("MidoriSU ready ✅")


VARIANT_HANDLERS = {
    "KSU": _setup_ksu,
    "KOWSU": _setup_kowsu,
    "KSUNEXT": _setup_ksunext,
    "SUKISU": _setup_sukisu,
    "BAKASU": _setup_bakasu,
    "FINASU": _setup_finasu,
    "MIDORISU": _setup_midorisu,
}


def run_variant(ctx: BuildContext) -> None:
    if ctx.kernel_variant == "VANILLA":
        drivers_kc = ctx.kernel_src / "drivers" / "Kconfig"
        hook = ctx.kernel_src / "drivers" / "kernelsu" / "Kconfig"
        if drivers_kc.is_file() and 'source "drivers/kernelsu/Kconfig"' in drivers_kc.read_text(errors="replace") and not hook.is_file():
            warn("Kernel source pre-wires a drivers/kernelsu/Kconfig hook with no root solution selected — stubbing an empty Kconfig.")
            hook.parent.mkdir(parents=True, exist_ok=True)
            hook.write_text("# Stub — no root solution selected for this VANILLA build.\n", encoding="utf-8")
        return

    if not ctx.features.supports_version("ksu", ctx.kernel_variant.lower(), ctx.kernel_version):
        fail(f"Root solution '{ctx.kernel_variant}' is not available for kernel {ctx.kernel_version} — not listed under ksu in kernel/features.json.")

    handler = VARIANT_HANDLERS.get(ctx.kernel_variant)
    if handler is None:
        fail(f"Root solution '{ctx.kernel_variant}' has no handler.")

    with group(f"🍀 Root Solution ({ctx.kernel_variant})"):
        handler(ctx)
    mark_stage_ok("CHECKPOINT_ROOT_OK")

    if ctx.susfs_active:
        from luminaire.ksu.susfs import apply_susfs

        with group("🧬 SuSFS"):
            apply_susfs(ctx)
