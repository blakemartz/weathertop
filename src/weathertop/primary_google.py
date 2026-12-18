"""Google's own price pages: the Gemini Developer API and Vertex AI ("Gemini Enterprise Agent Platform").

GeminiApiCollector ("gemini-api-docs", provider "google") reads the Gemini API pricing page. It moved from
ai.google.dev/gemini-api/docs/pricing to aistudio.google.com/docs/pricing; the `.md.txt` variant is preferred
and the HTML page is the fallback (it renders its tables in the browser now, so it holds none). The markdown
has raw HTML tables, each after a bare line naming its tier; the Markdoc layout (`{% tab %}`, `{% table %}`)
and the pipe tables of archived ai.google.dev copies parse too. Prices "through <date>" / "starting <date>"
become published, scheduled entries.

VertexCollector ("vertex-docs", provider "google-vertex") reads two server-rendered pages: the Google models
(cloud.google.com/model-garden/pricing, h2 per family, tabs Standard / Priority / Batch / Flex/Batch) and the
partner models (cloud.google.com/model-garden/partner-models/pricing), of which only Anthropic's Claude
section is used (region tabs; Global is the base price, the first non-global region the regional variant).
Other partners (Grok, DeepSeek, Llama, ...), Provisioned Throughput, tuning and per-image/per-second media
models are skipped with a warning.

The preferred future source for Vertex is the Cloud Billing Catalog API (services/{id}/skus, needs a GCP API
key): machine-readable SKUs with effective times instead of footnoted HTML tables.

Page conventions mapped here (see collector.py for the shared ones):
- Global endpoint price = the base price; Non-global = variant {"region": "regional"}.
- Gemini "Flex/Batch" tabs give both {"processing": "batch"} and {"service_tier": "flex"}.
- Prices "through <date>" are current; "starting <date>" are further entries with basis "published".
- Context cache storage is per 1M tokens per hour (cache_storage_mtok_hours); Vertex lists it per token-hour.
"""

from __future__ import annotations

import gzip
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from html.parser import HTMLParser

from .catalog import Model, Price, PriceEntry, PriceSet, Tier, Variant
from .collector import CollectError, CollectResult, Fetch
from .parsing import clean, dates_in, money, number

GEMINI_API_MD_URL = "https://aistudio.google.com/docs/pricing.md.txt"
GEMINI_API_HTML_URL = "https://aistudio.google.com/docs/pricing"
VERTEX_URL = "https://cloud.google.com/model-garden/pricing"
VERTEX_PARTNER_URL = "https://cloud.google.com/model-garden/partner-models/pricing"

BATCH = (("processing", "batch"),)
FLEX = (("service_tier", "flex"),)
PRIORITY = (("service_tier", "priority"),)
REGIONAL = (("region", "regional"),)
STANDARD: tuple[tuple[str, str], ...] = ()

When = tuple[tuple[str, str], ...]  # a variant's `when`, as sorted items (hashable)

_DATE_QUALIFIER = re.compile(
    r"\(?\s*\b(through|starting)\s+((?:January|February|March|April|May|June|July|August|September|October|"
    r"November|December)\s+\d{1,2},\s*\d{4})\s*\)?",
    re.I,
)
_TOLERANCE = Decimal("0.006")  # prices on the pages are rounded to the cent (or a tenth of one)


# ---- shared helpers ------------------------------------------------------------------------------------


def _text(body: bytes) -> str:
    if body[:2] == b"\x1f\x8b":  # a gzip body the fetcher didn't decode (archive.org raw copies)
        body = gzip.decompress(body)
    return body.decode("utf-8", errors="replace")


def _scaled(value: Decimal, factor: int) -> Decimal:
    """value * factor without trailing zeros or exponent notation: 0.0000045 * 1e6 -> 4.5."""
    out = value * factor
    return out.quantize(Decimal(1)) if out == out.to_integral_value() else out.normalize()


class _Prices:
    """Accumulates prices per model id, `when` and start date; the first value for a slot wins."""

    def __init__(self, warnings: list[str]) -> None:
        self.cards: dict[str, dict[tuple[When, date | None], PriceSet]] = {}
        self.names: dict[str, str] = {}
        self.notes: dict[str, list[str]] = {}
        self.warnings = warnings

    def set(self, model_id: str, when: When, start: date | None, key: str, price: Price, where: str) -> None:
        card = self.cards.setdefault(model_id, {}).setdefault((tuple(sorted(when)), start), {})
        old = card.get(key)
        if old is None:
            card[key] = price
        elif old != price:
            self.warnings.append(
                f"{where}: conflicting {key} for {model_id} {dict(when) or 'standard'}"
                f"{f' from {start}' if start else ''}: {_fmt(old)} vs {_fmt(price)}, kept the first"
            )

    def note(self, model_id: str, text: str) -> None:
        notes = self.notes.setdefault(model_id, [])
        if text not in notes:
            notes.append(text)

    def build(self, model_id: str, provider_id: str, source: str, url: str) -> Model | None:
        cards = dict(self.cards.get(model_id, {}))
        notes = list(self.notes.get(model_id, []))
        std = cards.get((STANDARD, None), {})
        if not any(k.endswith("_mtok") for k in std) and (REGIONAL, None) in cards:
            cards[(STANDARD, None)] = {**cards.pop((REGIONAL, None)), **std}
            notes.append("Only non-global (regional) prices are published; they are used as the base price.")
        if (STANDARD, None) not in cards:
            self.warnings.append(f"{model_id}: no current standard price on the page, skipped")
            return None
        entries = [
            PriceEntry(start, prices, "unknown" if start is None else "published", source)
            for start, prices in _cumulative(cards, STANDARD)
        ]
        whens = sorted({w for w, _ in cards if w != STANDARD}, key=lambda w: (-len(w), w))
        variants: list[Variant] = []
        for when in whens:
            dated = _cumulative(cards, when)
            for start, prices in reversed(dated):  # latest first: the first matching variant wins
                variants.append(
                    Variant(dict(when), prices, start, "unknown" if start is None else "published", source)
                )
        return Model(
            id=model_id,
            provider_id=provider_id,
            name=self.names.get(model_id),
            description=None,
            context_window=None,
            deprecated=False,
            price_comments=None,
            match=None,
            entries=entries,
            variants=variants,
            aliases=[],
            source=source,
            source_url=url,
            notes=notes,
        )


