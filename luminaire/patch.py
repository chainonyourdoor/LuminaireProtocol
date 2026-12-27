# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🩹 PATCH — Patch Applier, Defconfig & Upstream Setup
# ======================================================

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Sequence

from luminaire.context import BuildContext
from luminaire.net import download_file, retry_rc
from luminaire.proc import fail, log, ok, run, run_split, skip, warn


def patch_is_applied(patch_file: Path, target_dir: Path, extra_args: tuple[str, ...] = ()) -> bool:
    proc = run_split(
        ["patch", "-p1", *extra_args, "--dry-run", "--reverse", "-d", str(target_dir)],
        input_text=patch_file.read_text(encoding="utf-8", errors="replace"),
    )
    return proc.returncode == 0


def apply_patch(
    label: str,
    patch_file: Path,
    target_dir: Path,
    *,
    fuzz: int | None = None,
) -> None:
    if not patch_file.is_file():
        fail(f"{label}: patch file not found: {patch_file}")

    extra: tuple[str, ...] = (f"--fuzz={fuzz}",) if fuzz is not None else ()
    if patch_is_applied(patch_file, target_dir, extra):
        skip(f"{label}: already applied")
        return

    patch_text = patch_file.read_text(encoding="utf-8", errors="replace")
    dry = run_split(
        ["patch", "-p1", *extra, "--no-backup-if-mismatch", "--forward", "--dry-run", "-d", str(target_dir)],
        input_text=patch_text,
    )
    if dry.returncode != 0:
        combined = (dry.stdout + dry.stderr).splitlines()
        for line in combined[-40:]:
            print(line, flush=True)
        fail(f"{label}: patch does not apply cleanly — conflict or unsupported source!")

    applied = run_split(
        ["patch", "-p1", *extra, "--no-backup-if-mismatch", "--forward", "-d", str(target_dir)],
        input_text=patch_text,
    )
    output = applied.stdout + applied.stderr
    if applied.returncode != 0:
        print(output, flush=True)
        fail(f"{label}: patch apply failed!")
    suffix = " (with fuzz)" if "with fuzz" in output else ""
    ok(f"{label}: applied {patch_file.name}{suffix}")


def apply_remote_patch(
    label: str,
    url: str,
    target_dir: Path,
    *,
    fuzz: int | None = None,
) -> None:
    with tempfile.NamedTemporaryFile(suffix=".patch", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        download_file(url, tmp_path)
        apply_patch(label, tmp_path, target_dir, fuzz=fuzz)
    finally:
        tmp_path.unlink(missing_ok=True)


def read_snippet(feature_dir: Path, name: str) -> str:
    return (feature_dir / "snippets" / name).read_text(encoding="utf-8").removesuffix("\n")


def replace_anchors(
    path: Path,
    owner: str,
    edits: Sequence[tuple[str, str, str]],
    *,
    marker: str = "",
    count: int = -1,
) -> bool:
    content = path.read_text(encoding="utf-8", errors="replace")
    if marker and marker in content:
        return False
    for old, _, label in edits:
        if old not in content:
            fail(f"{owner}: {label} anchor not found in {path.name}!")
    for old, new, _ in edits:
        content = content.replace(old, new, count)
    path.write_text(content, encoding="utf-8")
    return True


def scan_patch_rejects(kernel_src: Path) -> None:
    rejects: list[Path] = []
    for root, dirs, files in os.walk(kernel_src):
        if ".git" in dirs:
            dirs.remove(".git")
        for name in files:
            if name.endswith(".rej"):
                rejects.append(Path(root) / name)
    if rejects:
        for rej in rejects:
            print(rej, flush=True)
        fail("Rejected patch hunks left in the kernel tree!")
    ok("No rejected patch hunks")


def resolve_versioned_patch(
    base_dir: Path,
    kernel_version: str,
    pattern: str,
    fallback: Path | None = None,
) -> Path:
    for sub in (kernel_version, "common"):
        candidate_dir = base_dir / sub
        if candidate_dir.is_dir():
            matches = sorted(candidate_dir.glob(pattern))
            if matches:
                return matches[-1]
    if fallback is not None:
        return fallback
    return base_dir / kernel_version / pattern


def kconfig_add_source(kconfig: Path, source_rel: str, label: str = "Kconfig") -> None:
    entry = f'source "{source_rel}"'
    text = kconfig.read_text(encoding="utf-8", errors="replace")
    if entry in text:
        return
    lines = text.splitlines()
    last_end = max((idx for idx, line in enumerate(lines) if line.strip() == "endmenu"), default=-1)
    if last_end == -1:
        fail(f"{label}: endmenu anchor not found in {kconfig}!")
    lines.insert(last_end, entry)
    kconfig.write_text("\n".join(lines) + "\n", encoding="utf-8")


def gki_defconfig_enable(ctx: BuildContext, *options: str) -> None:
    defconfig = ctx.defconfig_path
    content = defconfig.read_text(encoding="utf-8", errors="replace") if defconfig.is_file() else ""
    lines = content.splitlines()
    existing = set(lines)
    added: list[str] = []
    for option in options:
        entry = f"{option}=y"
        ctx.expected_configs.add(entry)
        if entry not in existing:
            added.append(entry)
            existing.add(entry)
    if added:
        with open(defconfig, "a", encoding="utf-8") as fh:
            if content and not content.endswith("\n"):
                fh.write("\n")
            for entry in added:
                fh.write(f"{entry}\n")


def run_upstream_setup(label: str, url: str, cwd: Path, ref: str = "", *, required: bool = True) -> bool:
    timeout = int(os.environ.get("UPSTREAM_SETUP_TIMEOUT", "120"))
    with tempfile.NamedTemporaryFile(suffix=".sh", delete=False) as tmp:
        script_path = Path(tmp.name)
    try:
        try:
            download_file(url, script_path)
        except Exception:
            warn(f"{label}: failed to download setup.sh")
            if required:
                fail(f"{label}: setup.sh failed!")
            return False

        text = script_path.read_text(encoding="utf-8", errors="replace")
        if not re.search(r"^#!", text, re.M):
            warn(f"{label}: setup.sh looks invalid (no shebang)")
            if required:
                fail(f"{label}: setup.sh failed!")
            return False

        if ref:
            log(f"Pinning {label} to {ref}")

        cmd = ["bash", str(script_path)]
        if ref:
            cmd.append(ref)

        def _exec() -> int:
            try:
                proc = run(cmd, cwd=cwd, check=False, timeout=timeout)
                return proc.returncode
            except subprocess.TimeoutExpired:
                warn(f"{label}: setup.sh timed out after {timeout}s")
                return 124

        if not retry_rc(_exec):
            if required:
                fail(f"{label}: setup.sh failed!")
            return False
        return True
    finally:
        script_path.unlink(missing_ok=True)
