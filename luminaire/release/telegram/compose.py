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
    _button_row,
    _chip,
    _code_block,
    _link_chip,
    _lookup_version,
    _variant_header,
    html_cell,
    html_escape_attr,
)

RICH_LIMIT = 32768

FRAGMENT_FEATURES: dict[str, list[Any]] = {
    "Filesystem": [
        "Mountify / OverlayFS",
        "F2FS Extended Attributes",
        "POSIX ACL",
    ],
    "Memory": [
        "ZRAM (LZ4 compression)",
        "Memory Tracking",
        "Writeback Support",
    ],
    "CPU & Scheduler": [
        "Ondemand Governor (included)",
        "Frame Warning Disabled",
        "I/O Scheduler (MQ-Deadline, Kyber)",
    ],
    "Network": [
        ("TCP Congestion Control", ["BBR", "BIC", "Vegas", "CUBIC", "Westwood", "HTCP"]),
        ("Network Schedulers", ["FQ", "FQ_CoDel", "CAKE", "PIE", "FQ-PIE"]),
        "IP Set",
        "IPv6 NAT",
        "TTL Target (Netfilter)",
    ],
    "Debug": [
        "Full Kallsyms",
        "Stock BTF & UBSAN",
    ],
}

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

BUG_REPORT_NOTE = (
    "If you encounter any issues or unexpected behavior, please report them "
    'through the <tg-button type="url" style="primary" url="{group_url}">Luminaire Lab</tg-button> discussion group.'
)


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


def _addon_table(env: dict[str, str], features: Features, links: dict[str, Any], *, link_engine: bool = False) -> str:
    addon_tokens = [t for t in env.get("ADDONS", "").split(",") if t]
    skipped_addons = [t for t in env.get("SKIPPED_ADDONS", "").split(",") if t]
    mountless_set = set(features.mountless_tokens())
    engine_token = next((t for t in addon_tokens if t in mountless_set and t not in skipped_addons), "")
    engine_name = features.addon_display_name(engine_token) if engine_token else "None"
    engine_ver = _lookup_version(env.get("ADDON_VERSIONS", ""), engine_token) if engine_token else ""
    engine_label = f"{engine_name} {engine_ver}" if engine_ver else engine_name
    engine_url = links.get("mountless", {}).get(engine_name, "") if link_engine else ""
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
            url = links.get("addons", {}).get(token, "") if link_engine else ""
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
    *,
    banner_ids: list[str] | tuple[str, ...] = (),
) -> str:
    linux_ver = env.get("LINUX_VER", "N/A")
    kernel_ver = env.get("KERNEL_VERSION", "")
    android_ver = features.resolve_android_number(kernel_ver)
    major_minor = ".".join(linux_ver.split(".")[:2]) + ".x"
    group_url = f"https://t.me/{env.get('TELEGRAM_GROUP', 'LuminaireLab')}"
    support_url = "https://sociabuzz.com/chainonyourdoor"
    artifact_url = "https://t.me/LuminaireCI"
    build_mode = env.get("RUN_MODE", "").strip().upper() == "BUILD"

    downloads = "\n".join([
        "<details>",
        '<summary><tg-button type="disabled" style="primary">Download</tg-button></summary>',
        "",
        variants_block,
        "</details>",
    ])

    parts: list[str] = []
    if build_mode:
        patch_rows = _active_patch_rows(env, features)
        patch_block = _code_block("Luminaire Patches\n" + "\n".join(f"\u2022 {r}" for r in patch_rows)) if patch_rows else ""
        parts.extend([
            _build_info_table(env),
            patch_block,
            _addon_table(env, features, links, link_engine=True),
            downloads,
        ])
    else:
        if banner_ids:
            slides = "\n".join(f'<img src="tg://photo?id={bid}" tg-spoiler/>' for bid in banner_ids)
            parts.append(f"<tg-slideshow>\n{slides}\n</tg-slideshow>")
        parts.append(f"# Luminaire Protocol | {linux_ver}")
        parts.append(f"> GKI Kernel | Android {android_ver} | Linux {major_minor}")

        feat_lines = [
            "<details>",
            '<summary><tg-button type="disabled" style="primary">What\'s Inside?</tg-button></summary>',
            "",
            '<tg-button-row><tg-button type="disabled">Core Features</tg-button></tg-button-row>',
            "",
        ]
        for category, items in FRAGMENT_FEATURES.items():
            feat_lines.extend(["<details>", f"<summary>{category}</summary>", ""])
            for item in items:
                if isinstance(item, tuple):
                    feat_lines.append(f"- {item[0]}: {', '.join(item[1])}")
                else:
                    feat_lines.append(f"- {item}")
            feat_lines.append("</details>")

        patch_rows = _active_patch_rows(env, features) or ["None active this build"]
        patch_body = "".join(f"<tr><td>{html_cell(r)}</td></tr>" for r in patch_rows)
        feat_lines.extend([
            "<details>",
            "<summary>Luminaire Patches</summary>",
            "",
            f"<table bordered>{patch_body}</table>",
            "</details>",
            "</details>",
        ])
        parts.append("\n".join(feat_lines))
        parts.append(_build_info_table(env))
        parts.append(_addon_table(env, features, links, link_engine=True))
        parts.append(downloads)

    if not build_mode:
        parts.append(_button_row([
            ("Support", support_url, "primary"),
            ("Luminaire Artifact", artifact_url, "primary"),
        ]))
        parts.append("> " + BUG_REPORT_NOTE.format(group_url=html_escape_attr(group_url)))
        parts.append("\\#GKI \\#Kernel \\#Luminaire")

    return "\n\n".join(p for p in parts if p) + "\n"


