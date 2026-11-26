"""Anthropic's own prices: the Claude docs pricing page and model-deprecations page, both as markdown.

What the pricing page gives and how it is represented:
- `## Model pricing` table: input, 5-minute cache writes (cache_write_mtok, as genai-prices does), 1-hour cache
  writes, cache hits and output, per model. A second row "(for prompts over N tokens)" is a tier starting at N.
- `### Batch processing` table: batch input/output -> variant {"processing": "batch"}. The page says the cache
  multipliers stack with the batch discount, so the batch cache prices are the standard ones scaled by the same
  ratio as input (batch input / base input).
- `### Fast mode pricing` table -> variant {"speed": "fast"}; caching multipliers apply on top of it, scaled the
  same way. A row "Claude Opus 5 / Claude Opus 4.8" covers both models.
- `### Data residency pricing` prose: US-only inference is an N x multiplier on every token price for Claude X.Y
  and later -> variant {"region": "regional"}, plus batch/fast combined with it (the multipliers stack).
- Web search "$N per 1,000 searches" -> web_searches_kcount on every model.
- Footnotes, row qualifiers ("limited availability", "retired, except on ..."), deprecation states -> notes.
  Any other section that quotes a dollar amount is reported in warnings, not silently dropped.

The deprecations page maps display names ("Claude Opus 4.5") to API ids ("claude-opus-4-5-20251101"). The
model id is the undated form ("claude-opus-4-5"); the dated id becomes an alias.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from .catalog import Model, Price, PriceEntry, PriceSet, Tier, Variant
from .collector import CollectError, CollectResult, Fetch
from .parsing import Table, clean, dates_in, md_tables, money

ID = "anthropic-docs"
PROVIDER_ID = "anthropic"
PRICING_URL = "https://platform.claude.com/docs/en/about-claude/pricing.md"
DEPRECATIONS_URL = "https://platform.claude.com/docs/en/about-claude/model-deprecations.md"

BATCH = {"processing": "batch"}
FAST = {"speed": "fast"}
REGIONAL = {"region": "regional"}

# Expected columns of each pricing table (normalised: lowercase, "&" -> "and"). Any other column is a layout
# change we refuse to guess about.
MAIN_COLUMNS = {
    "model": None,
    "base input tokens": "input_mtok",
    "5m cache writes": "cache_write_mtok",
    "1h cache writes": "cache_write_1h_mtok",
    "cache hits and refreshes": "cache_read_mtok",
    "output tokens": "output_mtok",
}
BATCH_COLUMNS = {"model": None, "batch input": "input_mtok", "batch output": "output_mtok"}
FAST_COLUMNS = {"model": None, "input": "input_mtok", "output": "output_mtok"}
CACHE_KEYS = ("cache_write_mtok", "cache_write_1h_mtok", "cache_read_mtok")

_TIER = re.compile(r"^for prompts (up to|over) ([0-9][0-9,]*) tokens$", re.I)
_VERSION = re.compile(r"(\d+(?:\.\d+)?)$")


class AnthropicDocsCollector:
    id = ID
    provider_id = PROVIDER_ID
    urls = [PRICING_URL, DEPRECATIONS_URL]
    min_models = 10

    async def collect(self, fetch: Fetch) -> CollectResult:
        pricing = await fetch(PRICING_URL)
        deprecations = await fetch(DEPRECATIONS_URL)
        return parse(pricing, deprecations)


# ---- deprecations page ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class ApiModel:
    """A row of the deprecations page's `Model status` table."""

    api_id: str
    state: str  # Active, Deprecated, Retired
    deprecated_on: date | None
    retirement: str  # "Not sooner than June 9, 2027", "August 5, 2026", "To be announced"


