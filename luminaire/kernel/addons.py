# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# ⚡ KERNEL — Addons (NoMount, Droidspaces, Re:Kernel, NTSync, MGLRU, RKPVB)
# ======================================================

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.patch import apply_patch, apply_remote_patch, gki_defconfig_enable, run_upstream_setup
from luminaire.proc import fail, git, git_quiet, github_api_json, group, log, retry, retry_rc, warn

DROIDSPACES_REPO = "https://github.com/ravindu644/Droidspaces-OSS"
DROIDSPACES_GUIDE = "Documentation/Kernel-Configuration.md"
DROIDSPACES_KABI_DIR = "Documentation/resources/kernel-patches/GKI"
DROIDSPACES_BLOCKED_CONFIGS = {"CONFIG_CFS_BANDWIDTH", "CONFIG_CGROUP_PIDS", "CONFIG_NF_TABLES"}
DROIDSPACES_BASE_CONFIGS = [
    "CONFIG_SYSVIPC",
    "CONFIG_POSIX_MQUEUE",
    "CONFIG_PID_NS",
    "CONFIG_IPC_NS",
    "CONFIG_UTS_NS",
    "CONFIG_DEVTMPFS",
    "CONFIG_CGROUP_DEVICE",
    "CONFIG_NET_NS",
    "CONFIG_NETFILTER_XT_TARGET_LOG",
    "CONFIG_NETFILTER_XT_MATCH_RECENT",
    "CONFIG_NETFILTER_XT_MATCH_ADDRTYPE",
    "CONFIG_BINFMT_ELF",
    "CONFIG_BINFMT_SCRIPT",
    "CONFIG_USER_NS",
    "CONFIG_MACVLAN",
    "CONFIG_IP6_NF_NAT",
    "CONFIG_IP6_NF_TARGET_MASQUERADE",
    "CONFIG_IP_NF_TARGET_REJECT",
    "CONFIG_IP6_NF_TARGET_REJECT",
    "CONFIG_IP_SET",
    "CONFIG_IP_SET_HASH_IP",
    "CONFIG_IP_SET_HASH_NET",
    "CONFIG_NETFILTER_XT_SET",
    "CONFIG_TMPFS_POSIX_ACL",
    "CONFIG_TMPFS_XATTR",
]
DROIDSPACES_UPSTREAM_KABI_MAP = {
    "sysvipc_below_6_12": "below-kernel-6.12/001.GKI-below-6.12-fix_sysvipc_kabi_6_7_8.patch",
    "posix_mqueue_5_10": "below-kernel-6.12/002.5.10_or_lower_use_android_abi_padding_for_posix_mqueue.patch",
    "sysvipc_6_12": "kernel-6.12/001.GKI-6.12-or-above-fix_sysvipc_kabi.patch",
}

REKERNEL_REPO = "https://github.com/Sakion-Team/Re-Kernel"
REKERNEL_X_REPO = "https://github.com/myflavor/ReKernel-X"
REKERNEL_X_RENAMES = (
    ("start_rekernel", "rkx_start"),
    ("exit_rekernel", "rkx_exit"),
    ("sendMessage", "rkx_sendMessage"),
    ("net_uid_add", "rkx_net_uid_add"),
    ("net_uid_del", "rkx_net_uid_del"),
    ("register_signal", "rkx_register_signal"),
    ("unregister_signal", "rkx_unregister_signal"),
    ("register_netfilter", "rkx_register_netfilter"),
    ("unregister_netfilter", "rkx_unregister_netfilter"),
    ("register_binder", "rkx_register_binder"),
    ("unregister_binder", "rkx_unregister_binder"),
)

NTSYNC_PATCHES_BASE = "https://github.com/WildKernels/kernel_patches/raw/main/common/ntsync"
RKPVB_PATCH_URL = "https://raw.githubusercontent.com/midori01/gki_ksu_workflow/main/.github/patches/rkpvb.patch"
RKPSCOPE_REPO = "midori01/RkpScope"

MGLRU_MARKER = "luminaire: force MGLRU on"
MGLRU_CAPS_ANCHOR = (
    "\telse if (kstrtouint(buf, 0, &caps))\n"
    "\t\treturn -EINVAL;\n"
    "\n"
    "\tfor (i = 0; i < NR_LRU_GEN_CAPS; i++) {"
)
MGLRU_CAPS_REPLACEMENT = (
    "\telse if (kstrtouint(buf, 0, &caps))\n"
    "\t\treturn -EINVAL;\n"
    "\n"
    f"\t/* {MGLRU_MARKER} */\n"
    "\tcaps |= BIT(LRU_GEN_CORE) | BIT(LRU_GEN_MM_WALK) | BIT(LRU_GEN_NONLEAF_YOUNG);\n"
    "\n"
    "\tfor (i = 0; i < NR_LRU_GEN_CAPS; i++) {"
)
MGLRU_STATE_ANCHOR = "\t\tif (i == LRU_GEN_CORE)\n\t\t\tlru_gen_change_state(enabled);"
MGLRU_STATE_REPLACEMENT = "\t\tif (i == LRU_GEN_CORE)\n\t\t\tlru_gen_change_state(true);"


