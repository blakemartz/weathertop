"""OpenAI's own prices: the API docs pricing page and deprecations page, both as markdown.

The pricing page is generated from a tabbed web page, so the structure is partly in bare text lines: section
labels ("Flagship models", "Specialized models", "Tools", ...), sub-section labels ("Images", "Audio", ...) and
speed tabs ("Standard", "Batch", "Fast", "Ultrafast"), plus headings like `### Batch pricing data` / `#### Flex`
or the uninformative `### Grouped Pricing Table data`. We walk the lines keeping that context, and reset the
speed whenever a section or sub-section label or a new heading starts, so a label never leaks into the next
table (an earlier spike tagged a GPT-Live table "Batch" that way).

What is represented:
- Text-token tables in "Flagship models" and "Specialized models": input, output, cached input
  (cache_read_mtok), "30m write" (cache_write_mtok) and "12h write" (cache_write_12h_mtok). Wide tables give
  "Short context ..." and "Long context ..." columns; rows "(short context)" / "(long context)" do the same.
  Long context is a tier starting at the threshold the page states: "use Short for requests with up to 272,000
  input tokens ... Above 272,000 input tokens, Long rates apply" (or a footnote "Short context: ≤272K input
  tokens.").
- Speeds -> variants: Batch {"processing": "batch"}, Flex/Fast/Ultrafast {"service_tier": ...}.
- A speed priced twice, under "<Speed> promotion pricing data" and "<Speed> list pricing data": the promotion
  prices are the current variant, and the list prices a variant from the date the text gives ("... through
  February 28, 2027, and ... starting March 1, 2027"), published. No such date, or one that doesn't follow the
  "through" date, is a CollectError.
- Tools: web search ($ / 1k calls) -> web_searches_kcount, file search tool calls -> storage_searches_kcount;
  the other web search flavours go in notes.
- Prose under those sections (regional/FedRAMP uplift, promotions, renames) -> notes of the models it names,
  or of every model in the section when it names none. The 10% regional uplift applies to "models released on
  or after March 5, 2026", and release dates aren't on the page, so it stays a note.
- The deprecations page -> deprecated, retires_on, and dated snapshot ids as aliases.

Image, audio, transcription and fine-tuning tables are skipped with a warning each.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from .catalog import Model, Price, PriceEntry, PriceSet, Tier, Variant
from .collector import CollectError, CollectResult, Fetch
from .parsing import clean, md_tables, money, number

ID = "openai-docs"
PROVIDER_ID = "openai"
PRICING_URL = "https://developers.openai.com/api/docs/pricing.md"
DEPRECATIONS_URL = "https://developers.openai.com/api/docs/deprecations.md"

GROUPS = {"Flagship models", "Multimodal models", "Specialized models", "Tools", "Cloud platforms", "Fine-tuning"}
TOKEN_GROUPS = {"Flagship models", "Specialized models"}  # parsed as text-token prices
SKIPPED_GROUPS = {"Multimodal models", "Fine-tuning"}  # tables there are reported, not parsed
SUBGROUPS = {"Images", "Audio", "GPT-Live", "Realtime & Audio", "Transcription", "Video", "Videos", "Embeddings"}
SPEEDS: dict[str, dict[str, str] | None] = {
    "Standard": None,
    "Batch": {"processing": "batch"},
    "Flex": {"service_tier": "flex"},
    "Fast": {"service_tier": "fast"},
    "Ultrafast": {"service_tier": "ultrafast"},
    "Priority": {"service_tier": "priority"},
}
COLUMNS = {
    "input": "input_mtok",
    "output": "output_mtok",
    "cached input": "cache_read_mtok",
    "30m write": "cache_write_mtok",
    "12h write": "cache_write_12h_mtok",
}
TOOLS_HEADER = ["tool", "details", "pricing"]

_PRICE_CELL = re.compile(r"\$\s*[0-9][0-9,]*(?:\.[0-9]+)?")
_MODEL_ID = re.compile(r"[a-z0-9][a-z0-9.\-:_]*")
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


class OpenAIDocsCollector:
    id = ID
    provider_id = PROVIDER_ID
    urls = [PRICING_URL, DEPRECATIONS_URL]
    min_models = 20

    async def collect(self, fetch: Fetch) -> CollectResult:
        pricing = await fetch(PRICING_URL)
        deprecations = await fetch(DEPRECATIONS_URL)
        return parse(pricing, deprecations)


# ---- walking the generated markdown --------------------------------------------------------------------


@dataclass
class RawTable:
    group: str | None
    subgroup: str | None
    speed: str | None  # the speed this table is priced at, after reconciling labels and headings
    heading: str
    kind: str | None  # "promotion" or "list" under "<Speed> promotion/list pricing data", else None
    header: list[str]
    rows: list[list[str]]
    line: int


@dataclass
class Page:
    tables: list[RawTable] = field(default_factory=list)
    prose: list[tuple[str | None, str]] = field(default_factory=list)  # (group, text line)


def _split_row(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [clean(c) for c in re.split(r"(?<!\\)\|", line)]


def _speed_of_heading(title: str) -> tuple[str | None, str | None]:
    """(speed, kind): 'Batch pricing data' -> ('Batch', None); 'Ultrafast list pricing data' -> ('Ultrafast',
    'list'); 'Flex' -> ('Flex', None); 'Grouped Pricing Table data' -> (None, None).

    An unknown 'X pricing data' gives X, which the token-table check then rejects.
    """
    m = re.fullmatch(r"(\w+)(?:\s+(promotion|list))? pricing data", title, flags=re.I)
    if m:
        return m.group(1).capitalize(), (m.group(2) or "").lower() or None
    return (title.strip() if title.strip() in SPEEDS else None), None


def walk(text: str) -> Page:
    """The tables and prose of the pricing page, each with the section/speed context in effect."""
    page = Page()
    group = subgroup = label_speed = None
    h3_speed = h4_speed = None
    h3_kind = h4_kind = None
    h3 = ""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = clean(line)
        m = _HEADING.match(line)
        if m:
            level, title = len(m.group(1)), clean(m.group(2))
            if level <= 3:
                (h3_speed, h3_kind), h3, h4_speed, h4_kind = _speed_of_heading(title), title, None, None
            else:
                h4_speed, h4_kind = _speed_of_heading(title)
            i += 1
            continue
        if line.lstrip().startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|?\s*:?-{3,}", lines[i + 1]):
            header = _split_row(line)
            rows = []
            j = i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                rows.append(_split_row(lines[j]))
                j += 1
            if h3_speed and label_speed and h3_speed != label_speed:
                raise CollectError(f"openai: table at line {i + 1} is under heading {h3!r} but tab {label_speed!r}")
            speed = h4_speed or h3_speed or label_speed
            kind = h4_kind if h4_speed else h3_kind
            page.tables.append(RawTable(group, subgroup, speed, h3, kind, header, rows, i + 1))
            i = j
            continue
        if stripped in GROUPS:
            group, subgroup, label_speed, h3, h3_speed, h4_speed = stripped, None, None, "", None, None
        elif stripped in SUBGROUPS:
            subgroup, label_speed, h3, h3_speed, h4_speed = stripped, None, "", None, None
        elif stripped in SPEEDS:
            label_speed, h3, h3_speed, h4_speed = stripped, "", None, None
        elif stripped and stripped != "Speed":
            page.prose.append((group, stripped))
        i += 1
    return page


# ---- prices ----------------------------------------------------------------------------------------------


def _cell(text: str, where: str) -> Decimal | None:
    text = text.strip()
    if text in ("", "-", "—", "N/A"):
        return None
    if text.lower() == "free":
        return Decimal(0)
    if not _PRICE_CELL.fullmatch(text):
        raise CollectError(f"openai: can't read price {text!r} ({where})")
    return money(text)


def _column(header: str) -> tuple[str, str]:
    """'Short context 30m write' -> ('short', 'cache_write_mtok'); 'Input' -> ('', 'input_mtok')."""
    h = re.sub(r"\s+", " ", header).strip().lower()
    part = ""
    m = re.match(r"^(short|long) context (.*)$", h)
    if m:
        part, h = m.group(1), m.group(2)
    if h not in COLUMNS:
        raise CollectError(f"openai: unknown pricing column {header!r}")
    return part, COLUMNS[h]


def long_context_threshold(text: str) -> int | None:
    """'Short context: ≤272K input tokens.', or 'use **Short** for requests with up to 272,000 input tokens ...
    Above 272,000 input tokens, Long rates apply' -> 272000. The two numbers of the second form must agree."""
    m = re.search(r"Short context:\s*(?:≤|<=|&le;)\s*([0-9][0-9,.]*\s*[KkMm]?)\s+input tokens", text)
    if m is None:
        plain = clean(text)
        m = re.search(r"use Short for requests with up to ([0-9][0-9,.]*\s*[KkMm]?) input tokens", plain)
        above = re.search(r"Above ([0-9][0-9,.]*\s*[KkMm]?) input tokens, Long rates apply", plain)
        if m and (above is None or number(above.group(1)) != number(m.group(1))):
            raise CollectError(f"openai: the short-context limit ({m.group(1)}) and where Long rates start "
                               f"({above.group(1) if above else 'not stated'}) don't agree")
    value = number(m.group(1)) if m else None
    return int(value) if value is not None else None


