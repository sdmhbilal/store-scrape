"""Cleans source text for the catalog. The source record always keeps the original."""

import html
import re
import tomllib
from functools import lru_cache
from pathlib import Path

ALIASES: dict[str, str] = tomllib.loads(
    (Path(__file__).parents[2] / "config" / "category_aliases.toml").read_text()
)["aliases"]

NON_ASCII = re.compile(r"[^\x00-\x7f]+")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
HIDDEN = re.compile(r"<(script|style)\b.*?(</\1\s*>|$)", re.IGNORECASE | re.DOTALL)
BREAK = re.compile(r"<\s*(br|/?p|/?li|/?ul|/?ol|/?div|/?h[1-6]|/?tr)\b[^>]*>", re.IGNORECASE)
TAG = re.compile(r"</?[a-zA-Z][^>]*>|<!--.*?-->", re.DOTALL)
ESCAPED_QUOTE = re.compile(r"\\+(['\"])")
CUT_TAG = re.compile(r"</?[a-zA-Z][^>]*$|<$")


def _to_bytes(text: str) -> bytes:
    """Undo a Windows-1252 decoding, including the bytes it leaves undefined."""
    return b"".join(
        c.encode("latin-1") if 0x80 <= ord(c) <= 0x9F else c.encode("cp1252") for c in text
    )


def _repair_run(match: re.Match[str]) -> str:
    text = match[0]
    for _ in range(5):  # Some names were garbled several times over.
        try:
            fixed = _to_bytes(text).decode("utf-8")
        except UnicodeError:
            break
        if fixed == text:
            break
        text = fixed
    return text


def repair_encoding(text: str) -> str:
    """Repair UTF-8 that was read as Windows-1252, such as 'DÃ©cor'.

    Text that is not a complete garbled sequence is left exactly as it is.
    """
    return NON_ASCII.sub(_repair_run, text)


def _decode(text: str) -> str:
    """Undo HTML entities, garbled accents, escaped quotes and control characters."""
    text = repair_encoding(html.unescape(text))
    return CONTROL.sub(" ", ESCAPED_QUOTE.sub(r"\1", text))


def clean_line(text: str | None) -> str | None:
    """One line of plain text: entities decoded, accents repaired, spaces collapsed."""
    if text is None:
        return None
    return " ".join(_decode(text).split()) or None


@lru_cache(maxsize=4096)
def clean_description(text: str | None) -> str | None:
    """Plain text with line breaks. Tags are removed, so it is safe to display."""
    if text is None:
        return None
    if "<" in text:
        text = CUT_TAG.sub("", HIDDEN.sub(" ", text))
        text = TAG.sub("", BREAK.sub("\n", text))
    lines = (" ".join(line.split()) for line in _decode(text).splitlines())
    return "\n".join(line for line in lines if line) or None


@lru_cache(maxsize=4096)
def clean_category(name: str | None) -> str | None:
    cleaned = clean_line(name)
    return ALIASES.get(cleaned, cleaned) if cleaned else None


def clean_color(text: str | None) -> str | None:
    """Some records carry a barcode in the color field. That is not a color."""
    cleaned = clean_line(text)
    return None if cleaned and re.fullmatch(r"\d{8,}", cleaned) else cleaned


def brand_key(name: str) -> str:
    """Brands that differ only in case, spaces or punctuation share a key."""
    lowered = name.casefold()
    return re.sub(r"[\W_]+", "", lowered) or lowered
