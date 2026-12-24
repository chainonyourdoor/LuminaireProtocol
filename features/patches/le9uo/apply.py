# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

import re
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.kernel.runner import extract_patch_version
from luminaire.patch import apply_patch, resolve_versioned_patch
from luminaire.proc import log


def apply(ctx: BuildContext, feature_dir: Path) -> None:
    patch = resolve_versioned_patch(feature_dir / "patches", ctx.kernel_version, "le9uo-v*.patch")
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

    ctx.patch_versions["le9uo"] = extract_patch_version(patch, "le9uo")
    log("le9uo Working Set Protection integrated ✅")
