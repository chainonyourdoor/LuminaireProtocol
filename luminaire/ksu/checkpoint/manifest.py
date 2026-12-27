# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 📒 CHECKPOINT — Pin Manifest
# ======================================================

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from luminaire.proc import fail, log, warn


def _load_manifest(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _save_manifest(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _resolve_component(manifest: dict[str, Any], key: str, prefix: str, latest: str, run_mode: str) -> tuple[str, bool]:
    entry = manifest.get(key, {})
    pinned = entry.get("pin", "")
    skip_list = list(entry.get("skip", []))

    if run_mode.upper() == "RELEASE":
        if not pinned:
            fail(f"scout: RUN_MODE=Release but no {key} pin exists yet — run a Build first.")
        log(f"{prefix}: Release mode — pinned to {pinned[:12]} (no mirror check)")
        return pinned, False

    if not latest:
        log(f"{prefix}: no candidate available — using pin {pinned[:12]}")
        return pinned, False

    if latest == pinned:
        log(f"{prefix}: up to date at {pinned[:12]}")
        return pinned, False

    if latest in skip_list:
        if pinned:
            warn(f"{prefix}: latest {latest[:12]} is on the skip list — keeping pin {pinned[:12]}")
            return pinned, False
        warn(f"{prefix}: latest {latest[:12]} is on the skip list and no pin exists — retrying it as a last-resort candidate to break the deadlock")
        return latest, True

    log(f"{prefix}: new candidate {latest[:12]} (pin: {pinned or 'none'}) — will verify this build")
    return latest, True
