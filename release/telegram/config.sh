#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# 📨 TELEGRAM — Post Configuration
# ======================================================

TELEGRAM_API_BASE="${TELEGRAM_API_BASE:-https://api.telegram.org}"
TELEGRAM_API_TIMEOUT="${TELEGRAM_API_TIMEOUT:-60}"
TELEGRAM_UPLOAD_TIMEOUT="${TELEGRAM_UPLOAD_TIMEOUT:-900}"
TELEGRAM_MAX_RETRIES="${TELEGRAM_MAX_RETRIES:-3}"

TELEGRAM_CHAT_ID="${TELEGRAM_CHAT_ID:-}"
TELEGRAM_GROUP="LuminaireLab"

TELEGRAM_CHANNEL_ID="${TELEGRAM_CHANNEL_ID:-}"
