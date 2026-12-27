# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

# ======================================================
# ✂️ TELEGRAM — Escaping & Rich Markup
# ======================================================

from __future__ import annotations

META_NAME = "luminaire.json"


def html_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def html_escape_attr(text: str) -> str:
    return html_escape(text).replace('"', "&quot;")


def html_cell(text: str) -> str:
    return html_escape(str(text)).replace("\n", " ").strip()


def _format_kv_pairs(mapping: dict[str, str]) -> str:
    return ",".join(f"{k}={v}" for k, v in mapping.items() if v)


def _lookup_version(raw: str, token: str) -> str:
    for pair in raw.split(","):
        name, _, version = pair.partition("=")
        if name == token:
            return version.strip()
    return ""


def _chip(text: str, style: str = "") -> str:
    style_attr = f' style="{style}"' if style else ""
    return f'<tg-button type="disabled"{style_attr}>{html_cell(text)}</tg-button>'


def _link_chip(text: str, url: str, style: str = "") -> str:
    text = text.strip()
    if not (text and url):
        return _chip(text or "N/A", style)
    style_attr = f' style="{style}"' if style else ""
    return f'<tg-button type="url"{style_attr} url="{html_escape_attr(url)}">{html_cell(text)}</tg-button>'


def _variant_header(title: str, url: str = "") -> str:
    button = _link_chip(title, url, style="primary") if url else _chip(title, style="primary")
    return f"<table bordered><tr><th>{button}</th></tr></table>"


def _button_row(buttons: list[tuple[str, str, str]]) -> str:
    live = [(t, u, s) for t, u, s in buttons if u]
    if not live:
        return ""
    out = ["<tg-button-row>"]
    for text, url, style in live:
        out.append(f"  {_link_chip(text, url, style=style)}")
    out.append("</tg-button-row>")
    return "\n".join(out)


def _code_block(content: str) -> str:
    fence = "```"
    while fence in content:
        fence += "`"
    return f"{fence}\n{content}\n{fence}"
