# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

import re
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.kernel.runner import extract_patch_version
from luminaire.patch import apply_patch, gki_defconfig_enable, resolve_versioned_patch
from luminaire.proc import log


def apply(ctx: BuildContext, feature_dir: Path) -> None:
    patch = resolve_versioned_patch(feature_dir / "patches", ctx.kernel_version, "kcompressd-v*.patch")
    log("⚙️ Applying Kcompressd patch...")
    apply_patch("kcompressd", patch, ctx.kernel_src, fuzz=0)
    mm_kconfig = ctx.kernel_src / "mm" / "Kconfig"
    if mm_kconfig.is_file() and re.search(r"^config KCOMPRESSD\b", mm_kconfig.read_text(errors="replace"), re.M):
        gki_defconfig_enable(ctx, "CONFIG_KCOMPRESSD", "CONFIG_CRYPTO_LZ4HC")
    ctx.patch_versions["kcompressd"] = extract_patch_version(patch, "kcompressd")
    log("Kcompressd integrated ✅")