@dataclass
class _Acc:
    """Prices collected for one model and one speed: key -> base, key -> long-context price."""

    base: dict[str, Decimal] = field(default_factory=dict)
    long: dict[str, Decimal] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def put(self, part: str, key: str, value: Decimal, where: str) -> None:
        target = self.long if part == "long" else self.base
        if key in target and target[key] != value:
            raise CollectError(f"openai: two different prices for {where} {key} ({target[key]} and {value})")
        target[key] = value

    def prices(self, threshold: int | None, model: str, warnings: list[str]) -> PriceSet:
        out: PriceSet = {}
        for key, base in self.base.items():
            tiers = (Tier(threshold, self.long[key]),) if key in self.long and threshold is not None else ()
            out[key] = Price(base, tiers)
        for key in self.long:
            if key not in self.base:
                warnings.append(f"openai: {model} has a long-context {key} but no short-context one; ignored")
        return out


def _model_cell(cell: str, threshold: int | None, where: str) -> tuple[str, str, str | None]:
    """'gpt-5.5 (<272K context length)' -> ('gpt-5.5', '', None); 'gpt-6-cyber (long context)' -> (.., 'long', ..).

    Returns (model id, part, unrecognised qualifier).
    """
    m = re.fullmatch(r"(\S+)\s*(?:\((.*)\))?", cell.strip())
    if not m:
        raise CollectError(f"openai: can't read model cell {cell!r} ({where})")
    model, qualifier = m.group(1).lower(), (m.group(2) or "").strip()
    if not qualifier:
        return model, "", None
    ql = qualifier.lower()
    if ql in ("short context", "long context"):
        return model, ql.split()[0], None
    q = re.fullmatch(r"<\s*([0-9][0-9,.]*\s*[KkMm]?)\s*context length", qualifier)
    if q:
        value = number(q.group(1))
        if threshold is None or value is None or int(value) != threshold:
            raise CollectError(f"openai: {cell!r} doesn't match the short-context threshold {threshold} ({where})")
        return model, "", None
    return model, "", qualifier