def parse_deprecations(body: bytes) -> list[ApiModel]:
    tables = [t for t in md_tables(body.decode("utf-8")) if t.header and _norm(t.header[0]) == "api model name"]
    if not tables:
        raise CollectError("anthropic deprecations: no table with an 'API model name' column")
    out = []
    for table in tables:
        state_col = _require_column(table, "current state")
        dep_col = _require_column(table, "deprecated")
        ret_col = _require_column(table, "retirement")
        for row in table.rows:
            api_id = row[0].strip().lower()
            if not re.fullmatch(r"claude-[a-z0-9.\-]+", api_id):
                raise CollectError(f"anthropic deprecations: unexpected API model name {row[0]!r}")
            dep_dates = dates_in(row[dep_col])
            out.append(ApiModel(api_id, row[state_col], dep_dates[0] if dep_dates else None, row[ret_col]))
    return out


def api_id_for(name: str, api_ids: list[str]) -> tuple[str, str | None]:
    """Display name -> (undated id, dated id from the deprecations table or None).

    'Claude Opus 4.6' -> ('claude-opus-4-6', None); 'Claude Opus 4.5' -> ('claude-opus-4-5',
    'claude-opus-4-5-20251101'); 'Claude Haiku 3.5' -> ('claude-3-5-haiku', 'claude-3-5-haiku-20241022').
    """
    words = name.lower().split()
    if words and words[0] == "claude":
        words = words[1:]
    words = [w.replace(".", "-") for w in words]
    candidates = ["claude-" + "-".join(words)]
    if len(words) == 2 and re.fullmatch(r"\d+(-\d+)?", words[1]):
        candidates.append(f"claude-{words[1]}-{words[0]}")  # Claude 3.x: claude-3-5-haiku
    for slug in candidates:
        if slug in api_ids:
            return slug, None
        dated = [i for i in api_ids if re.fullmatch(re.escape(slug) + r"-20\d{6}", i)]
        if len(dated) == 1:
            return slug, dated[0]
    return candidates[0], None


# ---- pricing page --------------------------------------------------------------------------------------


@dataclass
class _Row:
    names: list[str]
    tier_start: int | None  # None: the base row; N: "(for prompts over N tokens)"
    prices: dict[str, Decimal]
    qualifiers: list[str] = field(default_factory=list)


