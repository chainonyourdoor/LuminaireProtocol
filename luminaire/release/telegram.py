# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 📨 RELEASE — Telegram Staging, Rich Message & Sender
# ======================================================

from __future__ import annotations

import json
import os
import random
import shutil
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

from luminaire.context import BuildContext, variant_display_name
from luminaire.features import KERNEL_SOURCE_OWNER, Features, kernel_source_repo
from luminaire.proc import fail, github_summary, log, run_split, warn

RICH_LIMIT = 32768
META_NAME = "luminaire.json"
BANNER_PATTERNS = ("*.png", "*.jpg", "*.jpeg")

VARIANT_ORDER = ["KSU", "KOWSU", "KSUNEXT", "SUKISU", "BAKASU", "FINASU", "MIDORISU", "VANILLA"]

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
        ("TCP Congestion Control", ["BBR", "BIC", "CUBIC", "Westwood", "HTCP"]),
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


def html_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def html_escape_attr(text: str) -> str:
    return html_escape(text).replace('"', "&quot;")


def html_cell(text: str) -> str:
    return html_escape(str(text)).replace("\n", " ").strip()


def _format_kv_pairs(mapping: dict[str, str]) -> str:
    return ",".join(f"{k}={v}" for k, v in mapping.items() if v)


def _lookup_version(raw: str, token: str) -> str:
    for pair in raw.split(","):
        name, _, version = pair.partition("=")
        if name == token:
            return version.strip()
    return ""


