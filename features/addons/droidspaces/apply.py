# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

import re
import tempfile
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.proc import git, git_quiet, log, retry, retry_rc, warn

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


def _parse_guide(guide_path: Path) -> list[str]:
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


def apply(ctx: BuildContext, _feature_dir: Path) -> bool:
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
                guide_cfgs = _parse_guide(upstream_dir / DROIDSPACES_GUIDE)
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
                    local_patch = ctx.root_dir / "kernel" / "kabi" / f"{name}.patch"
                    if not up_patch.is_file():
                        warn(f"Droidspaces {version}: upstream kABI patch for {name} not found ({rel})")
                    elif local_patch.is_file() and _patch_change_lines(local_patch) != _patch_change_lines(up_patch):
                        warn(f"Droidspaces {version}: kABI patch {name} differs from upstream — review and boot-test before updating kernel/kabi/{name}.patch")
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