def parse(pricing: bytes, deprecations: bytes, *, today: date | None = None) -> CollectResult:
    """Both pages -> models. `today` decides which footnote dates count as upcoming (default: today)."""
    today = today or date.today()
    text = pricing.decode("utf-8")
    warnings: list[str] = []
    api_models = parse_deprecations(deprecations)
    by_api_id = {m.api_id: m for m in api_models}
    api_ids = list(by_api_id)

    tables = md_tables(text)
    sections = _sections(text)
    main = _table(tables, "Model pricing", MAIN_COLUMNS, required=True)
    batch = _table(tables, "Batch processing", BATCH_COLUMNS, required=True)
    fast = _table(tables, "Fast mode pricing", FAST_COLUMNS, required=False)
    if fast is None:
        warnings.append("anthropic: no 'Fast mode pricing' table; no fast-mode variants")

    standard = _prices_by_name(_rows(main, MAIN_COLUMNS), "Model pricing")
    batch_prices = _prices_by_name(_rows(batch, BATCH_COLUMNS), "Batch processing")
    fast_prices = _prices_by_name(_rows(fast, FAST_COLUMNS), "Fast mode pricing") if fast else {}
    qualifiers: dict[str, list[str]] = {}
    for row in _rows(main, MAIN_COLUMNS):
        for name in row.names:
            qualifiers.setdefault(name, []).extend(q for q in row.qualifiers if q not in qualifiers.get(name, []))
    for label, extra in (("batch", batch_prices), ("fast mode", fast_prices)):
        for name in extra:
            if name not in standard:
                warnings.append(f"anthropic: {label} price for {name!r}, which has no standard price; ignored")

    notes = _footnotes(sections.get("Model pricing", ""), main_raw=_section_table_lines(text, "Model pricing"))
    for name, footnotes in notes.items():
        for note in footnotes:
            if any(d >= today for d in dates_in(note)):
                warnings.append(f"anthropic: footnote for {name} mentions an upcoming date; check for a scheduled "
                                f"price change: {note}")
    fast_notes = _mention_notes(sections.get("Fast mode pricing", ""), list(standard), ("preview", "deprecat"))

    regional = _regional_rule(sections.get("Data residency pricing", ""))
    if regional is None:
        warnings.append("anthropic: no US-only inference multiplier found under 'Data residency pricing'; "
                        "no regional variants")
    web_search = _web_search_price(text)
    if web_search is None:
        warnings.append("anthropic: no web search price ('$N per 1,000 searches') found")

    models: list[Model] = []
    for name, prices in standard.items():
        model_id, dated = api_id_for(name, api_ids)
        status = by_api_id.get(dated or model_id)
        if status is None:
            warnings.append(f"anthropic: {name!r} is not in the deprecations table; id {model_id!r} is a guess")
        variants: list[Variant] = []
        batch_set = _with_cache(batch_prices.get(name), prices, name, "batch", warnings)
        fast_set = _with_cache(fast_prices.get(name), prices, name, "fast", warnings)
        version = _version(name)
        if regional and version is not None and version >= regional[0]:
            factor = regional[1]
            if batch_set:
                variants.append(_variant(BATCH | REGIONAL, _scale_set(batch_set, factor)))
            if fast_set:
                variants.append(_variant(FAST | REGIONAL, _scale_set(fast_set, factor)))
        if batch_set:
            variants.append(_variant(BATCH, batch_set))
        if fast_set:
            variants.append(_variant(FAST, fast_set))
        if regional and version is not None and version >= regional[0]:
            variants.append(_variant(REGIONAL, _scale_set(prices, regional[1])))
        standard_set = dict(prices)
        if web_search is not None:
            standard_set["web_searches_kcount"] = Price(web_search)

        model_notes = [*qualifiers.get(name, []), *notes.get(name, []), *fast_notes.get(name, [])]
        deprecated, retires_on = False, None
        if status is not None:
            deprecated = status.state.lower() in ("deprecated", "retired")
            if deprecated:
                when = f" on {status.deprecated_on.isoformat()}" if status.deprecated_on else ""
                model_notes.append(f"{status.state} (deprecated{when}); retirement: {status.retirement}")
            if "not sooner than" in status.retirement.lower():
                model_notes.append(f"Retirement {status.retirement[0].lower()}{status.retirement[1:]}")
            elif dates := dates_in(status.retirement):
                retires_on = dates[0]
        models.append(Model(
            id=model_id,
            provider_id=PROVIDER_ID,
            name=name,
            description=None,
            context_window=None,
            deprecated=deprecated,
            price_comments=None,
            match=None,
            entries=[PriceEntry(None, standard_set, "unknown", ID)],
            variants=variants,
            aliases=[dated] if dated and dated != model_id else [],
            source=ID,
            source_url=PRICING_URL,
            retires_on=retires_on,
            notes=list(dict.fromkeys(model_notes)),
        ))

    consumed = {"Model pricing", "Batch processing", "Fast mode pricing", "Data residency pricing",
                "Web search tool", "Prompt caching", "Long context pricing", "Inference geography"}
    for title, body in sections.items():
        if title not in consumed and re.search(r"\$\s*\d", body):
            warnings.append(f"anthropic: section {title!r} quotes prices this collector doesn't represent")
    return CollectResult(models=models, warnings=warnings)


def _norm(header: str) -> str:
    return re.sub(r"\s+", " ", header.replace("&", "and")).strip().lower()


def _require_column(table: Table, name: str) -> int:
    for i, h in enumerate(table.header):
        if name in _norm(h):
            return i
    raise CollectError(f"anthropic: table {table.heading!r} has no {name!r} column (columns: {table.header})")


def _table(tables: list[Table], heading: str, columns: dict[str, str | None], *, required: bool) -> Table | None:
    found = [t for t in tables if t.heading == heading and t.header and _norm(t.header[0]) == "model"]
    if not found:
        if required:
            raise CollectError(f"anthropic: no pricing table under heading {heading!r}")
        return None
    if len(found) > 1:
        raise CollectError(f"anthropic: {len(found)} model tables under {heading!r}, expected one")
    table = found[0]
    header = [_norm(h) for h in table.header]
    unknown = [h for h in header if h not in columns]
    missing = [c for c in columns if c not in header]
    if unknown or missing:
        raise CollectError(f"anthropic: table {heading!r} columns changed: unknown {unknown}, missing {missing}")
    return table


