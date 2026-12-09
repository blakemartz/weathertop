"""Tavily's own prices: the credits and pricing page of its documentation, as markdown.

Tavily bills in API credits; each call uses a number of them. What the page gives and how it is represented:
- `## Pricing Overview`, the bullet "**Pay-as-you-go**: $0.008 per credit" -> one rate card, `credits`, priced
  per credit (`credits`). Without that bullet the price is unknown, which is a layout change. The table's
  "Pay as you go" row must give the same price per credit.
- The monthly plans in that table (Project, Bootstrap, ...) and the free monthly allowance are plans, not
  usage prices: not represented.
- `## API Credits Costs`: how many credits each call uses (Search, Extract, Map, Crawl, Research), as notes on
  the rate card. The API reports the credits a call used (`usage.credits` with `include_usage`), so usage is
  sent as `credits`; nothing here converts calls to credits. A section with no bullet or table on credits or cost is a
  warning.
- Any other section that quotes a dollar amount is a warning.
"""

from __future__ import annotations

import re
from decimal import Decimal

from .catalog import Model, Price, PriceEntry
from .collector import CollectError, CollectResult, Fetch
from .parsing import clean, md_sections, md_tables

ID = "tavily-docs"
PROVIDER_ID = "tavily"
CREDITS_URL = "https://docs.tavily.com/documentation/api-credits.md"
MODEL_ID = "credits"

OVERVIEW = "Pricing Overview"
COSTS = "API Credits Costs"
PLAN_COLUMNS = ["plan", "credits per month", "monthly price", "price per credit"]

_AMOUNT = r"([0-9]+(?:\.[0-9]+)?)"
_PAYG = re.compile(r"^Pay-as-you-go:\s*\$" + _AMOUNT + r" per credit\b", flags=re.I)


class TavilyDocsCollector:
    id = ID
    provider_id = PROVIDER_ID
    urls = [CREDITS_URL]
    min_models = 1

    async def collect(self, fetch: Fetch) -> CollectResult:
        return parse(await fetch(CREDITS_URL))


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", clean(text)).strip().lower()


def _bullets(section: str) -> list[str]:
    """A section's bullet items, each joined with its continuation lines and cleaned."""
    items: list[list[str]] = []
    open_item = False  # the last line belongs to an item: a following line continues it
    for line in section.splitlines():
        stripped = line.strip()
        if stripped.startswith(("* ", "- ")):
            items.append([stripped[2:]])
            open_item = True
        elif stripped and items and (open_item or line[:1].isspace()) and not stripped.startswith(("|", ">")):
            items[-1].append(stripped)
            open_item = True
        else:
            open_item = False
    return [clean(" ".join(i)) for i in items]


def _payg_price(sections: dict[str, str]) -> Decimal:
    found = [m for b in _bullets(sections.get(OVERVIEW, "")) if (m := _PAYG.match(b))]
    if len(found) != 1:
        raise CollectError(f"tavily: {len(found)} 'Pay-as-you-go: $N per credit' lines under {OVERVIEW!r}, "
                           "expected one; the price per credit is unknown")
    return Decimal(found[0].group(1))


def _check_plan_table(text: str, price: Decimal) -> None:
    """The plans table's "Pay as you go" row must agree with the bullet."""
    tables = [t for t in md_tables(text) if t.heading == OVERVIEW]
    if len(tables) != 1:
        raise CollectError(f"tavily: {len(tables)} tables under {OVERVIEW!r}, expected one")
    table = tables[0]
    if [_norm(h) for h in table.header] != PLAN_COLUMNS:
        raise CollectError(f"tavily: plan table columns changed: {table.header}")
    rows = [r for r in table.rows if _norm(r[0]) in ("pay as you go", "pay-as-you-go")]
    if len(rows) != 1:
        raise CollectError(f"tavily: {len(rows)} 'Pay as you go' rows in the plan table, expected one")
    m = re.fullmatch(r"\$" + _AMOUNT, clean(rows[0][3]))
    if not m or Decimal(m.group(1)) != price:
        raise CollectError(f"tavily: the plan table's pay-as-you-go price {rows[0][3]!r} doesn't match "
                           f"${price} per credit")


def _call_notes(text: str, sections: dict[str, str], warnings: list[str]) -> list[str]:
    """The credits each call uses, one note per bullet or table row, prefixed by its call."""
    titles = _subsections(text, COSTS)
    if not titles:
        raise CollectError(f"tavily: no subsections under {COSTS!r}; the credits per call are unknown")
    tables = [t for t in md_tables(text) if len(t.headings) >= 2 and t.headings[-2:-1] == [COSTS]]
    notes: list[str] = []
    for title in titles:
        call = re.sub(r"^Tavily\s+", "", title)
        found = [f"{call}: {b}" for b in _bullets(sections.get(title, ""))
                 if re.search(r"\bcredits?\b|\bcost\b", b, re.I)]
        for table in (t for t in tables if t.heading == title):
            for row in table.rows:
                cells = [clean(c) for c in row]
                for header, cell in zip(table.header[1:], cells[1:], strict=False):
                    found.append(f"{call} ({clean(header)}): {cells[0]}: {cell}")
        if not found:
            warnings.append(f"tavily: {title!r} names no credit costs this collector can read")
        notes += found
    return notes


def _subsections(text: str, parent: str) -> list[str]:
    """The titles of the level-3 headings under the level-2 heading `parent`."""
    out, inside = [], False
    for line in text.splitlines():
        if m := re.match(r"^(#{1,6})\s+(.*)$", line):
            level, title = len(m.group(1)), clean(m.group(2))
            if level <= 2:
                inside = title == parent
            elif inside and level == 3:
                out.append(title)
    return out


def parse(body: bytes) -> CollectResult:
    """The credits page -> one rate card, priced per credit, with the credits per call as notes."""
    text = body.decode("utf-8")
    sections = md_sections(text)
    warnings: list[str] = []
    price = _payg_price(sections)
    _check_plan_table(text, price)
    notes = ["Pay-as-you-go price per credit. Monthly plans and the free monthly credits aren't usage prices "
             "and aren't represented. Send the credits a call used (the API's usage.credits) as `credits`."]
    notes += _call_notes(text, sections, warnings)

    for title, section in sections.items():
        if title != OVERVIEW and re.search(r"\$\s*\d", section.replace("\\$", "$")):
            warnings.append(f"tavily: section {title!r} quotes prices this collector doesn't represent")
    model = Model(
        id=MODEL_ID,
        provider_id=PROVIDER_ID,
        name="Tavily API credits",
        description=None,
        context_window=None,
        deprecated=False,
        price_comments=None,
        match=None,
        entries=[PriceEntry(None, {"credits": Price(price)}, "unknown", ID)],
        variants=[],
        aliases=[],
        source=ID,
        source_url=CREDITS_URL,
        notes=notes,
    )
    return CollectResult(models=[model], warnings=warnings)
