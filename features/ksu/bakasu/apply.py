# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

import os
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.ksu.runner import ksu_integrate, ksu_publish_version, ksu_resolve_tag
from luminaire.patch import gki_defconfig_enable
from luminaire.proc import fail, log

KSUNEXT_COMPAT_FUNCS = """\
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

KSUNEXT_COMPAT_TABLE = """\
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


def _patch_branding(kbuild: Path) -> None:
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


def _patch_multimanager(sign_path: Path, apk_path: Path) -> None:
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


def _patch_ksunext_compat(dispatch_path: Path) -> None:
    content = dispatch_path.read_text(encoding="utf-8", errors="replace")
    if "ksunext_compat" in content:
        log("dispatch.c already patched, skipping.")
        return
    old_funcs = "// 101. HOOK_TYPE - Get hook type"
    old_table = "    // downstream begin"
    if old_funcs not in content or old_table not in content:
        fail("BakaSU KSU-Next compat: target anchors not found in dispatch.c!")
    content = content.replace(old_funcs, KSUNEXT_COMPAT_FUNCS).replace(old_table, KSUNEXT_COMPAT_TABLE)
    dispatch_path.write_text(content, encoding="utf-8")
    log("KSU-Next compat patched ✅")


def apply(ctx: BuildContext, _feature_dir: Path) -> None:
    ksu_dir = ctx.kernel_src / "KernelSU"
    ksu_integrate(ctx, "BakaSU", os.environ.get("BAKASU_REF", ""), "bakasu", ksu_dir)
    log("Applying Luminaire branding...")
    _patch_branding(ksu_dir / "kernel" / "Kbuild")
    ksu_resolve_tag(ctx, "v4.1.0")
    ksu_publish_version(ctx)
    log("Patching multi-manager support...")
    _patch_multimanager(ksu_dir / "kernel" / "manager" / "manager_sign.h", ksu_dir / "kernel" / "manager" / "apk_sign.c")
    log("Patching KSU-Next manager compat...")
    _patch_ksunext_compat(ksu_dir / "kernel" / "supercall" / "dispatch.c")
    gki_defconfig_enable(ctx, "CONFIG_KSU")
    log("BakaSU ready ✅")