def _split_name(cell: str) -> tuple[str, list[str]]:
    """'Claude Opus 4.1 (retired, except on X (Y) and Z)' -> ('Claude Opus 4.1', ['retired, except on X (Y) and Z'])."""
    if "(" not in cell:
        return cell.strip(), []
    name, rest = cell.split("(", 1)
    rest = rest.strip()
    if rest.endswith(")"):
        rest = rest[:-1]
    return name.strip(), [rest.strip()]


def _cell_price(cell: str, where: str) -> Decimal | None:
    text = cell.strip()
    if text in ("", "-", "—", "N/A"):
        return None
    if text.lower() == "free":
        return Decimal(0)
    value = money(text)
    if value is None or not re.fullmatch(r"\$\s*[0-9][0-9,]*(?:\.[0-9]+)?\s*(USD\s*)?/\s*MTok", text):
        raise CollectError(f"anthropic: can't read price {cell!r} ({where})")
    return value


def _rows(table: Table, columns: dict[str, str | None]) -> list[_Row]:
    header = [_norm(h) for h in table.header]
    rows = []
    for raw in table.rows:
        if len(raw) != len(header):
            raise CollectError(f"anthropic: row {raw} in {table.heading!r} has {len(raw)} cells, "
                               f"expected {len(header)}")
        name_cell, qualifiers = _split_name(raw[0])
        tier_start = None
        kept = []
        for q in qualifiers:
            m = _TIER.match(q)
            if m:
                tier_start = int(m.group(2).replace(",", "")) if m.group(1).lower() == "over" else None
            else:
                kept.append(q)
        names = [n.strip() for n in name_cell.split(" / ")]
        prices = {}
        for h, cell in zip(header[1:], raw[1:], strict=True):
            key = columns[h]
            value = _cell_price(cell, f"{table.heading} / {name_cell} / {h}")
            if key and value is not None:
                prices[key] = value
        rows.append(_Row(names, tier_start, prices, kept))
    return rows


def _prices_by_name(rows: list[_Row], heading: str) -> dict[str, PriceSet]:
    base: dict[str, dict[str, Decimal]] = {}
    tiers: dict[str, dict[str, list[Tier]]] = {}
    for row in rows:
        for name in row.names:
            if row.tier_start is None:
                if name in base:
                    raise CollectError(f"anthropic: {name!r} listed twice in {heading!r}")
                base[name] = dict(row.prices)
            else:
                for key, value in row.prices.items():
                    tiers.setdefault(name, {}).setdefault(key, []).append(Tier(row.tier_start, value))
    out: dict[str, PriceSet] = {}
    for name, prices in base.items():
        out[name] = {
            key: Price(value, tuple(sorted(tiers.get(name, {}).get(key, []), key=lambda t: t.start)))
            for key, value in prices.items()
        }
    for name in tiers:
        if name not in base:
            raise CollectError(f"anthropic: {name!r} has a long-prompt row but no base row in {heading!r}")
    return out


def _tidy(d: Decimal) -> Decimal:
    return d.quantize(Decimal(1)) if d == d.to_integral_value() else d.normalize()


def _scale(price: Price, factor: Decimal) -> Price:
    return Price(_tidy(price.base * factor), tuple(Tier(t.start, _tidy(t.price * factor)) for t in price.tiers))


def _scale_set(prices: PriceSet, factor: Decimal) -> PriceSet:
    return {k: _scale(p, factor) for k, p in prices.items() if k.endswith("_mtok")}


def _ratios(variant: Price, standard: Price) -> list[Decimal] | None:
    if [t.start for t in variant.tiers] != [t.start for t in standard.tiers] or not standard.base:
        return None
    tiers = zip(variant.tiers, standard.tiers, strict=True)
    return [variant.base / standard.base, *(v.price / s.price for v, s in tiers)]


