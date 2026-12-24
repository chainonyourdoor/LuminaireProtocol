# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

import os
import re
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.patch import apply_patch, apply_remote_patch, gki_defconfig_enable
from luminaire.proc import fail, http_fetch_text, log, run_split, warn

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


def _inject_enforcer(tcp_cong_c: Path, algorithm: str, kconfig: str) -> None:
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


def apply(ctx: BuildContext, feature_dir: Path) -> None:
    base = feature_dir / "patches" / ctx.kernel_version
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

    _inject_enforcer(ctx.kernel_src / "net" / "ipv4" / "tcp_cong.c", algorithm, kconfig)
    log("BBRv3 patch applied, default-congestion enforcer injected ✅")