def _token_table(table: RawTable, threshold: int | None, accs: dict[tuple[str, str], _Acc],
                 categories: dict[str, str], warnings: list[str]) -> list[str]:
    """Prices into accs[(model, speed)], or accs[(model, speed + " list")] for a speed's list-price table."""
    where = f"{table.group} / {table.speed}{f' {table.kind}' if table.kind else ''} table at line {table.line}"
    if table.speed not in SPEEDS:
        raise CollectError(f"openai: unknown or missing speed {table.speed!r} for {where}")
    header = [h.strip() for h in table.header]
    lower = [h.lower() for h in header]
    if "model" not in lower:
        raise CollectError(f"openai: no Model column in {where}: {header}")
    model_col = lower.index("model")
    category_col = lower.index("category") if "category" in lower else None
    columns: dict[int, tuple[str, str]] = {}
    for i, h in enumerate(header):
        if i not in (model_col, category_col):
            columns[i] = _column(h)
    if any(part for part, _ in columns.values()) and threshold is None:
        raise CollectError("openai: short/long context columns but no 'Short context: ≤N input tokens' footnote")
    keys = {key for _, key in columns.values()}
    if not {"input_mtok", "output_mtok"} <= keys:
        raise CollectError(f"openai: {where} lacks input/output columns: {header}")
    models = []
    for row in table.rows:
        if len(row) != len(header):
            raise CollectError(f"openai: row {row} has {len(row)} cells, expected {len(header)} ({where})")
        model, row_part, qualifier = _model_cell(row[model_col], threshold, where)
        if not _MODEL_ID.fullmatch(model):
            warnings.append(f"openai: unexpected model name {row[model_col]!r} in {where}; row skipped")
            continue
        if row_part and threshold is None:
            raise CollectError("openai: short/long context rows but no 'Short context: ≤N input tokens' footnote")
        acc = accs.setdefault((model, table.speed + (" list" if table.kind == "list" else "")), _Acc())
        if qualifier:
            acc.notes.append(f"{table.speed}: {qualifier}")
        if category_col is not None and row[category_col]:
            categories.setdefault(model, row[category_col])
        values = 0
        for i, (col_part, key) in columns.items():
            value = _cell(row[i], f"{where} / {model} / {header[i]}")
            if value is not None:
                acc.put(col_part or row_part, key, value, f"{model} {table.speed}")
                values += 1
        if row_part == "long" and not values:
            acc.notes.append(f"{table.speed}: no long-context (>{threshold} input tokens) price listed")
        models.append(model)
    return models