def _addon_nomount(ctx: BuildContext) -> bool:
    ref = "master"
    url = f"https://raw.githubusercontent.com/maxsteeel/nomount/refs/heads/{ref}/kernel/setup.sh"
    fs_dir = ctx.kernel_src / "fs"
    if not fs_dir.is_dir():
        alt = ctx.kernel_src / "common" / "fs"
        if alt.is_dir():
            fs_dir = alt
        else:
            warn(f"NoMount: fs/ directory not found under {ctx.kernel_src} — skipping")
            return False

    log("Integrating NoMount (built-in)...")
    if not run_upstream_setup("NoMount", url, ctx.kernel_src, ref, required=False):
        warn("NoMount setup script failed — skipping")
        return False

    makefile_ok = (fs_dir / "Makefile").is_file() and "nomount" in (fs_dir / "Makefile").read_text(errors="replace")
    kconfig_ok = (fs_dir / "Kconfig").is_file() and 'source "fs/nomount/Kconfig"' in (fs_dir / "Kconfig").read_text(errors="replace")
    if not (fs_dir / "nomount").is_symlink() or not makefile_ok or not kconfig_ok:
        warn("NoMount integration incomplete — kernel will build without NoMount")
        return False
    log("NoMount integrated ✅")

    log("Enabling NoMount config...")
    gki_defconfig_enable(ctx, "CONFIG_NOMOUNT")

    prop = ctx.kernel_src / "NoMount" / "module" / "module.prop"
    if prop.is_file():
        m = re.search(r"^version=(.+)$", prop.read_text(errors="replace"), re.M)
        if m:
            ver = m.group(1).strip()
            ctx.addon_versions["nomount"] = ver
            log(f"NoMount version: {ver}")

    log("NoMount setup done ✅")
    return True


def _parse_droidspaces_guide(guide_path: Path) -> list[str]:
    if not guide_path.is_file():
        return []
    in_gki = False
    in_step2 = False
    in_block = False
    configs: list[str] = []
    for line in guide_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("## GKI kernels"):
            in_gki = True
            continue
        if in_gki and line.startswith("### Step 2"):
            in_step2 = True
            continue
        if in_step2 and line.startswith("### Step 3"):
            break
        if in_step2 and line.startswith("```makefile"):
            in_block = True
            continue
        if in_block and line.startswith("```"):
            break
        if in_block and re.match(r"^CONFIG_[A-Za-z0-9_]+=y$", line):
            configs.append(line.removesuffix("=y"))
    return configs


def _patch_change_lines(path: Path) -> list[str]:
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith(("+", "-")) and not line.startswith(("+++", "---")):
            out.append(line)
    return out


