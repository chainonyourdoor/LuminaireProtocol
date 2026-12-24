# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# ✨ KERNEL — Patches, Device Layer & KaBI
# ======================================================

from __future__ import annotations

import os
import re
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.patch import (
    apply_patch,
    apply_remote_patch,
    gki_defconfig_enable,
    resolve_versioned_patch,
    run_upstream_setup,
    scan_patch_rejects,
)
from luminaire.proc import fail, group, http_fetch_text, log, run_split, warn

BBRV3_PATCHES_BASE = "https://github.com/WildKernels/kernel_patches/raw/main/common/bbrv3"

BBRV3_ENFORCER_TEMPLATE = """
/* ======================================================
 * Luminaire: BBRv3 default-congestion enforcer
 * ====================================================== */
#ifdef {kconfig}
#include <linux/workqueue.h>

#define LUMINAIRE_BBR3_ENFORCE_TRIES 5

static struct delayed_work luminaire_bbr3_enforce_work;
static int luminaire_bbr3_enforce_count;

static void luminaire_bbr3_enforce_fn(struct work_struct *work)
{{
\ttcp_set_default_congestion_control(&init_net, "{algorithm}");
\tif (++luminaire_bbr3_enforce_count < LUMINAIRE_BBR3_ENFORCE_TRIES)
\t\tschedule_delayed_work(&luminaire_bbr3_enforce_work, 20 * HZ);
}}

static int __init luminaire_bbr3_enforce_init(void)
{{
\tINIT_DELAYED_WORK(&luminaire_bbr3_enforce_work, luminaire_bbr3_enforce_fn);
\tschedule_delayed_work(&luminaire_bbr3_enforce_work, 20 * HZ);
\treturn 0;
}}
late_initcall(luminaire_bbr3_enforce_init);
#endif /* {kconfig} */
"""


def _extract_patch_version(patch_file: Path, prefix: str) -> str:
    stem = patch_file.stem
    return stem.removeprefix(f"{prefix}-") if stem.startswith(f"{prefix}-") else stem


def _patch_bore(ctx: BuildContext) -> None:
    base = ctx.root_dir / "kernel" / "patches" / "bore"
    patch = resolve_versioned_patch(base, ctx.kernel_version, "bore-v*.patch")
    log("🔥 Applying BORE CPU scheduler patch...")
    apply_patch("BORE", patch, ctx.kernel_src, fuzz=0)
    gki_defconfig_enable(ctx, "CONFIG_SCHED_BORE")
    ctx.patch_versions["bore"] = _extract_patch_version(patch, "bore")
    log("BORE CPU scheduler integrated ✅")


def _inject_bbrv3_enforcer(tcp_cong_c: Path, algorithm: str, kconfig: str) -> None:
    content = tcp_cong_c.read_text(encoding="utf-8", errors="replace")
    if "luminaire_bbr3_enforce_init" in content:
        log("bbrv3 enforcer: already patched — skipping")
        return
    anchor = "late_initcall(tcp_congestion_default);"
    if anchor not in content:
        fail(f"bbrv3 enforcer: anchor '{anchor}' not found in {tcp_cong_c}")
    block = BBRV3_ENFORCER_TEMPLATE.format(algorithm=algorithm, kconfig=kconfig)
    tcp_cong_c.write_text(content.replace(anchor, anchor + "\n" + block, 1), encoding="utf-8")
    log("bbrv3 enforcer: injected ✅")


def _apply_tolerant_510_sysctl(ctx: BuildContext) -> None:
    sysctl_h = ctx.kernel_src / "include" / "linux" / "sysctl.h"
    if sysctl_h.is_file() and "int proc_dou8vec_minmax(" in sysctl_h.read_text(encoding="utf-8", errors="replace"):
        return

    for fname, label in (
        ("sysctl_add_proc_dou8vec_minmax.patch", "sysctl proc_dou8vec_minmax"),
        ("sysctl_fix_data-races_in_proc_dou8vec_minmax.patch", "sysctl data-races fix"),
    ):
        try:
            patch_text = http_fetch_text(f"{BBRV3_PATCHES_BASE}/{fname}")
        except Exception:
            warn(f"BBRv3: couldn't download the {label} patch — continuing without it")
            if fname.startswith("sysctl_add"):
                return
            continue
        if not patch_text.strip():
            continue
        proc = run_split(
            ["patch", "-p1", "--forward", "--no-backup-if-mismatch", "-r", os.devnull, "-d", str(ctx.kernel_src)],
            input_text=patch_text,
        )
        if proc.returncode != 0:
            warn(f"BBRv3: {label} patch did not apply cleanly — continuing")


