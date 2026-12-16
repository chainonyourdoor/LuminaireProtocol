# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

import pathlib
import re
import sys

SYMBOL = "ksu_stop_input_hook_runtime"
DEFINITION = re.compile(rf"^[ \t]*(?:(?:extern|static)[ \t]+)?void[ \t]+{SYMBOL}[ \t]*\(", re.MULTILINE)
CALL = re.compile(rf"^([ \t]*){SYMBOL}\(\);[ \t]*$", re.MULTILINE)


def main():
    kernel_dir = pathlib.Path(sys.argv[1]) / "kernel"
    sources = [*kernel_dir.rglob("*.c"), *kernel_dir.rglob("*.h")]
    contents = {path: path.read_text(errors="ignore") for path in sources}

    if any(DEFINITION.search(text) for text in contents.values()):
        print("KernelSU still declares the input hook stop helper, skipping.")
        return

    replaced = 0
    for path, text in contents.items():
        updated, count = CALL.subn(r"\1(void)0;", text)
        if count:
            path.write_text(updated)
            replaced += count
    if replaced:
        print(f"Input hook stop helper removed by SuSFS, {replaced} call(s) neutralised.")
    else:
        print("No calls to the input hook stop helper, skipping.")


if __name__ == "__main__":
    main()