def build_post_payload(
    metas: list[dict[str, Any]],
    env: dict[str, str],
    features: Features,
    links: dict[str, Any],
    banners: list[Path],
) -> tuple[dict[str, Any], list[str]]:
    blocks_list: list[str] = []
    for idx, meta in enumerate(metas, 1):
        base = meta["variant"].removesuffix("_SUSFS")
        title = " ".join(p for p in (features.variant_display_name(base), meta.get("variant_version", "")) if p)
        url = links.get("variants", {}).get(base, "")
        blocks_list.append("\n".join([_variant_header(title, url), "", f"![](tg://document?id=zip{idx})", ""]))
    variants_block = "\n".join(blocks_list)

    banner_ids = [f"banner{i}" for i in range(1, len(banners) + 1)]
    markdown = compose_markdown(env, variants_block, features, links, banner_ids=banner_ids)
    if len(markdown) > RICH_LIMIT:
        fail(f"post_card: {len(markdown)} chars exceeds {RICH_LIMIT}")

    media = [
        {"id": f"banner{i}", "media": {"type": "photo", "media": f"attach://banner_file{i}"}}
        for i in range(1, len(banners) + 1)
    ]
    for i in range(1, len(metas) + 1):
        media.append({"id": f"zip{i}", "media": {"type": "document", "media": f"attach://zip_{i}"}})

    specs = [f"banner_file{i}=@{path}" for i, path in enumerate(banners, 1)]
    for i, meta in enumerate(metas, 1):
        specs.append(f"zip_{i}=@{meta['zip_path']};filename={meta['zip_name']}")

    ok(f"post_card: {len(metas)} variant(s), banners={len(banners)}, {len(markdown)} chars (limit {RICH_LIMIT})")
    return {"markdown": markdown, "media": media}, specs


def assert_all_variants_staged(metas: list[dict[str, Any]], expected_matrix_json: str) -> None:
    if not expected_matrix_json.strip():
        return
    expected = json.loads(expected_matrix_json)
    have = {m["variant"] for m in metas}
    missing = []
    for item in expected.get("include", []):
        var = item["kernel_variant"]
        key = f"{var}_SUSFS" if (item.get("susfs") is True and var != "VANILLA") else var
        if key not in have:
            missing.append(key)
    if missing:
        fail(
            f"Aborting channel post: variant(s) selected but not staged — {', '.join(missing)}. "
            "Check the build job for that variant before re-running."
        )