def _patch_bbrv3(ctx: BuildContext) -> None:
    base = ctx.root_dir / "kernel" / "patches" / "bbrv3" / ctx.kernel_version
    local_patch = base / f"{ctx.kernel_branch}.patch"
    if not local_patch.is_file():
        lts_patch = base / f"{ctx.android_version}-{ctx.kernel_version}-lts.patch"
        if lts_patch.is_file():
            local_patch = lts_patch

    if local_patch.is_file():
        log(f"🚀 Applying BBRv3 patch (local {local_patch.stem})...")
        apply_patch("BBRv3", local_patch, ctx.kernel_src, fuzz=0)
    else:
        patch_name = f"0001-net-tcp-backport-BBRv3-to-{ctx.android_version}-{ctx.kernel_version}.patch"
        sysctl_src = ctx.kernel_src / "net" / "ipv4" / "sysctl_net_ipv4.c"
        decl = "static int tcp_min_rcvbuf = 4096;"
        detached = False
        if sysctl_src.is_file():
            text = sysctl_src.read_text(encoding="utf-8", errors="replace")
            if re.search(rf"^{re.escape(decl)}$", text, re.M):
                updated = re.sub(rf"^{re.escape(decl)}\n[^\n]*\n?", "", text, count=1, flags=re.M)
                sysctl_src.write_text(updated, encoding="utf-8")
                detached = True

        log(f"🚀 Applying BBRv3 patch ({patch_name})...")
        apply_remote_patch("BBRv3", f"{BBRV3_PATCHES_BASE}/{patch_name}", ctx.kernel_src)

        if detached and sysctl_src.is_file():
            text = sysctl_src.read_text(encoding="utf-8", errors="replace")
            updated = re.sub(r"^/\* obsolete \*/$", f"{decl}\n\n/* obsolete */", text, count=1, flags=re.M)
            sysctl_src.write_text(updated, encoding="utf-8")
            log("BBRv3: tcp_min_rcvbuf declaration restored ✅")

    ipv4_kconfig = ctx.kernel_src / "net" / "ipv4" / "Kconfig"
    has_bbr3_symbol = ipv4_kconfig.is_file() and bool(
        re.search(r"^config TCP_CONG_BBR3\b", ipv4_kconfig.read_text(encoding="utf-8", errors="replace"), re.M)
    )
    if has_bbr3_symbol:
        algorithm = "bbr3"
        kconfig = "CONFIG_TCP_CONG_BBR3"
        gki_defconfig_enable(ctx, "CONFIG_TCP_CONG_ADVANCED", "CONFIG_TCP_CONG_BBR3", "CONFIG_DEFAULT_BBR3")
    else:
        algorithm = "bbr"
        kconfig = "CONFIG_TCP_CONG_BBR"
        gki_defconfig_enable(
            ctx,
            "CONFIG_TCP_CONG_ADVANCED",
            "CONFIG_TCP_CONG_BBR",
            "CONFIG_DEFAULT_BBR",
            "CONFIG_NET_SCH_DEFAULT",
            "CONFIG_DEFAULT_FQ",
        )

    if ctx.kernel_version == "5.10":
        _apply_tolerant_510_sysctl(ctx)

    _inject_bbrv3_enforcer(ctx.kernel_src / "net" / "ipv4" / "tcp_cong.c", algorithm, kconfig)
    log("BBRv3 patch applied, default-congestion enforcer injected ✅")


def _patch_bbg(ctx: BuildContext) -> None:
    log("Setting up Baseband Guard (BBG)...")
    run_upstream_setup("BBG", "https://github.com/vc-teahouse/Baseband-guard/raw/main/setup.sh", ctx.kernel_src)
    if not (ctx.kernel_src / "security" / "baseband-guard").is_symlink():
        fail("BBG: inject failed — security/baseband-guard symlink not found!")
    gki_defconfig_enable(ctx, "CONFIG_BBG")
    ctx.bbg_enabled = True
    log("BBG setup complete ✅ (CONFIG_LSM will be patched after defconfig)")


