# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

import pathlib
import re
import sys

CANDIDATES = ("kbuild-config/version.mk", "Makefile", "Kbuild")

VERSION_FULL = ('KSU_VERSION_FULL := $(if $(call git_short_sha),v$(VERSION_TAG)-$(call git_short_sha)'
                '@$(call git_branch),v$(VERSION_TAG)-$(REPO_NAME)-unknown@unknown)')
QUOTED_FLAG = re.compile(r'(-DKSU_VERSION_FULL=)\\"\$\(KSU_VERSION_FULL\)\\"')


def branded_version_full(branch):
    return f'KSU_VERSION_FULL := v$(VERSION_TAG)-Luminaire ({branch}@$(or $(call git_short_sha),unknown))'


def main():
    kernel_dir = pathlib.Path(sys.argv[1])
    branded = branded_version_full(sys.argv[2])
    files = [kernel_dir / name for name in CANDIDATES if (kernel_dir / name).is_file()]

    if any(branded in path.read_text() for path in files):
        print("Branding already applied, skipping.")
        return

    target = next((path for path in files if VERSION_FULL in path.read_text()), None)
    if target is None:
        print("ERROR: VERSION_FULL line not found!", file=sys.stderr)
        sys.exit(1)

    content = target.read_text()
    content, flag_count = QUOTED_FLAG.subn(r"""\1'"$(KSU_VERSION_FULL)"'""", content)
    if flag_count == 0:
        print("ERROR: -DKSU_VERSION_FULL flag not found!", file=sys.stderr)
        sys.exit(1)

    target.write_text(content.replace(VERSION_FULL, branded))
    print(f"Branding injected into {target.name}.")


if __name__ == "__main__":
    main()