@dataclass
class Tools:
    web_search: Decimal | None = None
    file_search: Decimal | None = None
    notes: list[str] = field(default_factory=list)


def _tools(table: RawTable, warnings: list[str]) -> Tools:
    if [h.lower() for h in table.header] != TOOLS_HEADER:
        raise CollectError(f"openai: tools table columns changed: {table.header}")
    tools = Tools()
    for row in table.rows:
        if len(row) != 3:
            raise CollectError(f"openai: tools row {row} doesn't have 3 cells")
        tool, details, pricing = row
        per_k = re.fullmatch(r"\$\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*/\s*1k calls\b.*", pricing)
        if tool == "Web search" and per_k and "preview" not in details.lower() and tools.web_search is None:
            tools.web_search = Decimal(per_k.group(1).replace(",", ""))
            tools.notes.append(f"Web search: {details}: {pricing}")
        elif tool == "Web search":
            tools.notes.append(f"Web search: {details}: {pricing}")
        elif tool == "File search" and per_k and tools.file_search is None:
            tools.file_search = Decimal(per_k.group(1).replace(",", ""))
        else:
            warnings.append(f"openai: tool price not represented: {tool} / {details}: {pricing}")
    if tools.web_search is None:
        warnings.append("openai: no web search price ('$N / 1k calls') in the tools table")
    return tools


# ---- prose notes -----------------------------------------------------------------------------------------


def mentions(sentence: str, model_id: str) -> bool:
    """'GPT-5.6 Sol’s promotional pricing' mentions gpt-5.6-sol; 'GPT-6 Astra for Law' mentions gpt-6-astra-law,
    not gpt-6-astra; '`gpt-4o-mini`' mentions gpt-4o-mini, not gpt-4o."""
    parts = model_id.split("-")
    name = r"(?:[-\s]|\s+for\s+)".join(re.escape(p) for p in parts)
    pattern = r"(?<![\w.\-])(?i:" + name + r")(?![\w.]|-\w|\s+(?:for\s+)?[A-Z])"
    return re.search(pattern, sentence) is not None


