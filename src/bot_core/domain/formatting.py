"""Canonical Telegram-safe Markdown-to-HTML formatting helper.

Responsibility:
    Provides a single-source-of-truth stateless converter (`markdown_to_telegram_html`)
    for safely rendering common Markdown syntax (code blocks, inline code, headings,
    bullet lists, bold, italic) into Telegram Bot API HTML without raw tag injection.

Invariants:
    - Pure stateless function and compiled regex constants with zero side effects.
    - Always escapes raw HTML (`<`, `>`, `&`) before applying Markdown substitutions.
    - Preserves literal characters inside fenced and inline code spans untouched.

Dependencies:
    html, re, typing (Python standard library only).

Extension Point:
    Add future shared text/formatting domain utilities here rather than duplicating
    regex conversions across handlers or application services.
"""

from __future__ import annotations

import html
import re
from typing import Final

_FENCED_CODE_RE: Final[re.Pattern[str]] = re.compile(
    r"```(?:[A-Za-z0-9_+-]+)?\n(.*?)```",
    re.DOTALL,
)
_INLINE_CODE_RE: Final[re.Pattern[str]] = re.compile(r"`([^`\n]+)`")
_HEADING_RE: Final[re.Pattern[str]] = re.compile(r"(?m)^#{1,6}\s+(.+)$")
_BULLET_RE: Final[re.Pattern[str]] = re.compile(r"(?m)^([ \t]*)[*-]\s+")
_BOLD_AST_RE: Final[re.Pattern[str]] = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
_BOLD_UND_RE: Final[re.Pattern[str]] = re.compile(r"__(?=\S)(.+?)(?<=\S)__")
_ITALIC_AST_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<!\w)\*(?=\S)([^\*\n]+?)(?<=\S)\*(?!\w)"
)


def markdown_to_telegram_html(text: str) -> str:
    """Converts a safe subset of Markdown to Telegram-valid HTML without tag injection."""
    escaped = html.escape(text, quote=False)
    placeholders: list[str] = []

    def _stash_fenced(match: re.Match[str]) -> str:
        idx = len(placeholders)
        placeholders.append(f"<pre>{match.group(1).strip()}</pre>")
        return f"\x00CODE{idx}\x00"

    def _stash_inline(match: re.Match[str]) -> str:
        idx = len(placeholders)
        placeholders.append(f"<code>{match.group(1)}</code>")
        return f"\x00CODE{idx}\x00"

    rendered = _FENCED_CODE_RE.sub(_stash_fenced, escaped)
    rendered = _INLINE_CODE_RE.sub(_stash_inline, rendered)
    rendered = _HEADING_RE.sub(r"<b>\1</b>", rendered)
    rendered = _BULLET_RE.sub(r"\1• ", rendered)
    rendered = _BOLD_AST_RE.sub(r"<b>\1</b>", rendered)
    rendered = _BOLD_UND_RE.sub(r"<b>\1</b>", rendered)
    rendered = _ITALIC_AST_RE.sub(r"<i>\1</i>", rendered)

    for idx, snippet in enumerate(placeholders):
        rendered = rendered.replace(f"\x00CODE{idx}\x00", snippet)
    return rendered
