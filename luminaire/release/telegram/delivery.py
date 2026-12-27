# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 📨 TELEGRAM — Artifact Staging & Sender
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

from luminaire.context import BuildContext
from luminaire.proc import fail, github_summary, log, ok, run_split, skip, warn
from luminaire.registry import Features, KERNEL_SOURCE_OWNER, kernel_source_repo
from luminaire.release.telegram.compose import (
    assert_all_variants_staged,
    build_post_payload,
    build_shared_env,
    load_metas,
)
from luminaire.release.telegram.format import META_NAME, _format_kv_pairs

BANNER_PATTERNS = ("*.png", "*.jpg", "*.jpeg")


def stage_post(ctx: BuildContext) -> None:
    if ctx.dry_run:
        skip("Skipping post staging: Dry Run mode (pipeline test only)")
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

    ok(f"Post stage ready: {ctx.zip_name} ({ctx.variant_key})")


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
                log(f"Retrying in {sleep_secs}s...")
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

    features = Features.load(root_dir)
    metas = load_metas(stage_dir, features)
    if not metas:
        warn(f"Skipping post: no staged variants in {stage_dir}")
        return

    run_mode = os.environ.get("RUN_MODE", "").strip().upper()
    if run_mode not in ("BUILD", "RELEASE"):
        fail(f"Telegram: unknown RUN_MODE '{run_mode}' — expected Build or Release")

    links = features.telegram_links()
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

        log(f"Sending {label} ({run_mode}, {len(specs)} attachment(s))...")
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
        ok(f"Sent {label} (message_id={msg_id})")
        rows = "\n".join(
            f"| `{m.get('variant', '')}` | `{m.get('variant_version', '—')}` | `{m.get('zip_name', '')}` |"
            for m in metas
        )
        github_summary(
            "\n".join([
                f"### Telegram Delivery — {label}",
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