def _sentences(lines: list[str]) -> list[str]:
    out = []
    for line in lines:
        out += [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\[`])", line) if s.strip()]
    return out


# ---- deprecations page -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Shutdown:
    ids: tuple[str, ...]  # every API id in the "Affected model" cell
    named: str  # text before the first id ("GPT-4o" in "GPT-4o (`gpt-4o-2024-08-06`, ...)"), else ""
    shutdown: date | None
    replacement: str


def _list_start(sentences: list[str], speed: str, model_id: str) -> date:
    """The day a speed's list prices start for a model, from text like 'For GPT-6.2 Astra ..., Ultrafast costs 3
    times the Standard rate through February 28, 2027, and 6 times the Standard rate starting March 1, 2027'."""
    starts, ends = set(), set()
    for sentence in sentences:
        if not re.search(rf"\b{speed}\b", sentence) or not mentions(sentence, model_id):
            continue
        for word, found in ((w, _short_date(rest)) for w, rest in re.findall(r"\b(through|starting)\s+([^,]*,\s*\d{4})",
                                                                               sentence)):
            if found:
                (starts if word == "starting" else ends).add(found)
    if len(starts) != 1:
        raise CollectError(f"openai: {model_id} has {speed} list prices, but the text gives "
                           f"{'no' if not starts else 'more than one'} 'starting <date>' for them")
    start = next(iter(starts))
    if ends and ends != {start - timedelta(days=1)}:
        raise CollectError(f"openai: {model_id} {speed} promotion ends {sorted(ends)}, but list prices start {start}")
    return start


def _short_date(text: str) -> date | None:
    m = re.search(r"([A-Z][a-z]{2})[a-z]*\.?\s+(\d{1,2}),\s*(\d{4})", text)
    if not m:
        return None
    try:
        return datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%b %d %Y").date()
    except ValueError:
        return None


def parse_deprecations(body: bytes) -> list[Shutdown]:
    out = []
    for table in md_tables(body.decode("utf-8")):
        affected, when = table.column("affected model"), table.column("shutdown date")
        if affected is None or when is None:
            continue
        repl = table.column("replacement")
        for row in table.rows:
            cell = row[affected]
            tokens = [t for t in re.split(r"[\s,()]+", cell) if _MODEL_ID.fullmatch(t) and re.search(r"[\d-]", t)]
            if not tokens:
                continue
            named = cell.split(tokens[0], 1)[0].strip(" (,")
            out.append(Shutdown(tuple(tokens), named, _short_date(row[when]), row[repl] if repl is not None else ""))
    return out


def _undated(model_id: str) -> str:
    return re.sub(r"-20\d{2}-\d{2}-\d{2}$", "", model_id)


# ---- putting it together -------------------------------------------------------------------------------


def parse(pricing: bytes, deprecations: bytes) -> CollectResult:
    text = pricing.decode("utf-8")
    warnings: list[str] = []
    page = walk(text)
    threshold = long_context_threshold(text)
    accs: dict[tuple[str, str], _Acc] = {}
    categories: dict[str, str] = {}
    group_models: dict[str, list[str]] = {}
    tools = Tools()
    found_groups = {t.group for t in page.tables}
    for required in ("Flagship models", "Specialized models", "Tools"):
        if required not in found_groups:
            raise CollectError(f"openai: no tables under {required!r}; the page layout changed")
    for table in page.tables:
        if table.group is None:
            raise CollectError(f"openai: table at line {table.line} comes before any known section label")
        if table.group in TOKEN_GROUPS:
            in_group = group_models.setdefault(table.group, [])
            for m in _token_table(table, threshold, accs, categories, warnings):
                if m not in in_group:
                    in_group.append(m)
        elif table.group == "Tools":
            if tools.web_search is not None:
                raise CollectError("openai: more than one tools table")
            tools = _tools(table, warnings)
        else:
            where = " / ".join(x for x in (table.group, table.subgroup, table.speed, table.heading) if x)
            warnings.append(f"openai: skipped table {where} (line {table.line}), columns {table.header}")
    if not any(speed == "Standard" for _, speed in accs):
        raise CollectError("openai: no Standard prices parsed")

    model_ids = list(dict.fromkeys(m for m, s in accs if not s.endswith(" list")))
    notes: dict[str, list[str]] = {m: [] for m in model_ids}
    # In page order, not set order: the result (notes, warnings) must be the same in every process, or each
    # restart would store a new snapshot.
    prose_groups = TOKEN_GROUPS | {"Tools"}
    for group in dict.fromkeys(g for g, _ in page.prose if g in prose_groups):
        in_group = group_models.get(group, model_ids)
        for sentence in _sentences([line for g, line in page.prose if g == group]):
            if re.match(r"(Short|Long) context:|Prices per 1M tokens", sentence):
                continue
            named = [m for m in model_ids if mentions(sentence, m)]
            if group == "Tools" and not named:
                continue  # general tool remarks
            for m in named or in_group:
                notes[m].append(sentence)
            if "promotional" in sentence.lower():
                who = ", ".join(named) if named else f"every {group} model"
                warnings.append(f"openai: promotional pricing ({who}); the price after it isn't stated: {sentence}")

    all_sentences = _sentences([line for g, line in page.prose if g in TOKEN_GROUPS])
    shutdowns = parse_deprecations(deprecations)
    if not shutdowns:
        warnings.append("openai: no model table on the deprecations page; deprecations and snapshot aliases unknown")

    models: list[Model] = []
    for model_id in model_ids:
        standard_acc = accs.get((model_id, "Standard"))
        if standard_acc is None:
            speeds = [s for m, s in accs if m == model_id]
            warnings.append(f"openai: {model_id} has {speeds} prices but no Standard price; skipped")
            continue
        standard = standard_acc.prices(threshold, model_id, warnings)
        model_notes = list(standard_acc.notes)
        if model_id in categories:
            model_notes.insert(0, f"Category: {categories[model_id]}")
        if "output_mtok" in standard:
            if tools.web_search is not None:
                standard["web_searches_kcount"] = Price(tools.web_search)
            if tools.file_search is not None:
                standard["storage_searches_kcount"] = Price(tools.file_search)
            model_notes += tools.notes
        variants = []
        for speed, when in SPEEDS.items():
            acc, later = accs.get((model_id, speed)), accs.get((model_id, f"{speed} list"))
            if when is None or (acc is None and later is None):
                continue
            if acc is None:  # list prices and no promotion: they're the current ones
                acc, later = later, None
            prices = acc.prices(threshold, model_id, warnings)
            model_notes += acc.notes
            lost = [k for k, p in standard.items() if p.tiers and k in prices and not prices[k].tiers]
            if lost:
                model_notes.append(f"{speed}: no long-context (>{threshold} input tokens) price listed")
            if later is not None:  # latest first: the first variant that has started wins
                start = _list_start(all_sentences, speed, model_id)
                model_notes += later.notes
                variants.append(Variant(dict(when), later.prices(threshold, model_id, warnings), start, "published",
                                        ID))
            variants.append(Variant(dict(when), prices, None, "unknown", ID))
        model_notes += notes.get(model_id, [])

        deprecated, retires_on, aliases = False, None, []
        for s in shutdowns:
            undated = [i for i in s.ids if i != model_id and _undated(i) == model_id]
            # Dated snapshots are NOT aliases: OpenAI has priced snapshots differently from the model
            # (gpt-4o-2024-05-13 was $5/$15 against gpt-4o's $2.50/$10). They match through genai-prices'
            # rules or, failing that, by date-stripping with a warning on the estimate.
            if model_id in s.ids or (undated and s.named and mentions(s.named, model_id)):
                deprecated = True
                if s.shutdown and (retires_on is None or s.shutdown < retires_on):
                    retires_on = s.shutdown
                when_txt = s.shutdown.isoformat() if s.shutdown else "date unknown"
                model_notes.append(f"Deprecated: shutdown {when_txt}; replacement: {s.replacement or 'none listed'}")
            elif undated:
                when_txt = s.shutdown.isoformat() if s.shutdown else "date unknown"
                model_notes.append(f"Snapshot {', '.join(undated)} shuts down {when_txt}")

        models.append(Model(
            id=model_id,
            provider_id=PROVIDER_ID,
            name=model_id,
            description=None,
            context_window=None,
            deprecated=deprecated,
            price_comments=None,
            match=None,
            entries=[PriceEntry(None, standard, "unknown", ID)],
            variants=variants,
            aliases=aliases,
            source=ID,
            source_url=PRICING_URL,
            retires_on=retires_on,
            notes=list(dict.fromkeys(model_notes)),
        ))
    return CollectResult(models=models, warnings=warnings)
