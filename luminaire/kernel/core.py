# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🔧 KERNEL — Core Features
# ======================================================

from __future__ import annotations

import base64
import hashlib
import os
import re
import shutil
import tempfile
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.proc import download_file, fail, group, log, run_split, warn

OPENSSL3_ANCHOR = "#ifdef USE_PKCS11_ENGINE\nstatic const char *key_pass;\n#endif"
OPENSSL3_DEFINE_BLOCK = (
    "/* Luminaire: USE_PKCS11_ENGINE is used below to gate key_pass but is\n"
    " * never actually defined upstream in this file (partial OpenSSL-3\n"
    " * backport) -- define it here whenever ENGINE API is available. */\n"
    "#if !defined(OPENSSL_NO_ENGINE) && !defined(OPENSSL_NO_DEPRECATED_3_0)\n"
    "#define USE_PKCS11_ENGINE\n"
    "#endif\n"
)


def _dirty_flag(ctx: BuildContext) -> None:
    setlocal = ctx.kernel_src / "scripts" / "setlocalversion"
    if setlocal.is_file():
        text = setlocal.read_text(encoding="utf-8", errors="replace")
        setlocal.write_text(text.replace("-dirty", ""), encoding="utf-8")

    stamp_bzl = ctx.kernel_dir / "build" / "kernel" / "kleaf" / "impl" / "stamp.bzl"
    if stamp_bzl.is_file():
        lines = []
        for line in stamp_bzl.read_text(encoding="utf-8", errors="replace").splitlines():
            if "stable_scmversion_cmd" in line:
                line = line.replace("-maybe-dirty", "")
            lines.append(line)
        stamp_bzl.write_text("\n".join(lines) + "\n", encoding="utf-8")

    log("Dirty flags cleaned ✅")


def _parse_version_tuple(raw: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", raw)
    return tuple(int(n) for n in nums) if nums else (0,)


def _glibc_fix(ctx: BuildContext) -> None:
    out = run_split(["ldd", "--version"]).stdout.splitlines()
    ver_str = out[0].split()[-1] if out else ""
    if _parse_version_tuple(ver_str) < (2, 38):
        log("GLIBC < 2.38 detected, fix not needed ✅")
        return

    log("Applying GLIBC >= 2.38 fix...")
    makefile = ctx.kernel_src / "tools" / "bpf" / "resolve_btfids" / "Makefile"
    if not makefile.is_file():
        warn("GLIBC fix: resolve_btfids/Makefile not found — skipping")
        return

    content = makefile.read_text(encoding="utf-8", errors="replace")
    old = "$(Q)$(MAKE) -C $(SUBCMD_SRC) OUTPUT=$(abspath $(dir $@))/ $(abspath $@)"
    new = '$(Q)$(MAKE) -C $(SUBCMD_SRC) EXTRA_CFLAGS="$(CFLAGS)" OUTPUT=$(abspath $(dir $@))/ $(abspath $@)'
    if old in content:
        makefile.write_text(content.replace(old, new), encoding="utf-8")
        log("GLIBC fix applied ✅")
    elif 'EXTRA_CFLAGS="$(CFLAGS)"' in content:
        log("GLIBC fix already applied, skipping ✅")
    elif "HOST_OVERRIDES" in content and "EXTRA_CFLAGS=" in content:
        log("GLIBC fix not needed — upstream Makefile already passes EXTRA_CFLAGS via HOST_OVERRIDES ✅")
    else:
        warn("GLIBC fix: unrecognized resolve_btfids/Makefile structure — skipping")


def _protected_exports(ctx: BuildContext) -> None:
    android_dir = ctx.kernel_src / "android"
    if android_dir.is_dir():
        for entry in android_dir.glob("abi_gki_protected_exports_*"):
            if entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)

    build_bazel = ctx.kernel_src / "BUILD.bazel"
    if build_bazel.is_file():
        lines = [
            line
            for line in build_bazel.read_text(encoding="utf-8", errors="replace").splitlines()
            if not re.match(r'^\s*"protected_exports_list"\s*:\s*"android/abi_gki_protected_exports_aarch64",\s*$', line)
        ]
        build_bazel.write_text("\n".join(lines) + "\n", encoding="utf-8")

    modules_bzl = ctx.kernel_src / "modules.bzl"
    if modules_bzl.is_file():
        text = modules_bzl.read_text(encoding="utf-8", errors="replace")
        updated = re.sub(r"protected_modules = \[.*\]", "protected_modules = []", text)
        modules_bzl.write_text(updated, encoding="utf-8")

    log("Protected exports removed ✅")