def stage_post(ctx: BuildContext) -> None:
    if ctx.dry_run:
        log("Skipping post staging: Dry Run mode (pipeline test only)")
        return
    if ctx.zip_path is None or not ctx.zip_path.is_file():
        warn(f"Skipping post staging: ZIP_PATH not set or file missing (ZIP_PATH='{ctx.zip_path}')")
        return

    stage_dir = Path(os.environ.get("GITHUB_WORKSPACE", str(ctx.root_dir))) / "post-stage"
    stage_dir.mkdir(parents=True, exist_ok=True)
    staged_zip = stage_dir / ctx.zip_name
    shutil.copy2(ctx.zip_path, staged_zip)

    meta = {
        "variant": ctx.variant_key,
        "variant_version": ctx.variant_version_display,
        "susfs_version": ctx.susfs_version_tag() if ctx.susfs_active else "",
        "linux_ver": f"{ctx.kernel_version}.{ctx.sublevel}",
        "kernel_version": ctx.kernel_version,
        "kernel_branch": ctx.kernel_branch,
        "kernel_source_owner": KERNEL_SOURCE_OWNER,
        "kernel_source_repo": kernel_source_repo(ctx.kernel_version),
        "compiler_string": ctx.compiler_string,
        "lto_mode": ctx.lto_mode,
        "addons": ",".join(ctx.addons_requested),
        "skipped_addons": ",".join(ctx.skipped_addons),
        "addon_versions": _format_kv_pairs(ctx.addon_versions),
        "patch_versions": _format_kv_pairs(ctx.patch_versions),
        "applied_patches": ",".join(ctx.applied_patches),
        "skipped_patches": ",".join(ctx.skipped_patches),
    }

    with zipfile.ZipFile(staged_zip, "a", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(META_NAME, json.dumps(meta, indent=2) + "\n")

    log(f"Post stage ready: {ctx.zip_name} ({ctx.variant_key}) ✅")


def _load_links(root_dir: Path) -> dict[str, Any]:
    path = root_dir / "release" / "telegram" / "links.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}


def variant_sort_key(key: str) -> int:
    base = key.removesuffix("_SUSFS")
    try:
        return VARIANT_ORDER.index(base)
    except ValueError:
        return len(VARIANT_ORDER)


def load_metas(stage_dir: Path) -> list[dict[str, Any]]:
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
    metas.sort(key=lambda m: (variant_sort_key(m["variant"]), m["variant"]))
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


def _chip(text: str, style: str = "") -> str:
    style_attr = f' style="{style}"' if style else ""
    return f'<tg-button type="disabled"{style_attr}>{html_cell(text)}</tg-button>'


def _link_chip(text: str, url: str, style: str = "") -> str:
    text = text.strip()
    if not (text and url):
        return _chip(text or "N/A", style)
    style_attr = f' style="{style}"' if style else ""
    return f'<tg-button type="url"{style_attr} url="{html_escape_attr(url)}">{html_cell(text)}</tg-button>'


def _variant_header(title: str, url: str = "") -> str:
    button = _link_chip(title, url, style="primary") if url else _chip(title, style="primary")
    return f"<table bordered><tr><th>{button}</th></tr></table>"


def _button_row(buttons: list[tuple[str, str, str]]) -> str:
    live = [(t, u, s) for t, u, s in buttons if u]
    if not live:
        return ""
    out = ["<tg-button-row>"]
    for text, url, style in live:
        out.append(f"  {_link_chip(text, url, style=style)}")
    out.append("</tg-button-row>")
    return "\n".join(out)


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


def _code_block(content: str) -> str:
    fence = "```"
    while fence in content:
        fence += "`"
    return f"{fence}\n{content}\n{fence}"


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

    toggle_order = features.toggle_addon_order()
    rows = [("SuSFS", susfs_cell)]
    if "rkpvb" in toggle_order:
        rows.append(_toggle_row("rkpvb"))
    rows.append(("Mountless Engine", engine_cell))
    for token in toggle_order:
        if token == "rkpvb":
            continue
        rows.append(_toggle_row(token))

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

    raw_cl = env.get("CHANGELOG", "").strip()
    if raw_cl:
        entries = [e.strip() for e in raw_cl.split(";") if e.strip()]
        if entries:
            parts.append(_code_block("\n".join(f"\u2022 {e}" for e in entries)))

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
        title = " ".join(p for p in (variant_display_name(base), meta.get("variant_version", "")) if p)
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

    log(f"post_card: {len(metas)} variant(s), banners={len(banners)}, {len(markdown)} chars (limit {RICH_LIMIT}) ✅")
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


def _telegram_api_call(
    api_base: str,
    bot_token: str,
    method: str,
    label: str,
    form_args: list[str],
    *,
    timeout: int = 900,
    max_retries: int = 3,
) -> dict[str, Any]:
    with tempfile.NamedTemporaryFile(delete=False) as tmp:
        resp_path = Path(tmp.name)
    try:
        for attempt in range(1, max_retries + 1):
            proc = run_split([
                "curl", "-s", "-o", str(resp_path), "-w", "%{http_code}",
                "--max-time", str(timeout), "--retry", "0",
                "-X", "POST", f"{api_base}/bot{bot_token}/{method}",
                *form_args,
            ])
            http_code = proc.stdout.strip() if proc.returncode == 0 else "000"
            body = resp_path.read_text(encoding="utf-8", errors="replace") if resp_path.is_file() else ""
            parsed: dict[str, Any] = {}
            try:
                parsed = json.loads(body) if body.strip() else {}
            except ValueError:
                pass

            if http_code == "200" and parsed.get("ok") is True:
                return parsed

            if http_code not in ("000", "429", "500", "502", "503", "504"):
                fail(f"{label} FAILED: HTTP {http_code} (non-retryable). Response: {body}")

            warn(f"{label} failed: HTTP {http_code} — will retry. {proc.stderr.strip()}")
            if attempt < max_retries:
                retry_after = parsed.get("parameters", {}).get("retry_after")
                sleep_secs = int(retry_after) if isinstance(retry_after, (int, float)) and retry_after > 0 else (2 ** attempt)
                log(f"⏳ Retrying in {sleep_secs}s...")
                time.sleep(sleep_secs)

        fail(f"{label} failed after {max_retries} attempts")
    finally:
        resp_path.unlink(missing_ok=True)
    return {}


def _find_banners(root_dir: Path) -> list[Path]:
    banner_dir = root_dir / "release" / "telegram" / "banner"
    banners = sorted({p for pat in BANNER_PATTERNS for p in banner_dir.glob(pat)})
    if not banners:
        fail(f"post_card: banner requested but no {BANNER_PATTERNS} found in {banner_dir}")
    random.shuffle(banners)
    return banners


def run_post(root_dir: Path) -> None:
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not bot_token:
        warn("Skipping post: TELEGRAM_BOT_TOKEN not set")
        return

    stage_dir = Path(os.environ.get("STAGE_DIR", "/tmp/post-stage"))
    if not stage_dir.is_dir():
        warn(f"Skipping post: no staged variants in {stage_dir}")
        return
    metas = load_metas(stage_dir)
    if not metas:
        warn(f"Skipping post: no staged variants in {stage_dir}")
        return

    run_mode = os.environ.get("RUN_MODE", "").strip().upper()
    if run_mode not in ("BUILD", "RELEASE"):
        fail(f"Telegram: unknown RUN_MODE '{run_mode}' — expected Build or Release")

    features = Features.load(root_dir)
    links = _load_links(root_dir)
    delivery = os.environ.get("DELIVERY_TARGET", "Community").strip()
    api_base = os.environ.get("TELEGRAM_API_BASE", "https://api.telegram.org").rstrip("/")
    upload_timeout = int(os.environ.get("TELEGRAM_UPLOAD_TIMEOUT", "900"))
    max_retries = int(os.environ.get("TELEGRAM_MAX_RETRIES", "3"))

    thread_id = ""
    if delivery == "Private":
        chat_id = os.environ.get("TELEGRAM_PERSONAL_CHAT_ID", "").strip()
        if not chat_id:
            fail("DELIVERY_TARGET=Private but TELEGRAM_PERSONAL_CHAT_ID not set")
        with_banner = run_mode == "RELEASE"
        label = "Private post"
    elif run_mode == "RELEASE":
        chat_id = os.environ.get("TELEGRAM_CHANNEL_ID", "").strip()
        if not chat_id:
            fail("TELEGRAM_CHANNEL_ID not set")
        assert_all_variants_staged(metas, os.environ.get("EXPECTED_MATRIX_JSON", ""))
        with_banner = True
        label = "Channel post"
    else:
        kernel_version = os.environ.get("KERNEL_VERSION", "").strip()
        chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        thread_id = features.telegram_thread(kernel_version)
        if not chat_id:
            fail("TELEGRAM_CHAT_ID not set")
        if not thread_id:
            fail(f"No thread id configured for KERNEL_VERSION={kernel_version}")
        with_banner = False
        label = "Group post"

    banners = _find_banners(root_dir) if with_banner else []
    env = build_shared_env(metas)
    env.setdefault("TELEGRAM_GROUP", "LuminaireLab")
    payload, specs = build_post_payload(metas, env, features, links, banners)

    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8") as tmp:
        json.dump(payload, tmp, ensure_ascii=False)
        payload_path = Path(tmp.name)

    try:
        form_args = ["-F", f"chat_id={chat_id}", "-F", f"rich_message=<{payload_path}"]
        for spec in specs:
            form_args.extend(["-F", spec])
        if thread_id:
            form_args.extend(["-F", f"message_thread_id={thread_id}"])

        log(f"📨 Sending {label} ({run_mode}, {len(specs)} attachment(s))...")
        resp = _telegram_api_call(
            api_base,
            bot_token,
            "sendRichMessage",
            label,
            form_args,
            timeout=upload_timeout,
            max_retries=max_retries,
        )
        msg_id = resp.get("result", {}).get("message_id", "")
        log(f"Sent ✅ {label} (message_id={msg_id})")
        rows = "\n".join(
            f"| `{m.get('variant', '')}` | `{m.get('variant_version', '—')}` | `{m['_zip'].name}` |"
            for m in metas
        )
        github_summary(
            "\n".join([
                f"### 📨 Telegram Delivery — {label}",
                "",
                f"- **Target**: `{delivery}` · **Message ID**: `{msg_id}` · **Attachments**: `{len(specs)}`",
                "",
                "| Variant | Version | Artifact |",
                "| :--- | :--- | :--- |",
                rows,
            ])
        )
    finally:
        payload_path.unlink(missing_ok=True)
