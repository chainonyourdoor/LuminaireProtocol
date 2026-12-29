# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🪡 SUSFS — Patch De-inliner
# ======================================================

from __future__ import annotations

import re
from pathlib import Path

from luminaire.proc import fail, ok

HUNK_CONTEXT = 3


def _strip_comment(line: str) -> str:
    s = line.strip()
    for marker in ("//", "/*"):
        idx = s.find(marker)
        if idx != -1:
            s = s[:idx].strip()
    return s


def _get_directive(line: str) -> str:
    s = _strip_comment(line)
    return s[1:].lstrip() if s.startswith("+") else ""


def _is_ksu_susfs_if(line: str) -> bool:
    return bool(
        re.match(
            r"^\+\s*#\s*if(?:def\s+CONFIG_KSU_SUSFS\b|\s+(?:defined\s*\(\s*|IS_ENABLED\s*\(\s*)?CONFIG_KSU_SUSFS\s*\)?)\s*$",
            line,
        )
    )


def _is_ksu_susfs_ifndef(line: str) -> bool:
    return bool(
        re.match(
            r"^\+\s*#\s*(?:ifndef\s+CONFIG_KSU_SUSFS\b|if\s+!(?:defined\s*\(\s*|IS_ENABLED\s*\(\s*)?CONFIG_KSU_SUSFS\s*\)?)\s*$",
            line,
        )
    )


def _deinline_body(body: list[str]) -> list[str]:
    result: list[str] = []
    i = 0
    while i < len(body):
        line = body[i]
        clean = _strip_comment(line)

        if _is_ksu_susfs_if(clean):
            block_end = i + 1
            depth = 1
            else_idx = -1
            else_is_elif = False
            endif_idx = -1
            has_include = False
            while block_end < len(body) and depth > 0:
                cur = body[block_end]
                d = _get_directive(cur)
                if d.startswith("#if"):
                    depth += 1
                elif (d.startswith("#else") or d.startswith("#elif")) and depth == 1 and else_idx == -1:
                    else_idx = block_end
                    else_is_elif = d.startswith("#elif")
                elif d.startswith("#endif"):
                    depth -= 1
                    if depth == 0:
                        endif_idx = block_end
                        break
                if "#include" in cur:
                    has_include = True
                block_end += 1

            if endif_idx == -1:
                endif_idx = block_end - 1

            block_text = "\n".join(body[i : endif_idx + 1])
            if has_include and else_idx == -1:
                if "CONFIG_KSU_SUSFS_" in "\n".join(body[endif_idx + 1 :]):
                    result.extend(body[i : endif_idx + 1])
                i = endif_idx + 1
                continue

            has_ksu = bool(re.search(r"\b(?:ksu_|__ksu_)", block_text))
            has_susfs = bool(re.search(r"\b(?:susfs_|SUSFS_)", block_text))
            if has_susfs and not has_ksu:
                result.extend(body[i : endif_idx + 1])
                i = endif_idx + 1
                continue

            if else_idx > 0 and endif_idx > 0:
                if else_is_elif:
                    result.append(re.sub(r"#\s*elif\b", "#if", body[else_idx], count=1))
                    result.extend(body[else_idx + 1 : endif_idx + 1])
                else:
                    result.extend(body[else_idx + 1 : endif_idx])
            i = endif_idx + 1
            continue

        if _is_ksu_susfs_ifndef(clean):
            block_end = i + 1
            depth = 1
            else_idx = -1
            endif_idx = -1
            while block_end < len(body) and depth > 0:
                cur = body[block_end]
                d = _get_directive(cur)
                if d.startswith("#if"):
                    depth += 1
                elif (d.startswith("#else") or d.startswith("#elif")) and depth == 1 and else_idx == -1:
                    else_idx = block_end
                elif d.startswith("#endif"):
                    depth -= 1
                    if depth == 0:
                        endif_idx = block_end
                        break
                block_end += 1

            if endif_idx == -1:
                endif_idx = block_end - 1

            if else_idx > 0 and endif_idx > 0:
                result.extend(body[i + 1 : else_idx])
            elif endif_idx > 0:
                result.extend(body[i + 1 : endif_idx])
            i = endif_idx + 1
            continue

        result.append(line)
        i += 1
    return result