def _addon_droidspaces(ctx: BuildContext) -> bool:
    log("Enabling Droidspaces support...")
    configs = list(DROIDSPACES_BASE_CONFIGS)
    version = ""

    with tempfile.TemporaryDirectory() as tmp_str:
        upstream_dir = Path(tmp_str) / "upstream"
        try:
            tags_out = retry(
                3,
                lambda: git("ls-remote", "--tags", "--refs", "--sort=-v:refname", DROIDSPACES_REPO, timeout=60).stdout,
            )
            tag = ""
            for line in tags_out.splitlines():
                if "refs/tags/" in line:
                    tag = line.split("refs/tags/", 1)[1].strip()
                    break
            if tag and retry_rc(
                3,
                lambda: git_quiet("clone", "--depth", "1", "--branch", tag, "--filter=blob:none", "--sparse", DROIDSPACES_REPO, str(upstream_dir)),
            ):
                git("sparse-checkout", "set", "--no-cone", f"/{DROIDSPACES_GUIDE}", f"/{DROIDSPACES_KABI_DIR}/", cwd=upstream_dir)
                version = tag
                guide_cfgs = _parse_droidspaces_guide(upstream_dir / DROIDSPACES_GUIDE)
                if len(guide_cfgs) >= 10:
                    added: list[str] = []
                    for cfg in guide_cfgs:
                        if cfg in DROIDSPACES_BLOCKED_CONFIGS:
                            warn(f"Droidspaces {version}: guide lists {cfg}, blocked (breaks kABI) — skipping")
                        elif cfg not in configs:
                            configs.append(cfg)
                            added.append(cfg)
                    if added:
                        log(f"Droidspaces {version}: guide adds {len(added)} option(s) beyond the committed list: {' '.join(added)}")
                else:
                    warn(f"Droidspaces {version}: guide config list not found — using the committed list")

                for name in ctx.features.kabi_patches(ctx.kernel_version):
                    rel = DROIDSPACES_UPSTREAM_KABI_MAP.get(name)
                    if not rel:
                        continue
                    up_patch = upstream_dir / DROIDSPACES_KABI_DIR / rel
                    local_patch = ctx.root_dir / "kernel" / "patches" / "kabi" / f"{name}.patch"
                    if not up_patch.is_file():
                        warn(f"Droidspaces {version}: upstream kABI patch for {name} not found ({rel})")
                    elif local_patch.is_file() and _patch_change_lines(local_patch) != _patch_change_lines(up_patch):
                        warn(f"Droidspaces {version}: kABI patch {name} differs from upstream — review and boot-test before updating kernel/patches/kabi/{name}.patch")
            else:
                warn("Droidspaces: upstream fetch failed — using the committed list")
        except Exception:
            warn("Droidspaces: upstream fetch failed — using the committed list")

    content = ctx.defconfig_path.read_text(encoding="utf-8", errors="replace")
    lines = content.splitlines()
    existing_set = set(lines)
    missing = [f"{cfg}=y" for cfg in configs if f"{cfg}=y" not in existing_set]
    if missing:
        unset_set = {f"# {cfg} is not set" for cfg in configs}
        lines = [line for line in lines if line not in unset_set]
        lines.append("")
        lines.append("# Droidspaces — added by addon (missing from base defconfig)")
        lines.extend(missing)
        ctx.defconfig_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        log(f"Droidspaces: added {len(missing)} missing config(s): {' '.join(missing)}")
    else:
        log("Droidspaces: all required configs already present")

    for cfg in configs:
        ctx.expected_configs.add(f"{cfg}=y")

    log("Droidspaces configs enabled ✅")
    if version:
        ctx.addon_versions["droidspaces"] = version
        log(f"Droidspaces version: {version}")
    return True


def _clone_latest_tag(repo: str, dest: Path) -> str:
    if not retry_rc(3, lambda: git_quiet("clone", "--filter=blob:none", repo, str(dest))):
        return ""
    rev = git("rev-list", "--tags", "-n", "1", cwd=dest, check=False).stdout.strip()
    if not rev:
        return ""
    tag = git("describe", "--tags", rev, cwd=dest, check=False).stdout.strip()
    if not tag:
        return ""
    if git("checkout", "-q", f"tags/{tag}", cwd=dest, check=False).returncode != 0:
        return ""
    return tag


