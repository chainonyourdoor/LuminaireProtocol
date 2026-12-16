# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

import pathlib
import re
import sys

GUARD = "#ifndef CONFIG_KSU_SUSFS"
BLOCK = re.compile(
    r"static int \(\*cap_capable_fn\)\(.*?\n"
    r"static void \(\*audit_log_n_untrustedstring_fn\)\(.*?\n"
    r"#if LINUX_VERSION_CODE >= KERNEL_VERSION\(6, 6, 0\)\n"
    r"static int \(\*security_validate_transition_fn\)\(.*?\n"
    r"#else\n"
    r"static int \(\*security_validate_transition_fn\)\(.*?\n"
    r".*?\n"
    r"#endif\n",
    re.S,
)


def main():
    source = pathlib.Path(sys.argv[1])
    content = source.read_text()
    match = BLOCK.search(content)
    if not match:
        print(f"{source.name} has no unguarded selinux helper declarations, skipping.")
        sys.exit(0)
    before = content[: match.start()].rstrip("\n").splitlines()
    if before and before[-1].strip() == GUARD:
        print(f"{source.name} already guarded, skipping.")
        sys.exit(0)
    patched = content[: match.start()] + GUARD + "\n" + match.group(0) + "#endif\n" + content[match.end():]
    source.write_text(patched)
    print(f"{source.name} patched successfully.")


if __name__ == "__main__":
    main()