def patch_mkcompile_h(path: Path, compiler_string: str) -> bool:
    content = path.read_text(encoding="utf-8", errors="replace")
    clean_ld = (
        "LD_VERSION=$(LC_ALL=C $LD -v 2>/dev/null | head -n1 | "
        "grep -oP 'LLD\\s+\\K[0-9]+\\.[0-9]+\\.[0-9]+' | "
        "head -n1 | sed 's/^/LLD /')"
    )
    if f'CC_VERSION="{compiler_string}"' in content and clean_ld in content:
        log("compiler_string_patch: already patched — skipping")
        return False

    lines = content.split("\n")
    out: list[str] = []
    i = 0
    cc_replaced = False
    ld_replaced = False
    while i < len(lines):
        line = lines[i]
        if not cc_replaced and re.match(r'\s*CC_VERSION="\$\d+"', line):
            out.append(f'CC_VERSION="{compiler_string}"')
            i += 1
            cc_replaced = True
            continue
        if not ld_replaced and re.match(r"\s*LD_VERSION=\$\(", line):
            depth = 0
            in_squote = False
            j = i
            closed = False
            while j < len(lines):
                for ch in lines[j]:
                    if ch == "'":
                        in_squote = not in_squote
                    elif not in_squote:
                        if ch == "(":
                            depth += 1
                        elif ch == ")":
                            depth -= 1
                if depth <= 0:
                    closed = True
                    break
                j += 1
            if not closed:
                fail("compiler_string_patch: LD_VERSION=$(...) block never closes before EOF")
            out.append(clean_ld)
            i = j + 1
            ld_replaced = True
            continue
        out.append(line)
        i += 1

    if not cc_replaced and not ld_replaced:
        warn("compiler_string_patch: no patterns matched — skipping write")
        return False
    if not cc_replaced or not ld_replaced:
        fail("compiler_string_patch: partial match — aborting to prevent inconsistent compiler string")

    path.write_text("\n".join(out), encoding="utf-8")
    log(f"mkcompile_h patched: CC='{compiler_string}', LD='LLD X.Y.Z' ✅")
    return True


def _compiler_string(ctx: BuildContext) -> None:
    if ctx.build_system == "KLEAF":
        return
    mkcompile_h = ctx.kernel_src / "scripts" / "mkcompile_h"
    if not mkcompile_h.is_file():
        warn("mkcompile_h not found, skipping compiler string patch")
        return
    if patch_mkcompile_h(mkcompile_h, ctx.compiler_string):
        log("Compiler string patched in mkcompile_h ✅")


def patch_module_bypass(path: Path) -> None:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    anchor_idx = next((idx for idx, line in enumerate(lines) if "bad_version:" in line), None)
    if anchor_idx is None:
        fail(f"module_bypass: anchor 'bad_version:' not found in {path}")
    for idx in range(anchor_idx + 1, len(lines)):
        stripped = lines[idx].strip()
        if stripped == "return 1;":
            log("module_bypass: already patched — skipping")
            return
        if stripped == "return 0;":
            lines[idx] = lines[idx].replace("return 0;", "return 1;", 1)
            path.write_text("".join(lines), encoding="utf-8")
            log(f"module_bypass: patched return value at {path.name}:{idx + 1} ✅")
            return
    fail(f"module_bypass: 'return 0;' not found after 'bad_version:' in {path}")


def _module_bypass(ctx: BuildContext) -> None:
    if os.environ.get("MODULE_BYPASS_ENABLED", "true").lower() != "true":
        log("Module version bypass disabled (MODULE_BYPASS_ENABLED=false) — skipping")
        return
    for rel in ("kernel/module/version.c", "kernel/module.c"):
        candidate = ctx.kernel_src / rel
        if candidate.is_file():
            patch_module_bypass(candidate)
            log("Module version bypass applied ✅")
            return
    warn("Module version bypass: neither kernel/module/version.c nor kernel/module.c found — skipping")


def patch_openssl3_compat(path: Path) -> bool:
    content = path.read_text(encoding="utf-8", errors="replace")
    if re.search(r"^\s*#\s*define\s+USE_PKCS11_ENGINE\b", content, re.M):
        log("openssl3_compat: USE_PKCS11_ENGINE already defined — skipping")
        return False
    if OPENSSL3_ANCHOR not in content:
        if "USE_PKCS11_ENGINE" not in content:
            log("openssl3_compat: USE_PKCS11_ENGINE not used in extract-cert.c — not needed")
            return False
        fail("openssl3_compat: anchor not found in extract-cert.c — upstream may have changed this file")
    path.write_text(content.replace(OPENSSL3_ANCHOR, OPENSSL3_DEFINE_BLOCK + OPENSSL3_ANCHOR, 1), encoding="utf-8")
    log("extract-cert.c patched: USE_PKCS11_ENGINE now defined ✅")
    return True