def _cumulative(cards: dict[tuple[When, date | None], PriceSet], when: When) -> list[tuple[date | None, PriceSet]]:
    """The card for `when` at each of its start dates, each dated card on top of the ones before it."""
    starts = sorted((d for w, d in cards if w == when), key=lambda d: d or date.min)
    out: list[tuple[date | None, PriceSet]] = []
    acc: PriceSet = {}
    for start in starts:
        acc = {**acc, **cards[(when, start)]}
        out.append((start, dict(acc)))
    return out


def _fmt(price: Price) -> str:
    if not price.tiers:
        return f"${price.base}"
    return f"${price.base} (" + ", ".join(f">{t.start}: ${t.price}" for t in price.tiers) + ")"


def _close(a: Decimal, b: Decimal) -> bool:
    return abs(a - b) <= _TOLERANCE


def _check_ratio(model: Model, when: dict[str, str], other: dict[str, str] | None, factor: Decimal,
                 label: str, keys: tuple[str, ...], warnings: list[str]) -> None:
    """Warn where the `when` variant's price isn't `factor` x the `other` context's (standard if None)."""
    ref = dict(model.entries[0].prices)
    if other:  # compare like with like: only keys the `other` variant prices itself
        ref = {}
        for variant in model.variants:
            if variant.when == other and variant.start_date is None:
                ref.update(variant.prices)
    for variant in model.variants:
        if variant.when != when or variant.start_date is not None:
            continue
        for key in keys:
            got, base = variant.prices.get(key), ref.get(key)
            if got is None or base is None:
                continue
            if not _close(got.base, base.base * factor):
                warnings.append(
                    f"{model.id}: {label} {key} is ${got.base}, expected ~${_scaled(base.base * factor, 1)} "
                    f"({factor} x ${base.base}); kept the page's value"
                )


# ---- HTML walk (both Vertex pages, the Gemini API HTML page) -----------------------------------------


