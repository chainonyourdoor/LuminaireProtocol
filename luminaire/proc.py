# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🧩 PROC — Logging, Subprocess, Git Helpers
# ======================================================

from __future__ import annotations

import contextlib
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Iterator, Sequence

COLOR_RED = "\033[1;31m"
COLOR_GREEN = "\033[0;32m"
COLOR_YELLOW = "\033[0;33m"
COLOR_CYAN = "\033[0;36m"
COLOR_DIM = "\033[2m"
COLOR_RESET = "\033[0m"

_GROUP_DEPTH = 0


class LuminaireError(RuntimeError):
    pass


def _in_github_actions() -> bool:
    return os.environ.get("GITHUB_ACTIONS", "").lower() == "true"


def _escape_gha_data(msg: str) -> str:
    return msg.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def log(msg: str) -> None:
    print(f"{COLOR_CYAN}▸{COLOR_RESET} {msg}", flush=True)


def ok(msg: str) -> None:
    print(f"{COLOR_GREEN}✓{COLOR_RESET} {msg}", flush=True)


def skip(msg: str) -> None:
    print(f"{COLOR_DIM}○ {msg}{COLOR_RESET}", flush=True)


def warn(msg: str) -> None:
    if _in_github_actions():
        print(f"::warning::{_escape_gha_data(msg)}", flush=True)
    else:
        print(f"{COLOR_YELLOW}⚠{COLOR_RESET} {msg}", flush=True)


def fail(msg: str) -> None:
    if _in_github_actions():
        print(f"::error::{_escape_gha_data(msg)}", flush=True)
    else:
        print(f"{COLOR_RED}✗{COLOR_RESET} {msg}", flush=True)
    raise LuminaireError(msg)


@contextlib.contextmanager
def group(title: str) -> Iterator[None]:
    global _GROUP_DEPTH
    if _GROUP_DEPTH == 0:
        print(f"::group::{title}", flush=True)
    else:
        print(f"── {title}", flush=True)
    _GROUP_DEPTH += 1
    try:
        yield
    finally:
        _GROUP_DEPTH -= 1
        if _GROUP_DEPTH == 0:
            print("::endgroup::", flush=True)


def github_env(key: str, value: str) -> None:
    env_file = os.environ.get("GITHUB_ENV", "")
    if not env_file:
        return
    with open(env_file, "a", encoding="utf-8") as fh:
        if "\n" in value:
            delim = f"LUMINAIRE_EOF_{os.getpid()}"
            fh.write(f"{key}<<{delim}\n{value}\n{delim}\n")
        else:
            fh.write(f"{key}={value}\n")


def github_output(key: str, value: str) -> None:
    out_file = os.environ.get("GITHUB_OUTPUT", "")
    if not out_file:
        return
    with open(out_file, "a", encoding="utf-8") as fh:
        if "\n" in value:
            delim = f"LUMINAIRE_EOF_{os.getpid()}"
            fh.write(f"{key}<<{delim}\n{value}\n{delim}\n")
        else:
            fh.write(f"{key}={value}\n")


def github_path(path: Path | str) -> None:
    path_file = os.environ.get("GITHUB_PATH", "")
    if not path_file:
        return
    with open(path_file, "a", encoding="utf-8") as fh:
        fh.write(f"{path}\n")


def github_summary(markdown: str) -> None:
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY", "")
    if not summary_file:
        return
    with open(summary_file, "a", encoding="utf-8") as fh:
        fh.write(markdown.rstrip("\n") + "\n\n")


def mark_stage_ok(name: str) -> None:
    os.environ[name] = "true"
    github_env(name, "true")


def run(
    cmd: Sequence[str],
    *,
    cwd: Path | str | None = None,
    env: dict[str, str] | None = None,
    check: bool = True,
    capture: bool = False,
    timeout: int | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    merged_env = None
    if env is not None:
        merged_env = os.environ.copy()
        merged_env.update(env)
    return subprocess.run(
        list(cmd),
        cwd=str(cwd) if cwd is not None else None,
        env=merged_env,
        check=check,
        text=True,
        input=input_text,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.STDOUT if capture else None,
        timeout=timeout,
    )


def run_split(
    cmd: Sequence[str],
    *,
    cwd: Path | str | None = None,
    env: dict[str, str] | None = None,
    check: bool = False,
    timeout: int | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    merged_env = None
    if env is not None:
        merged_env = os.environ.copy()
        merged_env.update(env)
    return subprocess.run(
        list(cmd),
        cwd=str(cwd) if cwd is not None else None,
        env=merged_env,
        check=check,
        text=True,
        input=input_text,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )


def run_quiet(
    cmd: Sequence[str],
    *,
    cwd: Path | str | None = None,
    env: dict[str, str] | None = None,
    timeout: int | None = None,
) -> int:
    merged_env = None
    if env is not None:
        merged_env = os.environ.copy()
        merged_env.update(env)
    with tempfile.NamedTemporaryFile(mode="w+", delete=False, encoding="utf-8") as tmp:
        log_path = Path(tmp.name)
    try:
        with open(log_path, "w", encoding="utf-8") as out:
            proc = subprocess.run(
                list(cmd),
                cwd=str(cwd) if cwd is not None else None,
                env=merged_env,
                stdout=out,
                stderr=subprocess.STDOUT,
                timeout=timeout,
            )
        if proc.returncode != 0:
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            print(f"{COLOR_YELLOW}---- command output (last 50 lines) ----{COLOR_RESET}", flush=True)
            for line in lines[-50:]:
                print(line, flush=True)
            print(f"{COLOR_YELLOW}-----------------------------------------{COLOR_RESET}", flush=True)
        return proc.returncode
    except subprocess.TimeoutExpired:
        warn(f"Command timed out after {timeout}s: {cmd[0]}")
        return 124
    finally:
        log_path.unlink(missing_ok=True)


def make_executable(path: Path) -> None:
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def parse_clang_version(output: str) -> str:
    match = re.search(r"clang version ([0-9]+\.[0-9]+\.[0-9]+)", output)
    return match.group(1) if match else ""


def git(
    *args: str,
    cwd: Path | str | None = None,
    env: dict[str, str] | None = None,
    check: bool = True,
    capture: bool = True,
    timeout: int | None = None,
) -> subprocess.CompletedProcess[str]:
    return run(["git", *args], cwd=cwd, env=env, check=check, capture=capture, timeout=timeout)


def git_quiet(
    *args: str,
    cwd: Path | str | None = None,
    env: dict[str, str] | None = None,
    timeout: int | None = None,
) -> int:
    return run_quiet(["git", *args], cwd=cwd, env=env, timeout=timeout)
