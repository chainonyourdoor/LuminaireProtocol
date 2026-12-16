#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 🔐 CHECKPOINT — Mirror Access
# ======================================================
# Lets git reach the private mirror repos for the rest of the job

set -eo pipefail

ROOT_DIR="${ROOT_DIR:-$GITHUB_WORKSPACE}"
source "${ROOT_DIR}/functions.sh"
source "${ROOT_DIR}/kernel/ksu/checkpoint/mirrors.sh"

[ -n "${MIRROR_TOKEN:-}" ] || error "mirror access: MIRROR_TOKEN is not set"

auth="$(printf 'x-access-token:%s' "$MIRROR_TOKEN" | base64 -w0)"
echo "::add-mask::${auth}"

while read -r repo; do
    git config --global "http.https://github.com/${repo}.git.extraheader" "Authorization: Basic ${auth}"
done < <(printf '%s\n' "${MIRROR_REPO[@]}" | sort -u)

timeout 60 git ls-remote --heads "$(mirror_clone_url ksu)" > /dev/null \
    || error "mirror access: ${MIRROR_REPO[ksu]} not reachable with the token"
log "mirror access ready ✅"