def _with_cache(variant: PriceSet | None, standard: PriceSet, name: str, label: str,
                warnings: list[str]) -> PriceSet | None:
    """The variant's input/output prices plus cache prices scaled by its input ratio (the page: they stack)."""
    if not variant:
        return None
    out = dict(variant)
    if "input_mtok" not in variant or "input_mtok" not in standard:
        return out
    ratios = _ratios(variant["input_mtok"], standard["input_mtok"])
    if ratios is None or len(set(ratios)) != 1:
        warnings.append(f"anthropic: {label} prices for {name!r} aren't a single multiple of the standard input "
                        f"price; {label} cache prices not derived")
        return out
    for key in CACHE_KEYS:
        if key in standard and key not in out:
            if len(standard[key].tiers) != len(variant["input_mtok"].tiers):
                continue
            out[key] = _scale(standard[key], ratios[0])
    return out


def _variant(when: dict[str, str], prices: PriceSet) -> Variant:
    return Variant(dict(when), prices, None, "unknown", ID)


def _version(name: str) -> Decimal | None:
    m = _VERSION.search(name)
    return Decimal(m.group(1)) if m else None


def _sections(text: str) -> dict[str, str]:
    """Heading title -> its own body (up to the next heading of any level); the first occurrence of a title wins."""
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


def _section_table_lines(text: str, heading: str) -> list[str]:
    """The raw (uncleaned) table rows in a section, for the <sup>n</sup> footnote markers md_tables strips."""
    lines, inside = [], False
    for line in text.splitlines():
        m = re.match(r"^#{1,6}\s+(.*)$", line)
        if m:
            inside = clean(m.group(1)) == heading
        elif inside and line.lstrip().startswith("|"):
            lines.append(line)
    return lines


def _footnotes(section: str, main_raw: list[str]) -> dict[str, list[str]]:
    """Display name -> the numbered footnotes its row carries (<sup>1</sup> in a cell, '<sup>1 text</sup>' below)."""
    texts = {n: clean(t) for n, t in re.findall(r"<sup>(\d+)\s+(.+?)</sup>", section, flags=re.S)}
    out: dict[str, list[str]] = {}
    for line in main_raw:
        cells = line.strip().strip("|").split("|")
        name_cell, _ = _split_name(clean(cells[0]))
        for n in dict.fromkeys(re.findall(r"<sup>(\d+)</sup>", line)):
            if n in texts:
                for name in name_cell.split(" / "):
                    out.setdefault(name.strip(), []).append(texts[n])
    return out


def _sentences(section: str) -> list[str]:
    prose = " ".join(clean(line) for line in section.splitlines() if line.strip() and not line.lstrip().startswith("|"))
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\[])", prose) if s.strip()]


def mentions(sentence: str, name: str) -> bool:
    """'Claude Opus 5' is mentioned in '... for Claude Opus 5 and ...' but not in '... Claude Opus 5.5 ...'."""
    return re.search(re.escape(name) + r"(?![\w.]*\d|\w)", sentence) is not None


def _mention_notes(section: str, names: list[str], keywords: tuple[str, ...]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for sentence in _sentences(section):
        if any(k in sentence.lower() for k in keywords):
            for name in names:
                if mentions(sentence, name):
                    out.setdefault(name, []).append(sentence)
    return out


def _regional_rule(section: str) -> tuple[Decimal, Decimal] | None:
    """'For Claude 4.6 and later models, specifying US-only inference ... incurs a 1.1x multiplier on all token
    pricing categories' -> (4.6, 1.1)."""
    m = re.search(r"For (.+?) and later models, specifying US-only inference.*?incurs a ([0-9.]+)x multiplier "
                  r"on all token pricing categories", " ".join(section.split()))
    if not m:
        return None
    versions = [Decimal(v) for v in re.findall(r"\d+\.\d+", m.group(1))]
    return (min(versions), Decimal(m.group(2))) if versions else None


def _web_search_price(text: str) -> Decimal | None:
    m = re.search(r"Web search is available on the Claude API for \**\$([0-9.,]+)(?: USD)? per 1,000 searches", text)
    return Decimal(m.group(1).replace(",", "")) if m else None