def _addon_rekernel(ctx: BuildContext) -> bool:
    log("Fetching Re:Kernel sources...")
    with tempfile.TemporaryDirectory() as tmp_str:
        work = Path(tmp_str)
        rk_dir = work / "ReKernel"
        rkx_dir = work / "ReKernel_X"

        rk_tag = _clone_latest_tag(REKERNEL_REPO, rk_dir)
        if not rk_tag:
            warn("Re:Kernel clone failed — skipping")
            return False
        rkx_tag = _clone_latest_tag(REKERNEL_X_REPO, rkx_dir)
        if not rkx_tag:
            warn("Re:Kernel-X clone failed — skipping")
            return False
        log(f"Re:Kernel {rk_tag} | Re:Kernel-X {rkx_tag}")

        drivers_dir = ctx.kernel_src / "drivers"
        rk_target = drivers_dir / "rekernel"
        rkx_target = drivers_dir / "rekernel_x"
        shutil.rmtree(rk_target, ignore_errors=True)
        shutil.rmtree(rkx_target, ignore_errors=True)

        log("Integrating Re:Kernel (built-in)...")
        shutil.copytree(rk_dir / "LKM-Source", rk_target)
        rk_mk = rk_target / "Makefile"
        rk_mk.write_text(
            rk_mk.read_text(encoding="utf-8", errors="replace").replace("obj-m := rekernel.o", "obj-$(CONFIG_REKERNEL) += rekernel.o"),
            encoding="utf-8",
        )

        drivers_mk = drivers_dir / "Makefile"
        mk_text = drivers_mk.read_text(encoding="utf-8", errors="replace")
        if "obj-$(CONFIG_REKERNEL) += rekernel/" not in mk_text:
            mk_text = mk_text.rstrip("\n") + "\nobj-$(CONFIG_REKERNEL) += rekernel/\n"

        drivers_kc = drivers_dir / "Kconfig"
        kc_text = drivers_kc.read_text(encoding="utf-8", errors="replace")
        if 'source "drivers/rekernel/Kconfig"' not in kc_text:
            kc_text = kc_text.replace("endmenu", 'source "drivers/rekernel/Kconfig"\nendmenu', 1)
            drivers_kc.write_text(kc_text, encoding="utf-8")

        log("Integrating Re:Kernel-X (built-in)...")
        shutil.copytree(rkx_dir / "LKM-Source", rkx_target)
        for src_file in [*rkx_target.glob("*.c"), *rkx_target.glob("*.h")]:
            text = src_file.read_text(encoding="utf-8", errors="replace")
            for old_sym, new_sym in REKERNEL_X_RENAMES:
                text = re.sub(rf"\b{old_sym}\b", new_sym, text)
            src_file.write_text(text, encoding="utf-8")

        rkx_mk = rkx_target / "Makefile"
        rkx_mk.write_text(
            rkx_mk.read_text(encoding="utf-8", errors="replace").replace("obj-m += rekernel_x.o", "obj-y += rekernel_x.o"),
            encoding="utf-8",
        )
        if "obj-y += rekernel_x/" not in mk_text:
            mk_text = mk_text.rstrip("\n") + "\nobj-y += rekernel_x/\n"
        drivers_mk.write_text(mk_text, encoding="utf-8")

    if (
        not (drivers_dir / "rekernel" / "Makefile").is_file()
        or "obj-$(CONFIG_REKERNEL) += rekernel.o" not in (drivers_dir / "rekernel" / "Makefile").read_text(errors="replace")
        or "obj-y += rekernel_x.o" not in (drivers_dir / "rekernel_x" / "Makefile").read_text(errors="replace")
        or 'source "drivers/rekernel/Kconfig"' not in (drivers_dir / "Kconfig").read_text(errors="replace")
    ):
        fail("Re:Kernel integration incomplete — build would silently lack Re:Kernel!")

    gki_defconfig_enable(ctx, "CONFIG_REKERNEL", "CONFIG_REKERNEL_NETWORK", "CONFIG_REKERNEL_LEGACY_NETLINK")
    rkx_ver = f"v{rkx_tag.removeprefix('v')}"
    ctx.addon_versions["rekernel"] = f"{rk_tag} + RKX {rkx_ver}"
    log("Re:Kernel integrated ✅")
    return True


def _addon_ntsync(ctx: BuildContext) -> bool:
    local_patch = ctx.root_dir / "kernel" / "patches" / "addons" / "ntsync" / ctx.kernel_version / "ntsync-mainline.patch"
    if local_patch.is_file():
        log(f"🪟 Applying NTSync mainline patch (local {ctx.kernel_version})...")
        apply_patch("NTSync", local_patch, ctx.kernel_src, fuzz=0)
    else:
        compat = f"ntsync_compat_{ctx.android_version}-{ctx.kernel_version}.patch"
        driver_src = ctx.kernel_src / "drivers" / "misc" / "ntsync.c"
        if driver_src.is_file() and "ntsync_perm_work" not in driver_src.read_text(errors="replace"):
            driver_src.unlink(missing_ok=True)
            (ctx.kernel_src / "include" / "uapi" / "linux" / "ntsync.h").unlink(missing_ok=True)
            log("NTSync: in-tree driver removed, replaced by the base patch")

        log(f"🪟 Applying NTSync patches (base + {compat})...")
        for patch_file in ("ntsync_base.patch", compat):
            apply_remote_patch(f"NTSync ({patch_file})", f"{NTSYNC_PATCHES_BASE}/{patch_file}", ctx.kernel_src)

    gki_defconfig_enable(ctx, "CONFIG_NTSYNC")
    log("NTSync driver integrated ✅")
    return True


def patch_mglru_vmscan(path: Path) -> None:
    content = path.read_text(encoding="utf-8", errors="replace")
    if MGLRU_MARKER in content:
        log("mglru_force_enable: already patched — skipping")
        return
    if MGLRU_CAPS_ANCHOR not in content:
        fail("mglru_force_enable: caps anchor not found in expected form")
    if MGLRU_STATE_ANCHOR not in content:
        fail("mglru_force_enable: lru_gen_change_state anchor not found in expected form")
    content = content.replace(MGLRU_CAPS_ANCHOR, MGLRU_CAPS_REPLACEMENT, 1)
    content = content.replace(MGLRU_STATE_ANCHOR, MGLRU_STATE_REPLACEMENT, 1)
    path.write_text(content, encoding="utf-8")
    log("mglru_force_enable: all caps forced, CORE state hardcoded ✅")


