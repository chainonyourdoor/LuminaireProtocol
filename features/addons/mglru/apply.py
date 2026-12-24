# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

import re
from pathlib import Path

from luminaire.context import BuildContext
from luminaire.proc import fail, log, warn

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


def apply(ctx: BuildContext, _feature_dir: Path) -> bool:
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
