# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🏷️ BRANDING — Build Identity & Versioning
# ======================================================

from __future__ import annotations

import os
import re
import time
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.proc import fail, log, warn


def _extract_sublevel(makefile: Path) -> str:
    if not makefile.is_file():
        return ""
    match = re.search(r"^SUBLEVEL\s*=\s*(\S+)", makefile.read_text(errors="replace"), re.M)
    return match.group(1) if match else ""


def _extract_kmi_generation(kernel_src: Path) -> str:
    for name in ("build.config.common", "build.config.constants"):
        path = kernel_src / name
        if not path.is_file():
            continue
        match = re.search(r"^KMI_GENERATION=(.+)$", path.read_text(errors="replace"), re.M)
        if match:
            return match.group(1).strip()
    return ""


def _ensure_scmversion_support(setlocalversion: Path) -> None:
    if not setlocalversion.is_file():
        return
    content = setlocalversion.read_text(encoding="utf-8", errors="replace")
    if ".scmversion" in content:
        return
    anchor = '\tcd "$srctree"\n'
    injection = (
        '\tcd "$srctree"\n\n'
        "\tif test -e .scmversion; then\n"
        "\t\tcat .scmversion\n"
        "\t\treturn\n"
        "\tfi\n"
    )
    if anchor not in content:
        fail("setlocalversion: .scmversion support patch did not apply!")
    setlocalversion.write_text(content.replace(anchor, injection, 1), encoding="utf-8")
    log("setlocalversion: .scmversion support restored ✅")


def _set_defconfig_localversion(defconfig: Path, value: str) -> None:
    if not defconfig.is_file():
        return
    content = defconfig.read_text(encoding="utf-8", errors="replace")
    target_line = f'CONFIG_LOCALVERSION="{value}"'
    if re.search(r"^CONFIG_LOCALVERSION=.*$", content, re.M):
        updated = re.sub(r"^CONFIG_LOCALVERSION=.*$", target_line, content, count=1, flags=re.M)
    else:
        sep = "" if (not content or content.endswith("\n")) else "\n"
        updated = f"{content}{sep}{target_line}\n"
    defconfig.write_text(updated, encoding="utf-8")


def apply_branding(ctx: BuildContext) -> None:
    ctx.sublevel = _extract_sublevel(ctx.kernel_src / "Makefile")
    if not ctx.sublevel:
        fail("SUBLEVEL not found in kernel Makefile — kernel source may be missing or corrupted!")

    ctx.kmi_generation = _extract_kmi_generation(ctx.kernel_src)
    if not ctx.kmi_generation:
        fail("KMI_GENERATION not found!")

    identity = ctx.build_identity_override
    if "@" in identity:
        ctx.build_user, ctx.build_host = identity.split("@", 1)
    elif identity:
        ctx.build_user = identity
        ctx.build_host = ""

    if ctx.build_user:
        os.environ["BUILD_USER"] = ctx.build_user
        os.environ["KBUILD_BUILD_USER"] = ctx.build_user
    else:
        os.environ.pop("BUILD_USER", None)
        os.environ.pop("KBUILD_BUILD_USER", None)

    if ctx.build_host:
        os.environ["BUILD_HOST"] = ctx.build_host
        os.environ["KBUILD_BUILD_HOST"] = ctx.build_host
    else:
        os.environ.pop("BUILD_HOST", None)
        os.environ.pop("KBUILD_BUILD_HOST", None)

    if ctx.localversion_override:
        ctx.localversion = f"-{ctx.android_version}-{ctx.kmi_generation}{ctx.localversion_override}"
        os.environ["LOCALVERSION"] = ctx.localversion
    else:
        ctx.localversion = ""
        os.environ.pop("LOCALVERSION", None)
        log("LOCALVERSION_OVERRIDE empty — using stock kernel versioning (no custom tag)")

    ctx.build_timestamp = time.strftime("%a %b %d %H:%M:%S %Z %Y")
    os.environ["KBUILD_BUILD_TIMESTAMP"] = ctx.build_timestamp

    _ensure_scmversion_support(ctx.kernel_src / "scripts" / "setlocalversion")

    user_disp = ctx.build_user or "(stock)"
    host_disp = ctx.build_host or "(stock)"
    lv_disp = ctx.localversion or "(stock, no LOCALVERSION)"

    if ctx.build_system != "KLEAF":
        if ctx.localversion_override:
            _set_defconfig_localversion(ctx.defconfig_path, "")
        log(f"Branding: {user_disp}@{host_disp} | {lv_disp} ✅")
        return

    (ctx.kernel_src / ".scmversion").touch()

    if ctx.localversion_override and ctx.defconfig_path.is_file():
        _set_defconfig_localversion(ctx.defconfig_path, ctx.localversion_override)
        log(f"Kleaf CONFIG_LOCALVERSION patched ({ctx.localversion_override}) — android+kmi supplied by Kleaf's own stamping ✅")

    mkcompile_h = ctx.kernel_src / "scripts" / "mkcompile_h"
    if mkcompile_h.is_file():
        content = mkcompile_h.read_text(encoding="utf-8", errors="replace")
        if ctx.build_user:
            content = re.sub(r"(LINUX_COMPILE_BY=).*", rf'\1"{ctx.build_user}"', content)
        if ctx.build_host:
            content = re.sub(r"(LINUX_COMPILE_HOST=).*", rf'\1"{ctx.build_host}"', content)
        mkcompile_h.write_text(content, encoding="utf-8")
        log("mkcompile_h patched ✅")
        for idx, line in enumerate(content.splitlines(), 1):
            if "LINUX_COMPILE_BY" in line or "LINUX_COMPILE_HOST" in line:
                log(f"  {idx}:{line}")
    else:
        warn(f"mkcompile_h not found at: {mkcompile_h}")

    build_epoch = str(int(time.time()))
    stamp_bzl = ctx.kernel_dir / "build" / "kernel" / "kleaf" / "impl" / "stamp.bzl"
    if stamp_bzl.is_file():
        stamp_text = stamp_bzl.read_text(encoding="utf-8", errors="replace")
        stamp_text = stamp_text.replace("export SOURCE_DATE_EPOCH=0", f"export SOURCE_DATE_EPOCH={build_epoch}")
        stamp_bzl.write_text(stamp_text, encoding="utf-8")
        log("stamp.bzl SOURCE_DATE_EPOCH patched ✅")
    else:
        warn(f"stamp.bzl not found at: {stamp_bzl}")

    kleaf_args = ["--noincompatible_strict_action_env"]
    if ctx.build_user:
        kleaf_args.append(f"--action_env=KBUILD_BUILD_USER={ctx.build_user}")
    if ctx.build_host:
        kleaf_args.append(f"--action_env=KBUILD_BUILD_HOST={ctx.build_host}")
    ctx.branding_kleaf_args = kleaf_args

    log(f"Branding: {user_disp}@{host_disp} | {lv_disp} ✅")
