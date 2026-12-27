# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.patch import gki_defconfig_enable, kconfig_add_source
from luminaire.net import git_remote
from luminaire.proc import fail, git, log, ok, warn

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


def _clone_latest_tag(repo: str, dest: Path) -> str:
    if git_remote("clone", "--filter=blob:none", repo, str(dest)).returncode != 0:
        return ""
    tags_out = git("tag", "-l", "--sort=-v:refname", cwd=dest, check=False).stdout.splitlines()
    tag = next((t.strip() for t in tags_out if t.strip()), "")
    if not tag:
        return ""
    if git("checkout", "-q", f"tags/{tag}", cwd=dest, check=False).returncode != 0:
        return ""
    return tag


def apply(ctx: BuildContext, _feature_dir: Path) -> bool:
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
        kconfig_add_source(drivers_kc, "drivers/rekernel/Kconfig", "Re:Kernel")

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
    ok(f"Re:Kernel: integrated ({rk_tag} + RKX {rkx_ver})")
    return True
