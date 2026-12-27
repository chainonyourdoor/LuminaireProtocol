# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🌐 NET — Retry Policy, HTTP, Downloads & Remote Git
# ======================================================

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, TypeVar

from luminaire.proc import fail, run_split, warn

T = TypeVar("T")

ATTEMPTS = 6
INITIAL_DELAY = 5.0
TRANSIENT_HTTP = frozenset({408, 429, 500, 502, 503, 504})
PERMANENT_GIT = re.compile(
    r"repository .* not found|remote branch .* not found|couldn't find remote ref|"
    r"authentication failed|could not read username|returned error: 40[134]",
    re.IGNORECASE,
)


class PermanentError(Exception):
    pass


def retry(fn: Callable[[], T], *, attempts: int = ATTEMPTS, initial_delay: float = INITIAL_DELAY) -> T:
    delay = initial_delay
    for attempt in range(1, attempts):
        try:
            return fn()
        except PermanentError:
            raise
        except Exception:
            warn(f"Attempt {attempt}/{attempts} failed — retrying in {int(delay)}s...")
            time.sleep(delay)
            delay *= 2
    return fn()


def retry_rc(fn: Callable[[], int], *, attempts: int = ATTEMPTS, initial_delay: float = INITIAL_DELAY) -> bool:
    def _once() -> None:
        if fn() != 0:
            raise RuntimeError("non-zero exit")

    try:
        retry(_once, attempts=attempts, initial_delay=initial_delay)
    except (RuntimeError, PermanentError):
        return False
    return True


def http_fetch_bytes(url: str, *, headers: dict[str, str] | None = None, timeout: int = 30) -> bytes:
    req_headers = {"User-Agent": "LuminaireProtocol", **(headers or {})}

    def _once() -> bytes:
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=req_headers), timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code in TRANSIENT_HTTP:
                raise
            raise PermanentError(f"HTTP {exc.code}: {url}") from exc

    return retry(_once)


def http_fetch_text(url: str, *, headers: dict[str, str] | None = None, timeout: int = 30) -> str:
    return http_fetch_bytes(url, headers=headers, timeout=timeout).decode("utf-8", errors="replace")


def download_file(url: str, dest: Path, *, headers: dict[str, str] | None = None, timeout: int = 300) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["curl", "-fsSL", "--connect-timeout", "30", "--max-time", str(timeout), "-w", "%{http_code}"]
    for key, value in (headers or {}).items():
        cmd.extend(["-H", f"{key}: {value}"])
    cmd.extend(["-o", str(dest), url])

    def _once() -> None:
        proc = run_split(cmd)
        if proc.returncode == 0:
            return
        print(proc.stderr.strip(), flush=True)
        code = proc.stdout.strip()
        if code.isdigit() and 400 <= int(code) and int(code) not in TRANSIENT_HTTP:
            raise PermanentError(f"HTTP {code}: {url}")
        raise RuntimeError(f"curl exit {proc.returncode}")

    try:
        retry(_once)
    except (RuntimeError, PermanentError):
        dest.unlink(missing_ok=True)
        fail(f"Download failed: {url}")
    if not dest.exists() or dest.stat().st_size == 0:
        dest.unlink(missing_ok=True)
        fail(f"Downloaded file is empty: {url}")
    return dest


def git_remote(
    *args: str,
    cwd: Path | str | None = None,
    env: dict[str, str] | None = None,
    timeout: int | None = None,
) -> subprocess.CompletedProcess[str]:
    def _once() -> subprocess.CompletedProcess[str]:
        proc = run_split(["git", *args], cwd=cwd, env=env, timeout=timeout)
        if proc.returncode == 0:
            return proc
        print("\n".join(proc.stderr.splitlines()[-20:]), flush=True)
        if PERMANENT_GIT.search(proc.stderr) or (proc.returncode == 2 and "--exit-code" in args):
            raise PermanentError(proc.stderr)
        raise RuntimeError(proc.stderr)

    try:
        return retry(_once)
    except (RuntimeError, PermanentError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(["git", *args], 1, "", str(exc))


def github_api_json(url: str) -> dict:
    headers: dict[str, str] = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GH_API_TOKEN", "")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return json.loads(http_fetch_text(url, headers=headers))


def latest_release_asset_url(repo: str, suffix: str) -> str:
    data = github_api_json(f"https://api.github.com/repos/{repo}/releases/latest")
    for asset in data.get("assets", []):
        if asset.get("name", "").endswith(suffix):
            return asset.get("browser_download_url", "")
    return ""