def _patch_le9uo(ctx: BuildContext) -> None:
    base = ctx.root_dir / "kernel" / "patches" / "le9uo"
    patch = resolve_versioned_patch(base, ctx.kernel_version, "le9uo-v*.patch")
    log("🛡️ Applying le9uo working set protection patch...")
    apply_patch("le9uo", patch, ctx.kernel_src, fuzz=0)

    mm_kconfig = ctx.kernel_src / "mm" / "Kconfig"
    if mm_kconfig.is_file() and re.search(r"^config WORKINGSET_PROTECTION_ENABLED\b", mm_kconfig.read_text(errors="replace"), re.M):
        lines = [
            line
            for line in ctx.defconfig_path.read_text(encoding="utf-8", errors="replace").splitlines()
            if line not in (
                "# le9uo Working Set Protection (Luminaire) — active from boot",
                "CONFIG_WORKINGSET_PROTECTION_ENABLED=y",
            )
            and not re.match(r"^CONFIG_(ANON_MIN_RATIO|CLEAN_LOW_RATIO|CLEAN_MIN_RATIO)=\d+$", line)
        ]
        lines.extend([
            "# le9uo Working Set Protection (Luminaire) — active from boot",
            "CONFIG_WORKINGSET_PROTECTION_ENABLED=y",
            "CONFIG_ANON_MIN_RATIO=5",
            "CONFIG_CLEAN_LOW_RATIO=0",
            "CONFIG_CLEAN_MIN_RATIO=5",
        ])
        ctx.defconfig_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        log("le9uo: defconfig forced (protection active from first boot, anon/clean min ratio 5%) ✅")
    else:
        log("le9uo: patch preset kept (dormant until vm.workingset_protection=1) ✅")

    ctx.patch_versions["le9uo"] = _extract_patch_version(patch, "le9uo")
    log("le9uo Working Set Protection integrated ✅")


def _patch_kcompressd(ctx: BuildContext) -> None:
    base = ctx.root_dir / "kernel" / "patches" / "kcompressd"
    patch = resolve_versioned_patch(base, ctx.kernel_version, "kcompressd-v*.patch")
    log("⚙️ Applying Kcompressd patch...")
    apply_patch("kcompressd", patch, ctx.kernel_src, fuzz=0)
    mm_kconfig = ctx.kernel_src / "mm" / "Kconfig"
    if mm_kconfig.is_file() and re.search(r"^config KCOMPRESSD\b", mm_kconfig.read_text(errors="replace"), re.M):
        gki_defconfig_enable(ctx, "CONFIG_KCOMPRESSD", "CONFIG_CRYPTO_LZ4HC")
    ctx.patch_versions["kcompressd"] = _extract_patch_version(patch, "kcompressd")
    log("Kcompressd integrated ✅")


def _patch_reflex(ctx: BuildContext) -> None:
    base = ctx.root_dir / "kernel" / "patches" / "reflex"
    patch = resolve_versioned_patch(base, ctx.kernel_version, "reflex-v*.patch")
    log("⚡ Applying Reflex CPUFreq governor patch...")
    apply_patch("Reflex", patch, ctx.kernel_src, fuzz=0)
    gki_defconfig_enable(ctx, "CONFIG_CPU_FREQ_GOV_REFLEX")
    ctx.patch_versions["reflex"] = _extract_patch_version(patch, "reflex")
    log("Reflex CPUFreq governor integrated ✅")


def _patch_adios(ctx: BuildContext) -> None:
    base = ctx.root_dir / "kernel" / "patches" / "adios"
    patch = resolve_versioned_patch(base, ctx.kernel_version, "adios-v*.patch")
    log("💾 Applying ADIOS I/O scheduler patch...")
    apply_patch("ADIOS", patch, ctx.kernel_src, fuzz=0)
    gki_defconfig_enable(ctx, "CONFIG_MQ_IOSCHED_ADIOS")
    ctx.patch_versions["adios"] = _extract_patch_version(patch, "adios")
    log("ADIOS I/O scheduler integrated ✅")


def _patch_fixmap_revert(ctx: BuildContext) -> None:
    base = ctx.root_dir / "kernel" / "patches" / "fixmap_revert"
    patch = resolve_versioned_patch(base, ctx.kernel_version, "fixmap_revert.patch")
    log("↩️ Reverting arm64 fixmap early_ioremap change...")
    apply_patch("Fixmap revert", patch, ctx.kernel_src)
    log("arm64 fixmap early_ioremap change reverted ✅")


def _patch_ds4(ctx: BuildContext) -> None:
    base = ctx.root_dir / "kernel" / "patches" / "ds4"
    patch = resolve_versioned_patch(base, ctx.kernel_version, "ds4-clones.patch")
    log("🎮 Applying DualShock 4 clone fallback patch...")
    apply_patch("DS4 clones", patch, ctx.kernel_src, fuzz=0)
    log("DualShock 4 clone fallback integrated ✅")