def _openssl3_compat(ctx: BuildContext) -> None:
    if ctx.build_system == "KLEAF":
        return
    extract_cert = ctx.kernel_src / "certs" / "extract-cert.c"
    if not extract_cert.is_file():
        warn("extract-cert.c not found, skipping OpenSSL 3 compat patch")
        return
    if patch_openssl3_compat(extract_cert):
        log("OpenSSL 3 compat patched in extract-cert.c ✅")


def _stock_config(ctx: BuildContext) -> None:
    base_url = f"https://android.googlesource.com/kernel/prebuilts/{ctx.kernel_version}/arm64"
    android_num = ctx.android_version.removeprefix("android")
    refs = ("refs/heads/main", f"refs/heads/android{android_num}-release")

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        image_path = tmp / f"kernel-{ctx.kernel_version}-gz"
        b64_path = tmp / f"kernel-{ctx.kernel_version}-gz.b64"
        extracted_path = tmp / "stock_defconfig"

        used_ref = ""
        for ref in refs:
            try:
                download_file(f"{base_url}/+/{ref}/kernel-{ctx.kernel_version}-gz?format=TEXT", b64_path, timeout=600)
                raw = base64.b64decode(b64_path.read_bytes())
                if raw:
                    image_path.write_bytes(raw)
                    used_ref = ref
                    break
            except Exception:
                image_path.unlink(missing_ok=True)
                b64_path.unlink(missing_ok=True)

        if not image_path.is_file() or image_path.stat().st_size == 0:
            fail(f"Stock config: could not download kernel-{ctx.kernel_version}-gz from android.googlesource.com")

        proc = run_split(["sh", str(ctx.kernel_src / "scripts" / "extract-ikconfig"), str(image_path)])
        if proc.returncode != 0:
            if proc.stderr:
                print(proc.stderr, flush=True)
            fail("Stock config: extract-ikconfig failed")

        extracted = proc.stdout
        if "Kernel Configuration" not in "\n".join(extracted.splitlines()[:5]):
            fail("Stock config: extracted file is not a kernel config")
        extracted_path.write_text(extracted, encoding="utf-8")

        ver_match = re.search(r"^# Linux/arm64 (.*) Kernel Configuration$", extracted, re.M)
        cfg_version = ver_match.group(1) if ver_match else "unknown"
        img_sha = hashlib.sha256(image_path.read_bytes()).hexdigest()[:12]

        markers = sum(1 for line in extracted.splitlines() if re.search(r"CONFIG_KSU|SCHED_BORE|SUSFS", line))
        if markers:
            warn(f"Stock config: {markers} KSU/SUSFS/BORE marker(s) found in the stock config")

        kernel_makefile = ctx.kernel_src / "kernel" / "Makefile"
        mk_text = kernel_makefile.read_text(encoding="utf-8", errors="replace")
        old_rule = "$(obj)/config_data: $(KCONFIG_CONFIG) FORCE"
        new_rule = "$(obj)/config_data: arch/arm64/configs/stock_defconfig FORCE"
        if old_rule not in mk_text:
            fail("Stock config: config_data rule not found in kernel/Makefile")

        target_cfg = ctx.kernel_src / "arch" / "arm64" / "configs" / "stock_defconfig"
        shutil.copy2(extracted_path, target_cfg)
        kernel_makefile.write_text(mk_text.replace(old_rule, new_rule, 1), encoding="utf-8")
        if "config_data: arch/arm64/configs/stock_defconfig FORCE" not in kernel_makefile.read_text(encoding="utf-8", errors="replace"):
            fail("Stock config: kernel/Makefile patch did not apply")

        line_count = len(extracted.splitlines())
        log(f"Stock config spoof applied ✅ ({line_count} lines, {used_ref.removeprefix('refs/heads/')}, {cfg_version}, image {img_sha})")


CORE_HANDLERS = {
    "dirty_flag": _dirty_flag,
    "glibc": _glibc_fix,
    "protected_exports": _protected_exports,
    "compiler_string": _compiler_string,
    "module_bypass": _module_bypass,
    "openssl3_compat": _openssl3_compat,
    "stock_config": _stock_config,
}


def run_core(ctx: BuildContext) -> None:
    with group("🔧 Core"):
        for feature in ctx.features.tokens("core"):
            if ctx.features.device_disables("core", feature):
                log(f"Core feature '{feature}' is disabled for this device — skipping")
                continue
            handler = CORE_HANDLERS.get(feature)
            if handler is None:
                fail(f"Core feature '{feature}' is listed in kernel/features.json but has no handler.")
            handler(ctx)