def _addon_mglru(ctx: BuildContext) -> bool:
    vmscan = ctx.kernel_src / "mm" / "vmscan.c"
    if not vmscan.is_file():
        warn("mm/vmscan.c not found, skipping mglru")
        return False
    text = vmscan.read_text(encoding="utf-8", errors="replace")
    if not re.search(r"^static ssize_t store_enabled\(struct kobject \*kobj,", text, re.M):
        warn("store_enabled() not found in this kernel's shape — MGLRU doesn't exist here or its shape changed, skipping")
        return False
    patch_mglru_vmscan(vmscan)
    log("mglru force-enable applied ✅")
    return True


def _addon_rkpvb(ctx: BuildContext) -> bool:
    log("🛡️ Integrating RKP Boot State Green (rkpvb)...")
    apply_remote_patch("RKPVB", RKPVB_PATCH_URL, ctx.kernel_src, fuzz=0)

    misc_dir = ctx.kernel_src / "drivers" / "misc"
    misc_mk = misc_dir / "Makefile"
    mk_text = misc_mk.read_text(encoding="utf-8", errors="replace")
    if "CONFIG_RKPVB" not in mk_text:
        misc_mk.write_text(mk_text.rstrip("\n") + "\nobj-$(CONFIG_RKPVB) += rkpvb/\n", encoding="utf-8")

    misc_kc = misc_dir / "Kconfig"
    kc_text = misc_kc.read_text(encoding="utf-8", errors="replace")
    if 'source "drivers/misc/rkpvb/Kconfig"' not in kc_text:
        lines = kc_text.splitlines()
        last_end = max((idx for idx, line in enumerate(lines) if line.strip() == "endmenu"), default=-1)
        if last_end == -1:
            fail("RKPVB: endmenu anchor not found in drivers/misc/Kconfig!")
        lines.insert(last_end, 'source "drivers/misc/rkpvb/Kconfig"')
        misc_kc.write_text("\n".join(lines) + "\n", encoding="utf-8")

    if (
        not (misc_dir / "rkpvb" / "rkpvb.c").is_file()
        or "CONFIG_RKPVB" not in misc_mk.read_text(errors="replace")
        or 'source "drivers/misc/rkpvb/Kconfig"' not in misc_kc.read_text(errors="replace")
    ):
        fail("RKPVB integration incomplete!")

    gki_defconfig_enable(ctx, "CONFIG_RKPVB")
    try:
        rel = github_api_json(f"https://api.github.com/repos/{RKPSCOPE_REPO}/releases/latest")
        tag = str(rel.get("tag_name", "")).strip()
        if tag:
            ctx.addon_versions["rkpvb"] = tag
            log(f"RkpScope latest release: {tag}")
    except Exception:
        warn("RKPVB: couldn't fetch RkpScope latest release tag — falling back to Enable badge")
    log("RKPVB driver integrated ✅")
    return True


ADDON_HANDLERS = {
    "nomount": _addon_nomount,
    "droidspaces": _addon_droidspaces,
    "rekernel": _addon_rekernel,
    "ntsync": _addon_ntsync,
    "mglru": _addon_mglru,
    "rkpvb": _addon_rkpvb,
}


def run_addons(ctx: BuildContext) -> None:
    if not ctx.addons_requested:
        return
    ordered = ctx.features.tokens("addons")
    requested_set = set(ctx.addons_requested)

    with group("⚡ Addons"):
        for addon in ordered:
            if addon not in requested_set:
                continue
            handler = ADDON_HANDLERS.get(addon)
            if handler is None:
                log(f"⚠️ Addon not found: {addon}")
                continue
            if ctx.features.device_disables("addons", addon):
                warn(f"Addon '{addon}' is disabled for this device — skipping (shows as N/A in the release caption).")
                ctx.skipped_addons.append(addon)
                continue
            if not ctx.features.supports_version("addons", addon, ctx.kernel_version):
                warn(f"Addon '{addon}' isn't backported for kernel {ctx.kernel_version} yet — skipping (shows as N/A, not Disable, in the release caption).")
                ctx.skipped_addons.append(addon)
                continue
            if handler(ctx):
                ctx.applied_addons.append(addon)
            else:
                ctx.skipped_addons.append(addon)

        for selected in ctx.addons_requested:
            if selected not in ordered:
                warn(f"Addon '{selected}' is not listed in kernel/features.json — ignored.")