def _patch_boeffla(ctx: BuildContext) -> None:
    base = ctx.root_dir / "kernel" / "patches" / "boeffla"
    patch = resolve_versioned_patch(base, ctx.kernel_version, "boeffla.patch")
    log("🔋 Applying Boeffla wakelock blocker patch...")
    apply_patch("Boeffla wakelock blocker", patch, ctx.kernel_src, fuzz=0)
    gki_defconfig_enable(ctx, "CONFIG_BOEFFLA_WL_BLOCKER")
    log("Boeffla wakelock blocker integrated ✅")


def _patch_sss(ctx: BuildContext) -> None:
    base = ctx.root_dir / "kernel" / "patches" / "sss"
    patch = resolve_versioned_patch(base, ctx.kernel_version, "sss.patch")
    log("⚡ Applying sss CPUFreq governor patch...")
    apply_patch("sss governor", patch, ctx.kernel_src, fuzz=0)
    gki_defconfig_enable(ctx, "CONFIG_CPU_FREQ_GOV_SSS")
    log("sss CPUFreq governor integrated ✅")


PATCH_HANDLERS = {
    "bore": _patch_bore,
    "bbrv3": _patch_bbrv3,
    "bbg": _patch_bbg,
    "le9uo": _patch_le9uo,
    "kcompressd": _patch_kcompressd,
    "reflex": _patch_reflex,
    "adios": _patch_adios,
    "fixmap_revert": _patch_fixmap_revert,
    "ds4": _patch_ds4,
    "boeffla": _patch_boeffla,
    "sss": _patch_sss,
}


def run_patches(ctx: BuildContext) -> None:
    with group("✨ Patches"):
        for feature in ctx.features.tokens("patches"):
            if not ctx.features.supports_version("patches", feature, ctx.kernel_version):
                warn(
                    f"Patch feature '{feature}' isn't backported for kernel {ctx.kernel_version} yet — skipping "
                    "(always-on, not a user toggle; shows as N/A in the release caption, not a Disable)."
                )
                ctx.skipped_patches.append(feature)
                continue
            handler = PATCH_HANDLERS.get(feature)
            if handler is None:
                fail(f"Patch feature '{feature}' is marked supported for kernel {ctx.kernel_version} in kernel/features.json but has no handler.")
            handler(ctx)
            ctx.applied_patches.append(feature)


def _apply_device_patch(ctx: BuildContext, device: str, feature: str, meta: dict) -> None:
    patch_dir = ctx.root_dir / "device" / device / "patches" / feature
    if meta.get("kleaf_only") and ctx.build_system != "KLEAF":
        log(f"Device patch '{feature}' is Kleaf-only — skipping")
        return
    if feature == "banner" and ctx.build_system != "KLEAF":
        log("Banner: linker string already cleaned by compiler_string core — skipping")
        return

    patch_files = sorted(patch_dir.glob("*.patch"))
    if not patch_files:
        fail(f"Device patch '{feature}' is listed in device/{device}/device.json but no .patch file exists in {patch_dir}")
    for pf in patch_files:
        apply_patch(meta.get("name", feature), pf, ctx.kernel_src, fuzz=0)

    configs = list(meta.get("configs", []))
    if feature == "bypasscharging" and "CONFIG_MCA_BYPASS" not in configs:
        configs.append("CONFIG_MCA_BYPASS")
    if configs:
        gki_defconfig_enable(ctx, *configs)


def run_device(ctx: BuildContext) -> None:
    device = ctx.features.device_name
    if not device:
        return
    with group(f"📱 Device ({device})"):
        os.environ["DEVICE_NAME"] = device
        for feature, meta in ctx.features.device_patches().items():
            versions = meta.get("versions", [])
            if ctx.kernel_version not in versions:
                warn(f"Device patch '{feature}' isn't available for kernel {ctx.kernel_version} — skipping.")
                ctx.skipped_patches.append(feature)
                continue
            _apply_device_patch(ctx, device, feature, meta)
            if not meta.get("hidden", False):
                ctx.applied_patches.append(feature)


def apply_kabi_patches(ctx: BuildContext) -> None:
    for name in ctx.features.kabi_patches(ctx.kernel_version):
        patch = ctx.root_dir / "kernel" / "patches" / "kabi" / f"{name}.patch"
        if not patch.is_file():
            fail(f"KaBI patch missing: {name}.patch")
        apply_patch(f"KaBI {patch.name}", patch, ctx.kernel_src, fuzz=3)
    scan_patch_rejects(ctx.kernel_src)