class _Walker(HTMLParser):
    """Flattens a page into events, in document order:
    ("h", level, text), ("tab", id, label), ("panel", labelled_by), ("table", rows), ("code", text) for
    <em><code> outside tables, ("text", text) for other text outside tables. Script/style/svg are skipped,
    as are <sup> footnote markers inside tables and headings."""

    _SKIP = {"script", "style", "svg", "noscript", "template"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.events: list[tuple] = []
        self._skip = 0
        self._sup = 0
        self._heading: tuple[str, list[str]] | None = None
        self._tab: tuple[str | None, str | None, list[str]] | None = None
        self._tables: list[dict] = []
        self._em = 0
        self._code: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag in self._SKIP:
            self._skip += 1
            return
        if self._skip:
            return
        if tag == "sup":
            self._sup += 1
        if re.fullmatch(r"h[1-4]", tag) and not self._tables:
            self._heading = (tag, [])
        elif tag == "button" and a.get("role") == "tab":
            self._tab = (a.get("id"), a.get("track-metadata-eventdetail"), [])
        if a.get("role") == "tabpanel":
            self.events.append(("panel", a.get("aria-labelledby")))
        if tag == "table":
            self._tables.append({"rows": [], "row": None, "cell": None})
        elif self._tables:
            t = self._tables[-1]
            if tag == "tr":
                t["row"] = []
            elif tag in ("td", "th") and t["row"] is not None:
                t["cell"] = []
            elif tag in ("br", "p", "li", "div") and t["cell"] is not None:
                t["cell"].append(" ")
        elif tag == "em":
            self._em += 1
        elif tag == "code" and self._em:
            self._code = []
        elif tag in ("br", "p", "li") and self._heading is None:
            self.events.append(("text", "\n"))

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP:
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if tag == "sup":
            self._sup = max(0, self._sup - 1)
        if self._heading is not None and tag == self._heading[0]:
            self.events.append(("h", int(tag[1]), _norm("".join(self._heading[1]))))
            self._heading = None
        elif tag == "button" and self._tab is not None:
            tab_id, label, text = self._tab
            self.events.append(("tab", tab_id, _norm(label or "".join(text))))
            self._tab = None
        elif tag == "table" and self._tables:
            t = self._tables.pop()
            self.events.append(("table", t["rows"]))
        elif self._tables:
            t = self._tables[-1]
            if tag in ("td", "th") and t["cell"] is not None and t["row"] is not None:
                t["row"].append(_norm("".join(t["cell"])))
                t["cell"] = None
            elif tag == "tr" and t["row"] is not None:
                if t["row"]:
                    t["rows"].append(t["row"])
                t["row"] = None
        elif tag == "em":
            self._em = max(0, self._em - 1)
        elif tag == "code" and self._code is not None:
            self.events.append(("code", _norm("".join(self._code))))
            self._code = None

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if self._tab is not None:
            self._tab[2].append(data)
        if self._heading is not None:
            if not self._sup:
                self._heading[1].append(data)
            return
        if self._tables:
            cell = self._tables[-1]["cell"]
            if cell is not None and not self._sup:
                cell.append(data)
            return
        if self._code is not None:
            self._code.append(data)
        if data.strip():
            self.events.append(("text", data))


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _walk(text: str) -> list[tuple]:
    w = _Walker()
    w.feed(text)
    w.close()
    return w.events


@dataclass
class _Section:
    title: str
    ids: list[str] = field(default_factory=list)
    tables: list[tuple[str | None, str | None, list[list[str]]]] = field(default_factory=list)  # (tab, h3, rows)
    text: list[str] = field(default_factory=list)

    @property
    def body(self) -> str:
        return re.sub(r"[ \t]+", " ", "".join(self.text))


def _html_sections(events: list[tuple], top_level: int = 2) -> list[_Section]:
    """Groups the events by heading of `top_level` (h1 counts too): tables keep their tab and h3."""
    sections: list[_Section] = []
    tabs: dict[str | None, str] = {}
    tab: str | None = None
    h3: str | None = None
    for ev in events:
        kind = ev[0]
        if kind == "h" and ev[1] <= top_level:
            sections.append(_Section(ev[2]))
            tab, h3 = None, None
        elif not sections:
            continue
        elif kind == "h":
            h3, tab = ev[2], None
        elif kind == "tab":
            tabs[ev[1]] = ev[2]
        elif kind == "panel":
            tab = tabs.get(ev[1])
        elif kind == "table":
            sections[-1].tables.append((tab, h3, ev[1]))
        elif kind == "code":
            if not sections[-1].tables and h3 is None:
                sections[-1].ids.append(ev[1])
        elif kind == "text":
            sections[-1].text.append(ev[1])
    return sections


# ---- Gemini Developer API -----------------------------------------------------------------------------

_GEMINI_TIERS: dict[str, When | None] = {
    "standard": STANDARD,
    "batch": BATCH,
    "flex": FLEX,
    "priority": PRIORITY,
}


_MARKDOC_SUP = re.compile(r"\{%\s*sup\s*%\}.*?\{%\s*/sup\s*%\}", re.S)  # footnote markers
_MARKDOC_TAG = re.compile(r"\{%.*?%\}", re.S)
_MARKDOC_TAB = re.compile(r'\{%\s*tab\s+title="([^"]*)"\s*%\}')
_ANCHOR = re.compile(r"\s*\{#[^}]*\}\s*$")  # a heading's `{#id}`
_LABEL = re.compile(r"[A-Z][A-Za-z]+(?: [A-Za-z]+){0,2}")  # a bare tab label line: "Standard", "Flex"


def _untag(text: str) -> str:
    """Markdoc tags out of a line: `{% sup %}*{% /sup %}` with its marker, then any other `{% ... %}`."""
    return _MARKDOC_TAG.sub("", _MARKDOC_SUP.sub("", text))


def _markdoc_table(lines: list[str], i: int) -> tuple[list[list[str]], int]:
    """A Markdoc `{% table %}` starting at line i: rows split by `---`, cells are `* ...` items (continuation
    lines join the cell above). Returns the rows and the index after `{% /table %}`."""
    rows: list[list[str]] = []
    row: list[str] = []
    i += 1
    while i < len(lines) and not re.match(r"\s*\{%\s*/table\s*%\}", lines[i]):
        s = lines[i].strip()
        if s == "---":
            if row:
                rows.append(row)
            row = []
        elif s == "*" or s.startswith("* "):
            row.append(s[1:].strip())
        elif s and row:
            row[-1] += " " + s
        i += 1
    if row:
        rows.append(row)
    return [[clean(_untag(c)) for c in r] for r in rows], i + 1


def _md_sections(text: str) -> list[_Section]:
    """The markdown page as sections: `## Model`, its `*[\\`id\\`]*` line, the tier and its tables.

    Three layouts parse:
    - raw HTML `<table>` blocks, each after a bare line naming its tier ("Standard", "Batch"), and headings
      with `{#id}` anchors (aistudio.google.com's `.md.txt`);
    - Markdoc: `{% tab title="Tier" %}` and `{% table %}` blocks of `* cell` items;
    - `### Tier` headings and pipe tables (archived ai.google.dev copies)."""
    sections: list[_Section] = []
    h3: str | None = None
    label: str | None = None  # the last bare label line since the last heading or table: an HTML table's tier
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("## "):
            sections.append(_Section(clean(_untag(_ANCHOR.sub("", line[3:])))))
            h3 = label = None
        elif line.startswith("### "):
            h3, label = clean(_untag(_ANCHOR.sub("", line[4:]))), None
        elif line.strip().lower() == "<table>":
            end = next((j for j in range(i + 1, len(lines)) if lines[j].strip().lower() == "</table>"), None)
            if end is None:
                raise CollectError(f"Gemini API pricing: a <table> at line {i + 1} has no </table>")
            rows = next((ev[1] for ev in _walk("\n".join(lines[i:end + 1])) if ev[0] == "table"), [])
            if sections and rows:
                sections[-1].tables.append((None, label or h3, [[clean(c) for c in r] for r in rows]))
            label = None
            i = end + 1
            continue
        elif _LABEL.fullmatch(line.strip()) and not line.startswith((" ", "\t")):
            label = line.strip()
            if sections:
                sections[-1].text.append(label + "\n")
        elif tab := _MARKDOC_TAB.search(line):
            h3 = tab.group(1).strip()
        elif re.match(r"\s*\{%\s*/tabs\s*%\}", line):
            h3 = None
        elif re.match(r"\s*\{%\s*table\s*%\}", line):
            rows, i = _markdoc_table(lines, i)
            if sections and rows:
                sections[-1].tables.append((None, h3, rows))
            continue
        elif sections and line.lstrip().startswith("|") and i + 1 < len(lines) and re.match(
            r"^\s*\|?\s*:?-{2,}", lines[i + 1]
        ):
            rows = [_md_row(line)]
            i += 2
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(_md_row(lines[i]))
                i += 1
            sections[-1].tables.append((None, h3, rows))
            continue
        elif sections:
            sec = sections[-1]
            if not sec.ids and not sec.tables and h3 is None and line.lstrip().startswith("*") and "`" in line:
                sec.ids = re.findall(r"`([^`]+)`", line)
            else:
                sec.text.append(clean(_untag(line)) + "\n")
        i += 1
    return sections


def _md_row(line: str) -> list[str]:
    line = line.strip().removeprefix("|")
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    # parsing.clean() strips '<...>' as a tag before it unescapes '\<', so '\<= 200k ... \>' would vanish.
    line = line.replace("\\<", "&lt;").replace("\\>", "&gt;")
    return [clean(c) for c in re.split(r"(?<!\\)\|", line)]


def _strip_marks(text: str) -> str:
    """Drop footnote markers (`^*^`, `^**^`, stray `*`) and emoji."""
    text = re.sub(r"\^[^^\s]*\^", "", text)
    text = text.replace("*", "")
    text = "".join(ch for ch in text if unicodedata.category(ch) != "So")
    return _norm(text)


@dataclass
class _Quote:
    key: str
    amount: Decimal
    start: date | None = None
    tier_start: int | None = None  # None: the base (or only) price; else applies above this many tokens


_MODALITIES = ("text", "image", "video", "audio")


def _mods(text: str) -> set[str]:
    return {m for m in _MODALITIES if re.search(rf"\b{m}s?\b", text)}


def _modal_keys(direction: str, mods: set[str]) -> list[str]:
    """input/output/cache_read/cache_write + modalities -> price keys ('text' or none means the plain key)."""
    if not mods or "text" in mods:
        return {"input": ["input_mtok"], "output": ["output_mtok"], "cache_read": ["cache_read_mtok"],
                "cache_write": ["cache_write_mtok"]}[direction]
    if direction in ("input", "output"):
        return [f"{direction}_{m}_mtok" for m in sorted(mods)]
    suffix = direction.split("_")[1]
    return [f"cache_{m}_{suffix}_mtok" for m in sorted(mods)]


def _gemini_cell(kind: str, label_mods: set[str], cell: str, notes: list[str]) -> list[_Quote]:
    """One 'Paid Tier' cell: '$2.00, prompts <= 200k tokens $4.00, prompts > 200k tokens', '$0.75 (text) $3.00
    or $0.005/min (audio)', '$0.75 through December 31, 2026. $1.50 starting January 1, 2027.', ..."""
    text = _strip_marks(cell)
    text = re.sub(r"\s*\bor\s+\$[0-9.,]+\s*/\s*min\b", "", text)  # '$3.00 or $0.005/min (audio)'
    matches = list(re.finditer(r"\$\s*([0-9][0-9,]*(?:\.[0-9]+)?)", text))
    quotes: list[_Quote] = []
    for n, m in enumerate(matches):
        amount = Decimal(m.group(1).replace(",", ""))
        rest = text[m.end(): matches[n + 1].start() if n + 1 < len(matches) else len(text)]
        lead = rest.lstrip(" ,")
        start = None
        if dq := _DATE_QUALIFIER.search(rest):
            start = dates_in(dq.group(2))[0] if dq.group(1).lower() == "starting" else None
        if "per hour" in rest:
            quotes.append(_Quote("cache_storage_mtok_hours", amount, start))
            continue
        if re.match(r"(per|/)\s*1,000(?![,\d])", lead):
            if kind == "grounding":
                quotes.append(_Quote("web_searches_kcount", amount, start))
            continue
        if kind == "grounding":
            continue
        if re.match(r"(per\b|/)", lead):  # per image / per 10s audio / per second: not a token price
            continue
        if amount < Decimal("0.01"):  # '$0.0006 (image)' is a per-image price in a per-token table
            notes.append(f"Unrepresented per-unit price: ${amount} {_norm(rest)[:60]}")
            continue
        tier_start = None
        if t := re.search(r"prompts\s*>\s*([0-9.]+\s*[kKmM]?)", rest):
            tier_start = int(number(t.group(1)) or 0)
        qualifier = re.search(r"\(([^)$]*)\)", rest)
        mods = _mods(qualifier.group(1).lower()) if qualifier else set()
        if qualifier and "caching" in qualifier.group(1).lower():
            mods = set()
        mods = mods or label_mods
        for key in _modal_keys(kind, mods):
            quotes.append(_Quote(key, amount, start, tier_start))
    if not quotes and kind != "grounding" and "$" in text:
        notes.append(f"{kind.capitalize()} price not per token, not represented: {text[:160]}")
    if m := re.search(r"[A-Z][^.$]*\bnot supported\b[^.]*\.?", text):
        notes.append(m.group(0))
    return quotes


def _gemini_row_kind(label: str) -> tuple[str | None, set[str]]:
    lab = label.lower()
    if "grounding with google search" in lab or "grounding with google web" in lab:
        return "grounding", set()
    if lab.startswith("context caching (storage)"):
        return "storage", set()
    if lab.startswith("context caching"):
        return "cache_read", set()
    if "input price" in lab:
        return "input", _mods(lab.replace("input price", ""))
    if "output price" in lab:
        return "output", _mods(lab.replace("output price", "").replace("including thinking", ""))
    return None, set()


def _prices_from_quotes(quotes: list[_Quote]) -> dict[date | None, PriceSet]:
    """Quotes -> {start: {key: Price}}, tier quotes folded into their base price."""
    by_start: dict[date | None, dict[str, tuple[Decimal | None, list[Tier]]]] = {}
    for q in quotes:
        slot = by_start.setdefault(q.start, {})
        base, tiers = slot.get(q.key, (None, []))
        if q.tier_start is None:
            if base is None:
                base = q.amount
        else:
            tiers = [*tiers, Tier(q.tier_start, q.amount)]
        slot[q.key] = (base, tiers)
    # A dated tier price ("$4.00 > 200k starting ...") without its own base keeps the current base.
    out: dict[date | None, PriceSet] = {}
    for start, slot in by_start.items():
        for key, (base, tiers) in slot.items():
            if base is None:
                continue
            tiers = sorted({t.start: t for t in tiers if t.price != base}.values(), key=lambda t: t.start)
            out.setdefault(start, {})[key] = Price(base, tuple(tiers))
    return out


def parse_gemini_api(body: bytes, url: str = GEMINI_API_MD_URL, source: str = "gemini-api-docs") -> CollectResult:
    """The Gemini API pricing page (markdown `.md.txt` or the HTML page) -> models with variants."""
    text = _text(body)
    stripped = text.lstrip()
    if stripped.startswith("<") or "<html" in text[:2000].lower():
        sections = _html_sections(_walk(text))
    else:
        sections = _md_sections(text)
    paid_tables = [t for s in sections for t in s.tables if t[2] and any("paid tier" in h.lower() for h in t[2][0])]
    if not paid_tables:
        raise CollectError("Gemini API pricing: no 'Paid Tier' tables (not the pricing page, or the layout changed)")

    warnings: list[str] = []
    acc = _Prices(warnings)
    skipped_tiers: dict[str, list[str]] = {}
    not_per_token: list[str] = []
    unknown_rows: set[str] = set()
    model_ids: list[str] = []
    for sec in sections:
        ids = [i.strip().lower() for i in sec.ids if re.fullmatch(r"[a-z0-9][a-z0-9.\-]*", i.strip().lower())]
        if not ids:
            continue
        name = _strip_marks(sec.title)
        found = False
        for _tab, h3, rows in sec.tables:
            tier = (h3 or "Standard").strip()
            when = _GEMINI_TIERS.get(tier.lower())
            if when is None:
                skipped_tiers.setdefault(tier, []).append(ids[0])
                continue
            header = rows[0] if rows else []
            paid = next((i for i, h in enumerate(header) if "paid tier" in h.lower()), None)
            if paid is None:
                continue
            if "1m tokens" not in header[paid].lower():
                not_per_token.append(ids[0])
                continue
            notes: list[str] = []
            quotes: list[_Quote] = []
            for row in rows[1:]:
                if len(row) <= paid:
                    continue
                kind, label_mods = _gemini_row_kind(row[0])
                if kind is None:
                    if not row[0].lower().startswith("used to improve") and "maps" not in row[0].lower():
                        unknown_rows.add(row[0])
                    continue
                if kind == "storage":
                    kind = "cache_read"
                quotes += _gemini_cell(kind, label_mods, row[paid], notes)
                if kind == "grounding" and when == STANDARD and "$" in row[paid]:
                    notes.append(f"Grounding with Google Search: {_strip_marks(row[paid])}")
            for start, prices in _prices_from_quotes(quotes).items():
                for key, price in prices.items():
                    for model_id in ids:
                        acc.set(model_id, when, start, key, price, f"gemini-api {model_id} {tier}")
            for model_id in ids:
                for n in notes:
                    acc.note(model_id, n)
            found = True
        if not found:
            continue
        body_text = sec.body
        for model_id in ids:
            acc.names[model_id] = name
            if model_id not in model_ids:
                model_ids.append(model_id)
            if len(ids) > 1:
                acc.note(model_id, f"Priced together with {', '.join(i for i in ids if i != model_id)}.")
        if m := re.search(r"deprecated[^.]*?shut down on ((?:January|February|March|April|May|June|July|August|"
                          r"September|October|November|December) \d{1,2}, \d{4})", body_text):
            for model_id in ids:
                acc.note(model_id, f"Deprecated; shut down on {m.group(1)}.")

    if skipped_tiers:
        warnings.append("Gemini API: skipped tiers we don't model: " + "; ".join(
            f"{t} ({', '.join(ids)})" for t, ids in skipped_tiers.items()))
    if not_per_token:
        warnings.append(f"Gemini API: not priced per token, skipped: {', '.join(not_per_token)}")
    if unknown_rows:
        warnings.append(f"Gemini API: unrecognised rows ignored: {', '.join(sorted(unknown_rows))}")
    models = []
    for model_id in model_ids:
        model = acc.build(model_id, "google", source, url)
        if model is None:
            continue
        for n in model.notes:
            if n.startswith("Deprecated; shut down on "):
                model.deprecated = True
                model.retires_on = dates_in(n)[0]
        models.append(model)
    return CollectResult(models=models, warnings=warnings)


class GeminiApiCollector:
    id = "gemini-api-docs"
    provider_id = "google"
    urls = [GEMINI_API_MD_URL, GEMINI_API_HTML_URL]
    min_models = 15

    async def collect(self, fetch: Fetch) -> CollectResult:
        errors: list[str] = []
        for url in self.urls:
            try:
                body = await fetch(url)
            except Exception as e:  # any fetch failure: try the other format
                errors.append(f"{url}: {e}")
                continue
            try:
                result = parse_gemini_api(body, url, self.id)
            except CollectError as e:
                errors.append(f"{url}: {e}")
                continue
            if len(result.models) < self.min_models:
                errors.append(f"{url}: only {len(result.models)} models parsed (expected >= {self.min_models})")
                continue
            return result
        raise CollectError("Gemini API pricing: " + "; ".join(errors))


# ---- Vertex: Google models ----------------------------------------------------------------------------

_VERTEX_TABS: dict[str, list[When] | None] = {
    "standard": [STANDARD],
    "standard model": [STANDARD],
    "token-based pricing": [STANDARD],
    "priority": [PRIORITY],
    "batch": [BATCH],
    "flex": [FLEX],
    "flex/batch": [BATCH, FLEX],
    "modality-based pricing": None,  # reference conversions of the token prices
    "deferred": None,
}
_VERTEX_SKIP = re.compile(
    r"Provisioned Throughput|Model Tuning|CodeMender|AlphaEvolve|AlphaGenome|Translation|code completion|"
    r"Imagen|Veo|Lyria|Gemini 1\.5|Partner models",
    re.I,
)
_META_COLUMNS = ("type", "region", "request type", "feature", "description", "method", "usage", "input", "output")


def _split_names(cell: str) -> list[str]:
    """'A (Starting December 1, 2026), B' -> ['A (Starting December 1, 2026)', 'B']: commas outside
    parentheses that are followed by a letter."""
    parts, depth, cur = [], 0, ""
    for i, ch in enumerate(cell):
        depth += ch == "("
        depth -= ch == ")"
        if ch == "," and depth <= 0 and re.match(r"\s*[A-Za-z]", cell[i + 1:]):
            parts.append(cur)
            cur = ""
            continue
        cur += ch
    parts.append(cur)
    out = []
    for p in parts:
        out += re.split(r"\s+and\s+(?=[A-Z])", p)
    return [p.strip() for p in out if p.strip()]


@dataclass
class _Name:
    display: str
    id: str
    start: date | None
    starred: bool


def _vertex_names(cell: str) -> list[_Name]:
    names = []
    for part in _split_names(re.sub(r"\[\d+\]", "", cell)):
        starred = "*" in part
        start = None
        if dq := _DATE_QUALIFIER.search(part):
            start = dates_in(dq.group(2))[0] if dq.group(1).lower() == "starting" else None
            part = part[: dq.start()] + part[dq.end():]
        display = _norm(part.replace("*", ""))
        bare = _norm(re.sub(r"\([^)]*\)", "", display))
        bare = re.sub(r"\s+API$", "", bare, flags=re.I)
        model_id = re.sub(r"[^a-z0-9.]+", "-", bare.lower()).strip("-")
        if model_id:
            names.append(_Name(display, model_id, start, starred))
    return names


def _vertex_type(cell: str) -> tuple[str, set[str]] | None:
    t = re.sub(r"\[\d+\]|\*", "", cell.lower())
    t = t.replace("(response and reasoning)", "")
    if any(x in t for x in ("$/", "tuning", "training", "blended")):
        return None
    if "cache hit" in t or "cached" in t:
        return "cache_read", set()
    if "output" in t:
        return "output", _mods(t.replace("output", ""))
    if "input" in t:
        return "input", _mods(t.replace("input", ""))
    return None


@dataclass
class _Column:
    index: int
    kind: str  # main, cache_read, cache_write
    upper: int | None  # the tier start for a '> 200K' column
    batch: bool  # a 'with Batch API' column
    scale: int  # 1000 for per-1,000 columns


def _vertex_columns(header: list[str]) -> list[_Column]:
    cols = []
    for i, h in enumerate(header):
        hl = h.lower()
        if i == 0 or hl.strip() in _META_COLUMNS or not hl.strip():
            continue
        kind = "main"
        if "cache write" in hl:
            kind = "cache_write"
        elif "cache read" in hl or "cached" in hl or "ched input" in hl:
            kind = "cache_read"
        upper = None
        if m := re.search(r"(?<![<=])>\s*([0-9.]+\s*[kKmM])", h):
            upper = int(number(m.group(1)) or 0)
        scale = 1000 if re.search(r"1,000 count|/\s*1k\b", hl) else 1
        cols.append(_Column(i, kind, upper, "with batch api" in hl, scale))
    return cols


def _cell_amount(cell: str, scale: int) -> Decimal | None:
    if re.search(r"/\s*1(?:,000)?\s+count", cell):  # per character / per second / per image: not tokens
        return None
    value = money(cell)
    return value if value is None or scale == 1 else _scaled(value, scale)


def parse_vertex_google(body: bytes, url: str = VERTEX_URL, source: str = "vertex-docs") -> CollectResult:
    """cloud.google.com/model-garden/pricing -> Gemini (and Gemma) models on Vertex."""
    text = _text(body)
    sections = _html_sections(_walk(text))
    titles = [s.title for s in sections]
    model_tables = [t for s in sections for t in s.tables
                    if t[2] and t[2][0] and t[2][0][0].lower().startswith("model")
                    and any(h.lower() == "type" for h in t[2][0])]
    tab_labels = {(t[0] or "").lower() for s in sections for t in s.tables}
    if not any(re.fullmatch(r"Gemini \d", t) for t in titles) or not model_tables or not (
        tab_labels & {"standard", "standard model"}
    ):
        raise CollectError("Vertex pricing: Gemini family sections / Standard tabs / Model|Type tables not found")

    warnings: list[str] = []
    acc = _Prices(warnings)
    skipped: dict[str, None] = {}
    other_names: set[str] = set()
    skipped_tabs: set[str] = set()
    order: list[str] = []
    for sec in sections:
        if _VERTEX_SKIP.search(sec.title):
            if sec.tables:
                skipped[sec.title] = None
            continue
        if "cache storage" in sec.title.lower():
            _vertex_cache_storage(sec, acc, warnings)
            continue
        section_ids: list[str] = []
        promo = "Promotional pricing" in sec.body
        cw_date = None
        if m := re.search(r"(\*+)\s*Pricing for cache write effective ([A-Z][a-z]+ \d{1,2},\s*\d{4})", sec.body):
            cw_date = (m.group(1), dates_in(m.group(2))[0])
        for tab, h3, rows in sec.tables:
            if h3 and _VERTEX_SKIP.search(h3):
                skipped[h3] = None
                continue
            header = rows[0] if rows else []
            if header and header[0].lower().startswith("feature"):
                _vertex_grounding(sec, rows, section_ids, acc)
                continue
            if not header or not header[0].lower().startswith("model") or "type" not in [h.lower() for h in header]:
                continue
            whens = _VERTEX_TABS.get((tab or "standard").lower(), "unknown")
            if whens is None or whens == "unknown":
                skipped_tabs.add(f"{sec.title}: {tab}")
                continue
            ids = _vertex_table(sec.title, header, rows[1:], whens, cw_date, promo, acc, other_names)
            section_ids += [i for i in ids if i not in section_ids]
        order += [i for i in section_ids if i not in order]

    if skipped:
        warnings.append(f"Vertex: skipped sections (not per-token, or not list prices): {', '.join(skipped)}")
    if skipped_tabs:
        warnings.append(f"Vertex: skipped tabs: {', '.join(sorted(skipped_tabs))}")
    if other_names:
        warnings.append(f"Vertex: skipped non-Gemini/Gemma rows: {', '.join(sorted(other_names))}")
    models = []
    for model_id in order:
        model = acc.build(model_id, "google-vertex", source, url)
        if model is None:
            continue
        std = model.entries[0].prices
        if "input_mtok" not in std and not any(k.startswith("input_") for k in std):
            warnings.append(f"{model_id}: no input price on the page")
        if not any(k.startswith("output_") for k in std) and "embedding" not in model_id:
            warnings.append(f"{model_id}: no output price on the page")
        _check_ratio(model, {"region": "regional"}, None, Decimal("1.1"), "regional",
                     ("input_mtok", "output_mtok", "cache_read_mtok"), warnings)
        models.append(model)
    return CollectResult(models=models, warnings=warnings)


def _vertex_table(title: str, header: list[str], rows: list[list[str]], whens: list[When],
                  cw_date: tuple[str, date] | None, promo: bool, acc: _Prices, other_names: set[str]) -> list[str]:
    hl = [h.lower() for h in header]
    i_type = hl.index("type")
    i_region = hl.index("region") if "region" in hl else None
    i_req = hl.index("request type") if "request type" in hl else None
    cols = _vertex_columns(header)
    model_cell = type_cell = region_cell = ""
    ids: list[str] = []
    for row in rows:
        row = row + [""] * (len(header) - len(row))
        model_cell = row[0] or model_cell
        type_cell = row[i_type] or type_cell
        if i_region is not None:
            region_cell = row[i_region] or region_cell
        names = [n for n in _vertex_names(model_cell) if re.match(r"gemini|gemma", n.id)]
        if not names:
            other_names.add(_norm(model_cell.replace("*", "")))
            continue
        typ = _vertex_type(type_cell)
        if typ is None:
            continue
        direction, mods = typ
        region = region_cell.lower()
        row_whens = list(whens)
        if "(batch)" in region:
            row_whens = [w for w in row_whens if w == BATCH]
        elif "(flex)" in region:
            row_whens = [w for w in row_whens if w == FLEX]
        if i_req is not None and "batch" in row[i_req].lower():
            row_whens = [BATCH]
        regional = "non-global" in region or "regional" in region
        base: dict[tuple[str, bool], Decimal] = {}
        upper: dict[tuple[str, bool], tuple[int, Decimal]] = {}
        dated: dict[str, date] = {}
        for col in cols:
            amount = _cell_amount(row[col.index], col.scale)
            if amount is None:
                continue
            if direction != "input" and col.kind != "main":
                continue  # Gemini 4 repeats the output price under the cache columns
            kind = direction if col.kind == "main" else col.kind
            for key in _modal_keys(kind, mods):
                slot = (key, col.batch)
                if col.upper is not None:
                    upper.setdefault(slot, (col.upper, amount))
                else:
                    base.setdefault(slot, amount)
                    if cw_date and kind == "cache_write" and cw_date[0] in row[col.index]:
                        dated[key] = cw_date[1]
        for (key, batch_col), amount in base.items():
            tiers: tuple[Tier, ...] = ()
            if (key, batch_col) in upper and upper[(key, batch_col)][1] != amount:
                start, up = upper[(key, batch_col)]
                tiers = (Tier(start, up),)
                if up < amount:
                    acc.warnings.append(f"Vertex {title}: {model_cell} {type_cell} long-context price ${up} is below "
                                        f"the base ${amount}; kept as published")
            price = Price(amount, tiers)
            for name in names:
                for when in [BATCH] if batch_col else row_whens:
                    full = tuple(sorted(when + (REGIONAL if regional else ())))
                    acc.set(name.id, full, dated.get(key, name.start), key, price, f"Vertex {title}")
        for name in names:
            acc.names.setdefault(name.id, name.display)
            if name.id not in ids:
                ids.append(name.id)
            if key_dates := sorted(set(dated.values())):
                acc.note(name.id, f"Cache write is charged from {key_dates[0].isoformat()} (page footnote).")
            if promo and name.starred:
                acc.note(name.id, "The page marks this price as promotional (50% credits back on net spend).")
    return ids


def _vertex_grounding(sec: _Section, rows: list[list[str]], ids: list[str], acc: _Prices) -> None:
    for row in rows[1:]:
        if not row or not row[0].lower().startswith("grounding with google search"):
            continue
        text = " ".join(row[1:])
        m = re.search(r"\$([0-9][0-9.,]*) per 1,000 (Grounding \w+|search queries|requests)", text, re.I)
        if not m:
            continue
        price = Price(Decimal(m.group(1).replace(",", "")))
        unit = m.group(2).lower()
        sentences = re.split(r"(?<=[a-z]\.)\s+(?=[A-Z])", _norm(text))
        allowance = " ".join(s for s in sentences if re.search(r"no (additional )?charge", s))
        for model_id in ids:
            acc.set(model_id, STANDARD, None, "web_searches_kcount", price, f"Vertex {sec.title} grounding")
            acc.note(model_id, f"Grounding with Google Search: ${price.base} per 1,000 {unit}."
                     + (f" {allowance}" if allowance else ""))
        return


def _vertex_cache_storage(sec: _Section, acc: _Prices, warnings: list[str]) -> None:
    unmatched: list[str] = []
    found = False
    for _tab, _h3, rows in sec.tables:
        header = [h.lower() for h in rows[0]] if rows else []
        if not header or not header[0].startswith("model"):
            continue
        if "type" in header:
            if "Vertex: per-modality cache storage tables (Gemini 2.0) skipped" not in warnings:
                warnings.append("Vertex: per-modality cache storage tables (Gemini 2.0) skipped")
            continue
        if not any("tok/hr" in h for h in header):
            raise CollectError(f"Vertex cache storage: unexpected header {rows[0]}")
        found = True
        for row in rows[1:]:
            base = money(row[1]) if len(row) > 1 else None
            if base is None:
                continue
            up = money(row[2]) if len(row) > 2 else None
            tiers = (Tier(200_000, _scaled(up, 1_000_000)),) if up is not None and up != base else ()
            price = Price(_scaled(base, 1_000_000), tiers)
            for name in _vertex_names(row[0]):
                target = next((i for i in (name.id, f"{name.id}-preview") if i in acc.cards), None)
                if target is None:
                    unmatched.append(name.display)
                    continue
                acc.set(target, STANDARD, name.start, "cache_storage_mtok_hours", price, "Vertex cache storage")
    if not found:
        raise CollectError("Vertex cache storage: the per token-hour table is missing")
    if unmatched:
        warnings.append(f"Vertex cache storage: no token prices for {', '.join(unmatched)}; skipped")


# ---- Vertex: Anthropic Claude (partner models) --------------------------------------------------------

_CLAUDE_TYPES: dict[str, tuple[str, bool]] = {
    "input": ("input_mtok", False),
    "output": ("output_mtok", False),
    "5m cache write": ("cache_write_mtok", False),
    "cache write": ("cache_write_mtok", False),
    "1h cache write": ("cache_write_1h_mtok", False),
    "cache hit": ("cache_read_mtok", False),
    "batch input": ("input_mtok", True),
    "batch output": ("output_mtok", True),
    "5m batch cache write": ("cache_write_mtok", True),
    "1h batch cache write": ("cache_write_1h_mtok", True),
    "batch cache hit": ("cache_read_mtok", True),
}
_CLAUDE_KEYS = ("input_mtok", "output_mtok", "cache_write_mtok", "cache_write_1h_mtok", "cache_read_mtok")


def claude_id(display: str) -> str:
    """'Sonnet 5.5' / 'Claude Opus 4.6' -> 'claude-sonnet-5-5' / 'claude-opus-4-6' (Anthropic API ids)."""
    name = re.sub(r"^claude\s+", "", _norm(display.replace("*", "")).lower())
    if m := re.fullmatch(r"([a-z]+)\s+(\d+(?:\.\d+)?)", name):
        return f"claude-{m.group(1)}-{m.group(2).replace('.', '-')}"
    return "claude-" + re.sub(r"[^a-z0-9]+", "-", name).strip("-")


def parse_vertex_partner(body: bytes, url: str = VERTEX_PARTNER_URL, source: str = "vertex-docs") -> CollectResult:
    """cloud.google.com/model-garden/partner-models/pricing -> Claude models on Vertex (the Anthropic section)."""
    text = _text(body)
    sections = _html_sections(_walk(text))
    anthropic = next((s for s in sections if s.title.lower().startswith("anthropic")), None)
    if anthropic is None:
        raise CollectError("Vertex partner pricing: the Anthropic section is missing")
    tables = [(tab, rows) for tab, _h3, rows in anthropic.tables
              if rows and rows[0][:2] == ["Model", "Type"]]
    regions = [tab for tab, _ in tables]
    if "Global" not in regions or not tables:
        raise CollectError(f"Vertex partner pricing: Claude tables / Global tab not found (tabs: {regions})")

    warnings: list[str] = []
    others = [s.title for s in sections if s.tables and s is not anthropic and not s.title.lower().startswith(
        ("request a custom", "partner models"))]
    if others:
        warnings.append(f"Vertex partner models: skipped (out of scope): {', '.join(others)}")

    # region -> model display -> (key, batch) -> Price
    data: dict[str, dict[str, dict[tuple[str, bool], Price]]] = {}
    model_order: list[str] = []
    for region, rows in tables:
        cards = data.setdefault(region or "?", {})
        header = rows[0]
        groups: list[tuple[int, int | None, int]] = []  # (base col, upper col, threshold)
        for i, h in enumerate(header[2:], start=2):
            if m := re.search(r"=<\s*([0-9]+\s*[kK])", h):
                threshold = int(number(m.group(1)) or 0)
                up = next((j for j, h2 in enumerate(header) if re.search(rf">\s*{m.group(1)}", h2, re.I)), None)
                groups.append((i, up, threshold))
        if not groups:
            raise CollectError(f"Vertex partner pricing: no '=< N input tokens' columns in {header}")
        model = ""
        for row in rows[1:]:
            row = row + [""] * (len(header) - len(row))
            model = _norm(row[0].replace("*", "")) or model
            label = _norm(row[1]).lower()
            if label not in _CLAUDE_TYPES:
                warnings.append(f"Vertex Claude {region}: {model}: unknown row type {row[1]!r} "
                                f"({', '.join(c for c in row[2:] if c)}), skipped")
                continue
            key, batch = _CLAUDE_TYPES[label]
            price = None
            for base_col, up_col, threshold in groups:
                base = money(row[base_col])
                if base is None:
                    continue
                up = money(row[up_col]) if up_col is not None else None
                price = Price(base, (Tier(threshold, up),) if up is not None and up != base else ())
                break
            if price is None:
                continue
            if model not in model_order:
                model_order.append(model)
            card = cards.setdefault(model, {})
            if (key, batch) in card and card[(key, batch)] != price:
                warnings.append(f"Vertex Claude {region}: {model}: duplicate {row[1]!r} rows "
                                f"({_fmt(card[(key, batch)])} vs {_fmt(price)}), kept the first")
                continue
            card.setdefault((key, batch), price)

    web_search = None
    for _tab, _h3, rows in anthropic.tables:
        for row in rows[1:] if rows and rows[0] and rows[0][0].lower() == "tool" else []:
            if "web search" in row[0].lower() and (m := re.search(r"\$([0-9.]+) per 1,?000", " ".join(row))):
                web_search = Price(Decimal(m.group(1)))
    if web_search is None:
        warnings.append("Vertex Claude: web search price not found")
    tier_notes = {m.group(0) for m in re.finditer(r"If a query input context is longer than or equal to [^.]*\.",
                                                     anthropic.body)}

    regional_regions = [r for r in regions if r != "Global"]
    models = []
    for display in model_order:
        model_id = claude_id(display)
        notes: list[str] = []
        glob = data.get("Global", {}).get(display)
        reg_name = next((r for r in regional_regions if display in data.get(r, {})), None)
        reg = data[reg_name][display] if reg_name else None
        if glob is None:
            if reg is None:
                continue
            glob, reg = reg, None
            notes.append(f"Not offered on the global endpoint; {reg_name} prices are the base price.")
        std = {k: p for (k, b), p in glob.items() if not b}
        if "input_mtok" not in std or "output_mtok" not in std:
            warnings.append(f"Vertex Claude: {display}: no global input/output price, skipped")
            continue
        if web_search is not None:
            std["web_searches_kcount"] = web_search
        variants = []
        if reg is not None:
            reg_std = {k: p for (k, b), p in reg.items() if not b}
            reg_batch = {k: p for (k, b), p in reg.items() if b}
            if "output_mtok" not in reg_std:
                warnings.append(f"Vertex Claude {reg_name}: {display}: no output price; the global one applies")
            if reg_batch:
                variants.append(Variant({"processing": "batch", "region": "regional"}, reg_batch, None, "unknown",
                                        source))
            variants.append(Variant({"region": "regional"}, reg_std, None, "unknown", source))
            differ = [r for r in regional_regions if r != reg_name and display in data.get(r, {})
                      and data[r][display] != reg]
            if differ:
                notes.append(f"Regional prices are those of {reg_name}; {', '.join(differ)} differ on the page.")
                warnings.append(f"Vertex Claude: {display}: regional tables differ ({reg_name} used; "
                                f"{', '.join(differ)} differ)")
        batch = {k: p for (k, b), p in glob.items() if b}
        if batch:
            variants.append(Variant({"processing": "batch"}, batch, None, "unknown", source))
        starts = {t.start for p in std.values() for t in p.tiers}
        if starts:
            notes += sorted(n for n in tier_notes if any(f"{s // 1000}k" in n.lower() for s in starts))
            notes.append("Modelled as a tier above the threshold (the page says 'longer than or equal to').")
        model = Model(
            id=model_id,
            provider_id="google-vertex",
            name=display if display.lower().startswith("claude") else f"Claude {display}",
            description=None,
            context_window=None,
            deprecated=False,
            price_comments=None,
            match=None,
            entries=[PriceEntry(None, std, "unknown", source)],
            variants=variants,
            aliases=[],
            source=source,
            source_url=url,
            notes=notes,
        )
        _check_claude(model, warnings)
        models.append(model)
    if len(models) < 3:
        raise CollectError(f"Vertex partner pricing: only {len(models)} Claude models parsed")
    return CollectResult(models=models, warnings=warnings)


def _check_claude(model: Model, warnings: list[str]) -> None:
    """The page's own rules: batch is 50% of standard, regional 110% of global. Warn where it disagrees."""
    _check_ratio(model, {"processing": "batch"}, None, Decimal("0.5"), "batch", _CLAUDE_KEYS, warnings)
    _check_ratio(model, {"region": "regional"}, None, Decimal("1.1"), "regional", _CLAUDE_KEYS, warnings)
    _check_ratio(model, {"processing": "batch", "region": "regional"}, {"region": "regional"}, Decimal("0.5"),
                 "regional batch", _CLAUDE_KEYS, warnings)


class VertexCollector:
    id = "vertex-docs"
    provider_id = "google-vertex"
    urls = [VERTEX_URL, VERTEX_PARTNER_URL]
    min_models = 20

    async def collect(self, fetch: Fetch) -> CollectResult:
        google = parse_vertex_google(await fetch(VERTEX_URL), VERTEX_URL, self.id)
        partner = parse_vertex_partner(await fetch(VERTEX_PARTNER_URL), VERTEX_PARTNER_URL, self.id)
        models = google.models + partner.models
        seen: set[str] = set()
        for m in models:
            if m.id in seen:
                raise CollectError(f"Vertex: model id {m.id} parsed twice")
            seen.add(m.id)
        if len(models) < self.min_models:
            raise CollectError(f"Vertex: only {len(models)} models parsed (expected >= {self.min_models})")
        return CollectResult(models=models, warnings=google.warnings + partner.warnings)
