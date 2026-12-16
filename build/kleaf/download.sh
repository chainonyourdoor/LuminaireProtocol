#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 📥 DOWNLOAD — KLEAF (Repo Sync)
# ======================================================

if [ "${USE_KERNEL_CACHE}" = "true" ] && [ -f "${HOME}/kernel-cache/tools/bazel" ]; then
    log "Restoring Kleaf workspace from cache..."
    cp -a "${HOME}/kernel-cache/." "${KERNEL_DIR}/"
    log "Kleaf workspace restored ✅ ($(cache_freshness_note))"
else
    log "Installing repo tool..."
    command -v repo &>/dev/null || \
        { retry 3 run_quiet curl --fail -s https://storage.googleapis.com/git-repo-downloads/repo \
            -o /usr/local/bin/repo || error "Failed to download repo tool! (see output above)"; \
          chmod +x /usr/local/bin/repo; }

    log "Initializing Kleaf workspace (${KLEAF_MANIFEST_BRANCH})..."
    mkdir -p "$KERNEL_DIR" && cd "$KERNEL_DIR"
    retry 3 run_quiet repo init \
        -u https://android.googlesource.com/kernel/manifest \
        -b "${KLEAF_MANIFEST_BRANCH}" \
        --depth=1 -q || error "repo init failed! (see output above)"

    log "Overriding common/ with $(kernel_source_repo)..."
    mkdir -p .repo/local_manifests
    cat > .repo/local_manifests/luminaire.xml << MANIFEST_EOF
<manifest>
  <remote name="github" fetch="https://github.com/${KERNEL_SOURCE_OWNER}"/>
  <remove-project name="kernel/common"/>
  <project name="$(kernel_source_repo)"
           path="common"
           remote="github"
           revision="${KERNEL_BRANCH}"/>
</manifest>
MANIFEST_EOF

    log "Syncing workspace..."
    retry 3 run_quiet repo sync -c -j"$(nproc --all)" --no-tags --no-clone-bundle -q \
        || error "repo sync failed! (see output above)"
    cd "$ROOT_DIR"
fi
