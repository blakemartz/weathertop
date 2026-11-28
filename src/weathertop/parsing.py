"""Text helpers shared by the primary_*.py collectors: money, markdown tables, HTML tables, dates."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser

_MONEY = re.compile(r"\$\s*([0-9][0-9,]*(?:\.[0-9]+)?)")


def money(text: str | None) -> Decimal | None:
    """The first dollar amount in `text`: '$16 USD / MTok' -> 16, '$0.175' -> 0.175; None if there is none."""
    if not text:
        return None
    m = _MONEY.search(text)
    if not m:
        return None
    try:
        return Decimal(m.group(1).replace(",", ""))
    except InvalidOperation:
        return None


def all_money(text: str | None) -> list[Decimal]:
    return [Decimal(m.replace(",", "")) for m in _MONEY.findall(text or "")]


def number(text: str | None) -> Decimal | None:
    """'1,900' -> 1900; '200K' -> 200000; '1M' -> 1000000; None if no number."""
    m = re.search(r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*([KkMm])?\b", text or "")
    if not m:
        return None
    value = Decimal(m.group(1).replace(",", ""))
    return value * {"": 1, "k": 1_000, "m": 1_000_000}[(m.group(2) or "").lower()]


def clean(text: str) -> str:
    """Strip markdown/HTML decoration from a table cell: links, <sup>n</sup> footnotes, tags, emphasis, escapes."""
    # Escaped brackets ("\<= 200k ... \> 200k") are text, not a tag: protect them from the tag regex.
    text = text.replace("\\<", "\x00lt\x00").replace("\\>", "\x00gt\x00")
    text = re.sub(r"<sup>.*?</sup>", "", text, flags=re.S)
    # A tag starts with a letter, '/' or '!': '<= 200k tokens ... > 200k' is text (Markdoc doesn't escape it).
    text = re.sub(r"<[A-Za-z/!][^>]*>", "", text)
    text = text.replace("\x00lt\x00", "<").replace("\x00gt\x00", ">")
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # [label](url) -> label
    text = re.sub(r"\[\^[^\]]*\]", "", text)  # footnote refs
    text = text.replace("\\_", "_").replace("\\*", "*").replace("\\$", "$")
    text = re.sub(r"(\*\*|__|`)", "", text)
    return html.unescape(re.sub(r"\s+", " ", text)).strip()


def slug(name: str) -> str:
    """'Claude Opus 4.6' -> 'claude-opus-4.6' (dots kept; callers decide how ids spell versions)."""
    return re.sub(r"[^a-z0-9.]+", "-", name.lower()).strip("-")


_MONTH_DATE = re.compile(
    r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),\s*(\d{4})")


def dates_in(text: str) -> list[date]:
    """Every 'November 21, 2026' or '2026-11-21' in text."""
    out = [datetime.strptime(" ".join(m), "%B %d %Y").date() for m in _MONTH_DATE.findall(text)]
    out += [date.fromisoformat(m) for m in re.findall(r"\b(20\d{2}-\d{2}-\d{2})\b", text)]
    return out


def md_sections(text: str) -> dict[str, str]:
    """Heading title -> its own body (up to the next heading of any level); the first occurrence of a title wins.
    Lines in ``` fences aren't headings."""
    out: dict[str, str] = {}
    title, body, fenced = "", [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        m = None if fenced else re.match(r"^#{1,6}\s+(.*)$", line)
        if m:
            out.setdefault(title, "\n".join(body))
            title, body = clean(m.group(1)), []
        else:
            body.append(line)
    out.setdefault(title, "\n".join(body))
    return out


# ---- markdown pipe tables ------------------------------------------------------------------------------


@dataclass
class Table:
    headings: list[str]  # enclosing headings, outermost first (markdown: by level; HTML: caller-defined)
    header: list[str]
    rows: list[list[str]]
    context: list[str] = field(default_factory=list)  # non-table text lines since the last heading

    @property
    def heading(self) -> str:
        return self.headings[-1] if self.headings else ""

    def column(self, *names: str) -> int | None:
        """Index of the first header containing any of `names` (case-insensitive)."""
        for i, h in enumerate(self.header):
            if any(n.lower() in h.lower() for n in names):
                return i
        return None

    def records(self) -> list[dict[str, str]]:
        return [dict(zip(self.header, row, strict=False)) for row in self.rows]


def _split_row(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    return [clean(c) for c in re.split(r"(?<!\\)\|", line)]


# A header separator row: pipes, colons, spaces and dashes only ("|---|:--:|", and Mintlify's "| - |").
_SEPARATOR = re.compile(r"\s*\|?[\s:|]*-[\s:|-]*")


def md_tables(text: str) -> list[Table]:
    """Every pipe table in a markdown document, with the headings above it and the text since the last heading."""
    tables: list[Table] = []
    stack: list[tuple[int, str]] = []
    context: list[str] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            level = len(m.group(1))
            stack = [(lv, h) for lv, h in stack if lv < level] + [(level, clean(m.group(2)))]
            context = []
            i += 1
            continue
        if line.lstrip().startswith("|") and i + 1 < len(lines) and _SEPARATOR.fullmatch(lines[i + 1]):
            header = _split_row(line)
            rows = []
            i += 2
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(_split_row(lines[i]))
                i += 1
            tables.append(Table([h for _, h in stack], header, rows, list(context)))
            continue
        if line.strip():
            context.append(clean(line))
        i += 1
    return tables


# ---- HTML tables -----------------------------------------------------------------------------------------


class _TableParser(HTMLParser):
    """Collects <table>s with their rows (cell text) and the text of the last few headings before each."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[Table] = []
        self.headings: list[tuple[int, str]] = []
        self._in_heading: int | None = None
        self._heading_text: list[str] = []
        self._table_depth = 0
        self._rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._header_rows = 0
        self._in_thead = False
        self.attrs_stack: list[dict[str, str | None]] = []

    def handle_starttag(self, tag, attrs):
        if re.fullmatch(r"h[1-6]", tag) and self._table_depth == 0:
            self._in_heading, self._heading_text = int(tag[1]), []
        elif tag == "table":
            self._table_depth += 1
            if self._table_depth == 1:
                self._rows, self._header_rows = [], 0
        elif self._table_depth == 1:
            if tag == "thead":
                self._in_thead = True
            elif tag == "tr":
                self._row = []
            elif tag in ("td", "th") and self._row is not None:
                self._cell = []
            elif tag == "br" and self._cell is not None:
                self._cell.append(" ")

    def handle_endtag(self, tag):
        if self._in_heading is not None and tag == f"h{self._in_heading}":
            level, text = self._in_heading, clean(" ".join(self._heading_text))
            self.headings = [(lv, h) for lv, h in self.headings if lv < level] + [(level, text)]
            self._in_heading = None
        elif tag == "table" and self._table_depth:
            self._table_depth -= 1
            if self._table_depth == 0 and self._rows:
                header = self._rows[0]
                self.tables.append(Table([h for _, h in self.headings], header, self._rows[1:]))
        elif self._table_depth == 1:
            if tag == "thead":
                self._in_thead = False
            elif tag in ("td", "th") and self._cell is not None and self._row is not None:
                self._row.append(clean(" ".join(self._cell)))
                self._cell = None
            elif tag == "tr" and self._row is not None:
                if self._row:
                    self._rows.append(self._row)
                self._row = None

    def handle_data(self, data):
        if self._in_heading is not None:
            self._heading_text.append(data)
        if self._cell is not None:
            self._cell.append(data)


def html_tables(text: str) -> list[Table]:
    """Every top-level <table> with its first row as header and the h1-h6 headings in effect above it.

    Good enough for server-rendered docs pages; collectors with tabbed layouts (Vertex) may need their own walk.
    """
    p = _TableParser()
    p.feed(text)
    p.close()
    return p.tables