def _trim_context(hunk_lines: list[str]) -> tuple[list[str], int]:
    changed = [idx for idx, line in enumerate(hunk_lines) if line.startswith(("+", "-"))]
    start = max(changed[0] - HUNK_CONTEXT, 0)
    end = changed[-1] + 1 + HUNK_CONTEXT
    return hunk_lines[start:end], start


def _clean_hunks(body: list[str]) -> list[str]:
    cleaned: list[str] = []
    i = 0
    cumulative_delta = 0
    while i < len(body):
        line = body[i]
        if line.startswith("@@"):
            hunk_lines: list[str] = []
            j = i + 1
            while j < len(body) and not body[j].startswith(("@@", "diff --git")):
                hunk_lines.append(body[j])
                j += 1
            while hunk_lines and hunk_lines[-1] == "":
                hunk_lines.pop()

            ins_all = sum(1 for l in hunk_lines if l.startswith("+") and not l.startswith("+++"))
            dels_all = sum(1 for l in hunk_lines if l.startswith("-") and not l.startswith("---"))
            ins_real = sum(1 for l in hunk_lines if l.startswith("+") and not l.startswith("+++") and l.strip() != "+")
            dels_real = sum(1 for l in hunk_lines if l.startswith("-") and not l.startswith("---") and l.strip() != "-")
            if ins_real == 0 and dels_real == 0:
                i = j
                continue

            m = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)", line)
            if m:
                hunk_lines, leading_trimmed = _trim_context(hunk_lines)
                old_start = int(m.group(1)) + leading_trimmed
                suffix = m.group(5)
                context = sum(1 for l in hunk_lines if l.startswith(" ") or l == "")
                old_total = dels_all + context
                new_total = ins_all + context
                new_start = old_start + cumulative_delta
                cumulative_delta += new_total - old_total
                old_str = f"-{old_start}" if old_total == 1 else f"-{old_start},{old_total}"
                new_str = f"+{new_start}" if new_total == 1 else f"+{new_start},{new_total}"
                cleaned.append(f"@@ {old_str} {new_str} @@{suffix}")
                cleaned.extend(hunk_lines)
                i = j
                continue

        cleaned.append(line)
        i += 1
    return cleaned


def deinline_patch(input_patch: Path, output_patch: Path) -> None:
    content = input_patch.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    parts = re.split(r"(?=^diff --git )", content, flags=re.MULTILINE)[1:]
    if not parts:
        fail("SuSFS deinline: no diff --git sections found in patch!")

    processed: list[str] = []
    for part in parts:
        lines = part.split("\n")
        target = next((l[6:].split("\t")[0].strip() for l in lines if l.startswith("+++ b/")), None)
        if not target or target.startswith("security/"):
            continue
        hunk_idx = next((idx for idx, l in enumerate(lines) if l.startswith("@@")), None)
        if hunk_idx is None:
            continue
        header, body = lines[:hunk_idx], lines[hunk_idx:]
        new_body = _clean_hunks(_deinline_body(body))
        has_changes = any(
            (l.startswith("+") and not l.startswith("+++") and l.strip() != "+")
            or (l.startswith("-") and not l.startswith("---") and l.strip() != "-")
            for l in new_body
        )
        if has_changes:
            processed.append("\n".join(header + new_body).rstrip("\n"))

    if not processed:
        fail("SuSFS deinline: no file patches remain after processing!")

    output_patch.parent.mkdir(parents=True, exist_ok=True)
    output_patch.write_text("\n".join(processed) + "\n", encoding="utf-8")
    ok(f"SuSFS de-inlined patch written ({len(processed)} file(s) kept)")
