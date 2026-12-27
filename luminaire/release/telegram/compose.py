# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🧱 TELEGRAM — Staged Metadata & Post Composition
# ======================================================

from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path
from typing import Any

from luminaire.proc import fail, ok
from luminaire.registry import Features
from luminaire.release.telegram.format import (
    META_NAME,
    _chip,
    _code_block,
    _link_chip,
    _lookup_version,
    _variant_header,
    html_cell,
)

RICH_LIMIT = 32768

LTO_DISPLAY = {
    "NONE": "NoLTO",
    "THIN": "ThinLTO",
    "FULL": "FullLTO",
}

LTO_CHIP_STYLE = {
    "NONE": "danger",
    "THIN": "success",
    "FULL": "primary",
}

def variant_sort_key(key: str, order: list[str]) -> int:
    base = key.removesuffix("_SUSFS")
    try:
        return order.index(base)
    except ValueError:
        return len(order)


def load_metas(stage_dir: Path, features: Features | None = None) -> list[dict[str, Any]]:
    order = features.variant_order() if features is not None else []
    metas: list[dict[str, Any]] = []
    for path in sorted(stage_dir.rglob("*.zip")):
        if not path.is_file():
            continue
        with zipfile.ZipFile(path) as archive:
            if META_NAME not in archive.namelist():
                continue
            meta = json.loads(archive.read(META_NAME))
        meta["zip_path"] = str(path)
        meta["zip_name"] = path.name
        metas.append(meta)
    metas.sort(key=lambda m: (variant_sort_key(m["variant"], order), m["variant"]))
    return metas


def _susfs_versions(metas: list[dict[str, Any]]) -> list[str]:
    versions: list[str] = []
    for meta in metas:
        if meta["variant"].endswith("_SUSFS"):
            ver = meta.get("susfs_version", "")
            if ver not in versions:
                versions.append(ver)
    return versions


def build_shared_env(metas: list[dict[str, Any]], base_env: dict[str, str] | None = None) -> dict[str, str]:
    first = metas[0]
    susfs = _susfs_versions(metas)
    env = dict(base_env if base_env is not None else os.environ)
    env.update({
        "LINUX_VER": first.get("linux_ver", ""),
        "KERNEL_VERSION": first.get("kernel_version", ""),
        "KERNEL_BRANCH": first.get("kernel_branch", ""),
        "KERNEL_SOURCE_OWNER": first.get("kernel_source_owner", ""),
        "KERNEL_SOURCE_REPO": first.get("kernel_source_repo", ""),
        "COMPILER_STRING": first.get("compiler_string", ""),
        "LTO_MODE": first.get("lto_mode", ""),
        "ADDONS": first.get("addons", ""),
        "SKIPPED_ADDONS": first.get("skipped_addons", ""),
        "ADDON_VERSIONS": first.get("addon_versions", ""),
        "SUSFS_ACTIVE": "1" if susfs else "0",
        "SUSFS_VERSIONS": ",".join(v for v in susfs if v),
        "PATCH_VERSIONS": first.get("patch_versions", ""),
        "APPLIED_PATCHES": first.get("applied_patches", ""),
        "SKIPPED_PATCHES": first.get("skipped_patches", ""),
    })
    return env


def _source_repo_url(env: dict[str, str]) -> str:
    owner = env.get("KERNEL_SOURCE_OWNER", "").strip()
    repo = env.get("KERNEL_SOURCE_REPO", "").strip()
    return f"https://github.com/{owner}/{repo}" if (owner and repo) else ""


def _branch_url(env: dict[str, str]) -> str:
    base = _source_repo_url(env)
    branch = env.get("KERNEL_BRANCH", "").strip()
    return f"{base}/tree/{branch}" if (base and branch) else ""


def _kernel_label(env: dict[str, str]) -> str:
    repo = env.get("KERNEL_SOURCE_REPO", "").strip()
    parts = env.get("LINUX_VER", "").strip().split(".")
    sublevel = parts[2] if len(parts) > 2 and parts[2].isdigit() else ""
    if repo and sublevel:
        return f"{repo}.{sublevel}"
    return repo or "N/A"


def _build_info_table(env: dict[str, str]) -> str:
    lto_raw = env.get("LTO_MODE", "").strip()
    lto_display = LTO_DISPLAY.get(lto_raw, lto_raw or "N/A")
    rows = [
        ("Kernel", _link_chip(_kernel_label(env), _source_repo_url(env))),
        ("Branch", _link_chip(env.get("KERNEL_BRANCH", ""), _branch_url(env))),
        ("Toolchain", _chip(env.get("COMPILER_STRING", "").strip() or "N/A")),
        ("LTO", _chip(lto_display, LTO_CHIP_STYLE.get(lto_raw, ""))),
    ]
    body = "".join(f"<tr><td>{html_cell(k)}</td><td>{v}</td></tr>" for k, v in rows)
    return f"<table bordered>{body}</table>"


