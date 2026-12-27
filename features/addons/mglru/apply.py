# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

import re
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.patch import apply_patch, replace_anchors
from luminaire.proc import ok, skip, warn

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


def patch_mglru_vmscan(path: Path) -> None:
    edits = (
        (MGLRU_CAPS_ANCHOR, MGLRU_CAPS_REPLACEMENT, "caps"),
        (MGLRU_STATE_ANCHOR, MGLRU_STATE_REPLACEMENT, "lru_gen_change_state"),
    )
    if not replace_anchors(path, "mglru_force_enable", edits, marker=MGLRU_MARKER, count=1):
        skip("mglru: already patched")
        return
    ok("mglru: force-enable applied (CORE hardcoded)")


def apply(ctx: BuildContext, feature_dir: Path) -> bool:
    vmscan = ctx.kernel_src / "mm" / "vmscan.c"
    if not vmscan.is_file():
        warn("mm/vmscan.c not found, skipping mglru")
        return False
    text = vmscan.read_text(encoding="utf-8", errors="replace")
    if not re.search(r"^static ssize_t (?:store_enabled|enabled_store)\(struct kobject \*kobj,", text, re.M):
        warn("store_enabled()/enabled_store() not found in this kernel's shape — MGLRU doesn't exist here or its shape changed, skipping")
        return False
    for backport in sorted((feature_dir / "patches" / ctx.kernel_version).glob("*.patch")):
        apply_patch("MGLRU", backport, ctx.kernel_src, fuzz=0)
    patch_mglru_vmscan(vmscan)
    return True