def _active_patch_rows(env: dict[str, str], features: Features) -> list[str]:
    applied = [t for t in env.get("APPLIED_PATCHES", "").split(",") if t]
    addon_tokens = [t for t in env.get("ADDONS", "").split(",") if t]
    skipped_addons = [t for t in env.get("SKIPPED_ADDONS", "").split(",") if t]
    rows: list[str] = []
    for token in features.patch_order():
        if token in applied:
            name = features.patch_display_name(token)
            ver = _lookup_version(env.get("PATCH_VERSIONS", ""), token)
            rows.append(f"{name} {ver}" if ver else name)
    for token in features.patch_listed_addons():
        if token in addon_tokens and token not in skipped_addons:
            name = features.addon_display_name(token)
            ver = _lookup_version(env.get("ADDON_VERSIONS", ""), token)
            rows.append(f"{name} {ver}" if ver else name)
    return rows


def _addon_table(env: dict[str, str], features: Features, links: dict[str, Any]) -> str:
    addon_tokens = [t for t in env.get("ADDONS", "").split(",") if t]
    skipped_addons = [t for t in env.get("SKIPPED_ADDONS", "").split(",") if t]
    mountless_set = set(features.mountless_tokens())
    engine_token = next((t for t in addon_tokens if t in mountless_set and t not in skipped_addons), "")
    engine_name = features.addon_display_name(engine_token) if engine_token else "None"
    engine_ver = _lookup_version(env.get("ADDON_VERSIONS", ""), engine_token) if engine_token else ""
    engine_label = f"{engine_name} {engine_ver}" if engine_ver else engine_name
    engine_url = links.get("mountless", {}).get(engine_name, "")
    engine_cell = _link_chip(engine_label, engine_url, style="primary") if engine_url else _chip(engine_label, "primary" if engine_name != "None" else "")

    if env.get("SUSFS_ACTIVE") != "1":
        susfs_cell = _chip("Disable", "danger")
    else:
        versions = [v for v in env.get("SUSFS_VERSIONS", "").split(",") if v]
        susfs_cell = " ".join(_chip(v, "primary") for v in versions) if versions else _chip("Enable", "success")

    def _toggle_row(token: str) -> tuple[str, str]:
        name = features.addon_display_name(token)
        if token in skipped_addons:
            status = _chip("N/A")
        elif token in addon_tokens:
            ver = _lookup_version(env.get("ADDON_VERSIONS", ""), token)
            url = links.get("addons", {}).get(token, "")
            if ver:
                status = _link_chip(ver, url, style="primary") if url else _chip(ver, "primary")
            elif url:
                status = _link_chip("Enable", url, style="primary")
            else:
                status = _chip("Enable", "success")
        else:
            status = _chip("Disable", "danger")
        return (name, status)

    patch_listed = set(features.patch_listed_addons())
    rows: list[tuple[str, str]] = [("SuSFS", susfs_cell)]
    mountless_emitted = False
    for token in features.tokens("addons"):
        if token in patch_listed:
            continue
        if token in mountless_set:
            if not mountless_emitted:
                rows.append(("Mountless Engine", engine_cell))
                mountless_emitted = True
            continue
        rows.append(_toggle_row(token))
    if not mountless_emitted:
        rows.append(("Mountless Engine", engine_cell))

    body = "".join(f"<tr><td>{html_cell(k)}</td><td>{v}</td></tr>" for k, v in rows)
    return f"<table bordered>{body}</table>"


def compose_markdown(
    env: dict[str, str],
    variants_block: str,
    features: Features,
    links: dict[str, Any],
) -> str:
    downloads = "\n".join([
        "<details>",
        '<summary><tg-button type="disabled" style="primary">Download</tg-button></summary>',
        "",
        variants_block,
        "</details>",
    ])
    patch_rows = _active_patch_rows(env, features)
    patch_block = _code_block("Luminaire Patches\n" + "\n".join(f"\u2022 {r}" for r in patch_rows)) if patch_rows else ""
    parts = [
        _build_info_table(env),
        patch_block,
        _addon_table(env, features, links),
        downloads,
    ]
    return "\n\n".join(p for p in parts if p) + "\n"


def build_post_payload(
    metas: list[dict[str, Any]],
    env: dict[str, str],
    features: Features,
    links: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    blocks_list: list[str] = []
    for idx, meta in enumerate(metas, 1):
        base = meta["variant"].removesuffix("_SUSFS")
        title = " ".join(p for p in (features.variant_display_name(base), meta.get("variant_version", "")) if p)
        url = links.get("variants", {}).get(base, "")
        blocks_list.append("\n".join([_variant_header(title, url), "", f"![](tg://document?id=zip{idx})", ""]))
    variants_block = "\n".join(blocks_list)

    markdown = compose_markdown(env, variants_block, features, links)
    if len(markdown) > RICH_LIMIT:
        fail(f"post_card: {len(markdown)} chars exceeds {RICH_LIMIT}")

    media = [
        {"id": f"zip{i}", "media": {"type": "document", "media": f"attach://zip_{i}"}}
        for i in range(1, len(metas) + 1)
    ]
    specs = [f"zip_{i}=@{meta['zip_path']};filename={meta['zip_name']}" for i, meta in enumerate(metas, 1)]

    ok(f"post_card: {len(metas)} variant(s), {len(markdown)} chars (limit {RICH_LIMIT})")
    return {"markdown": markdown, "media": media}, specs

