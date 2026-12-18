"""TypeSafe's own prices: the models page of its documentation, as markdown.

What the page gives and how it is represented:
- `## Current models` is a transposed table: one column per model (the header names it, "Jev 1.14"), one row
  per attribute, keyed by the row label. "Model ID" is the model's id; "Standard price (per Btok / per Mtok)"
  (or "Price (...)") gives the input price twice ("$42 / $0.042"), and the two must agree (per Btok = 1,000 x
  per Mtok) -> input_mtok. "Context length" ("64k per-request / 32k per-question") -> the per-request limit as
  the context window, and the text as a note. "Long-term support" ("LTSafe (24 months)", or a dash) is a note.
  "Input" and "Question types" are capabilities, not prices. Any other row label is a layout change.
- A promotion in a note above the table ("The introductory rate for `jev-1.16.0` is $0.021 per million input
  tokens. The standard rate of $0.042 per million input tokens applies automatically starting January 1,
  2027 ...") -> that model's price is the introductory rate, then the standard rate from the stated day
  (`published`). A promotion that can't be read, names a model not in the table, or whose standard rate isn't
  the table's is a warning, and the table's price stands.
- The text under the table: "You pay per input token. Output tokens are free." -> output_mtok 0, stated
  explicitly. Without those sentences the output price is unknown, which is a layout change. Sentences that
  name a model ("Jev 1.14 is the newest Jev release, available from ...") are notes on it.
- `### Long context` "costs the same per token" -> a note on every model (long context has no tier).
- `## Regional endpoints` "Requests to this endpoint cost 1.1× the model's rate" (the US-only endpoint) -> a
  {"region": "regional"} variant on every model at that multiple of each price. A section without a readable
  multiple is a warning, and no variant.
- `## Aliases` table (alias -> model id) -> model aliases.
- Any other section that quotes a dollar amount is a warning.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from .catalog import Model, Price, PriceEntry, PriceSet, Variant
from .collector import CollectError, CollectResult, Fetch
from .parsing import Table, clean, dates_in, md_sections, md_tables, number

ID = "typesafe-docs"
PROVIDER_ID = "typesafe"
MODELS_URL = "https://docs.typesafe.ai/models.md"

# Row labels of the Current models table (normalised: lowercase, single spaces).
ROW_ID = "model id"
ROW_PRICE = "price (per btok / per mtok)"
ROW_CONTEXT = "context length"
ROW_LTS = "long-term support"
ROWS = {ROW_ID, ROW_PRICE, ROW_CONTEXT, ROW_LTS, "input", "question types"}
ROW_NAMES = {"standard price (per btok / per mtok)": ROW_PRICE}  # other labels for a row
REGIONAL = {"region": "regional"}
ALIAS_COLUMNS = ["alias", "points to", "meaning"]

_AMOUNT = r"([0-9][0-9,]*(?:\.[0-9]+)?)"
_PRICE = re.compile(r"^\$" + _AMOUNT + r"\s*/\s*\$" + _AMOUNT + r"$")
_MODEL_ID = re.compile(r"[a-z0-9][a-z0-9.\-]*")
_INTRO = re.compile(r"The introductory rate for ([a-z0-9][a-z0-9.\-]*) is \$" + _AMOUNT + r" per million input "
                    r"tokens\. The standard rate of \$" + _AMOUNT + r" per million input tokens applies "
                    r"(?:automatically )?(?:starting|from|on) ([A-Z][a-z]+ \d{1,2}, \d{4})")
_MULTIPLE = re.compile(r"\bcost ([0-9]+(?:\.[0-9]+)?)\s*[×x] the model.s rate", flags=re.I)
_CONTEXT = re.compile(r"^([0-9.]+\s*[kKmM]?) per-request / ([0-9.]+\s*[kKmM]?) per-question$")


class TypeSafeDocsCollector:
    id = ID
    provider_id = PROVIDER_ID
    urls = [MODELS_URL]
    min_models = 1

    async def collect(self, fetch: Fetch) -> CollectResult:
        return parse(await fetch(MODELS_URL))


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _amount(text: str) -> Decimal:
    return Decimal(text.replace(",", ""))


def mentions(sentence: str, name: str) -> bool:
    """'Jev 1.14' is mentioned in 'Jev 1.14 is the newest ...' but not in '... Jev 1.140 ...'."""
    return re.search(re.escape(name) + r"(?![\w.]*\d|\w)", sentence) is not None


def _sentences(section: str) -> list[str]:
    """The section's paragraphs (not tables, bullets, quotes or code) as sentences."""
    lines, fenced = [], False
    for line in section.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            fenced = not fenced
            continue
        if fenced or not stripped or stripped.startswith(("|", ">", "*", "-")):
            continue
        lines.append(clean(stripped))
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\[])", " ".join(lines)) if s.strip()]


def _models_table(tables: list[Table]) -> Table:
    found = [t for t in tables if t.heading == "Current models"]
    if len(found) != 1:
        raise CollectError(f"typesafe: {len(found)} tables under 'Current models', expected one")
    table = found[0]
    if not table.header or table.header[0].strip() or len(table.header) < 2:
        raise CollectError(f"typesafe: the Current models table isn't one column per model: {table.header}")
    return table


def _columns(table: Table) -> list[dict[str, str]]:
    """The transposed table -> one {row label: cell} per model column, with the column's name under ''."""
    names = table.header[1:]
    if any(not n.strip() for n in names) or len(set(names)) != len(names):
        raise CollectError(f"typesafe: model columns {names} are blank or repeated")
    columns: list[dict[str, str]] = [{"": n.strip()} for n in names]
    seen: set[str] = set()
    for row in table.rows:
        if len(row) != len(table.header):
            raise CollectError(f"typesafe: row {row} has {len(row)} cells, expected {len(table.header)}")
        label = ROW_NAMES.get(_norm(row[0]), _norm(row[0]))
        if label not in ROWS:
            raise CollectError(f"typesafe: unknown row {row[0]!r} in the Current models table")
        if label in seen:
            raise CollectError(f"typesafe: row {row[0]!r} appears twice")
        seen.add(label)
        for col, cell in zip(columns, row[1:], strict=True):
            col[label] = cell.strip()
    for required in (ROW_ID, ROW_PRICE):
        if required not in seen:
            raise CollectError(f"typesafe: no {required!r} row in the Current models table")
    return columns


def _input_price(cell: str, name: str) -> Decimal:
    m = _PRICE.match(cell)
    if not m:
        raise CollectError(f"typesafe: can't read price {cell!r} ({name})")
    per_btok, per_mtok = _amount(m.group(1)), _amount(m.group(2))
    if per_btok != per_mtok * 1000:
        raise CollectError(f"typesafe: {name}'s price per Btok (${per_btok}) isn't 1,000 x its price per Mtok "
                           f"(${per_mtok})")
    return per_mtok


def _aliases(tables: list[Table], warnings: list[str]) -> dict[str, list[str]]:
    """Model id -> its aliases, from the Aliases table."""
    found = [t for t in tables if t.heading == "Aliases"]
    if not found:
        warnings.append("typesafe: no Aliases table; no aliases")
        return {}
    if len(found) > 1:
        raise CollectError(f"typesafe: {len(found)} tables under 'Aliases', expected one")
    table = found[0]
    if [_norm(h) for h in table.header] != ALIAS_COLUMNS:
        raise CollectError(f"typesafe: Aliases columns changed: {table.header}")
    out: dict[str, list[str]] = {}
    for row in table.rows:
        if len(row) != len(ALIAS_COLUMNS):
            raise CollectError(f"typesafe: alias row {row} has {len(row)} cells, expected {len(ALIAS_COLUMNS)}")
        alias, target = row[0].strip().lower(), row[1].strip().lower()
        if not _MODEL_ID.fullmatch(alias) or not _MODEL_ID.fullmatch(target):
            raise CollectError(f"typesafe: unexpected alias row {row}")
        out.setdefault(target, []).append(alias)
    return out


def _promotions(section: str, warnings: list[str]) -> dict[str, tuple[Decimal, Decimal, date]]:
    """Model id -> (introductory rate, standard rate, the day the standard rate starts), from the notes."""
    quoted = " ".join(clean(re.sub(r"^\s*>\s?", "", line)) for line in section.splitlines()
                      if line.lstrip().startswith(">"))
    out: dict[str, tuple[Decimal, Decimal, date]] = {}
    for m in _INTRO.finditer(quoted):
        days = dates_in(m.group(4))
        if len(days) != 1:
            warnings.append(f"typesafe: can't read the day the standard rate starts: {m.group(0)!r}")
            continue
        out[m.group(1).lower()] = (_amount(m.group(2)), _amount(m.group(3)), days[0])
    if not out and re.search(r"introductory rate", quoted, flags=re.I):
        warnings.append(f"typesafe: a promotion this collector can't read; the table's prices stand: {quoted!r}")
    return out


def _regional_multiple(section: str | None, warnings: list[str]) -> Decimal | None:
    """The US-only endpoint's multiple of the model's rate ("cost 1.1× the model's rate")."""
    if section is None:
        return None
    m = _MULTIPLE.search(clean(section))
    if not m:
        warnings.append("typesafe: the Regional endpoints section gives no 'cost N× the model's rate'; "
                        "no regional variant")
        return None
    return _amount(m.group(1))


def _scaled(prices: PriceSet, factor: Decimal) -> PriceSet:
    return {k: Price(p.base * factor) for k, p in prices.items()}


def parse(body: bytes, *, today: date | None = None) -> CollectResult:
    """The models page -> models. `today` decides which availability dates are upcoming (default: today)."""
    today = today or date.today()
    text = body.decode("utf-8")
    warnings: list[str] = []
    tables = md_tables(text)
    sections = md_sections(text)
    columns = _columns(_models_table(tables))

    prose = _sentences(sections.get("Current models", ""))
    bullets = " ".join(clean(line) for line in sections.get("Current models", "").splitlines())
    if not re.search(r"\bYou pay per input token\.", bullets) or not re.search(r"\bOutput tokens are free\.",
                                                                                bullets):
        raise CollectError("typesafe: the page no longer says 'You pay per input token. Output tokens are free.'; "
                           "the output price is unknown")

    long_context = [s for s in _sentences(sections.get("Long context", "")) if "per token" in s]
    if sections.get("Long context") is not None and not any("costs the same per token" in s for s in long_context):
        warnings.append("typesafe: the Long context section no longer says it costs the same per token: "
                        + " ".join(long_context))
        long_context = []

    aliases = _aliases(tables, warnings)
    promotions = _promotions(sections.get("Current models", ""), warnings)
    regional = _regional_multiple(sections.get("Regional endpoints"), warnings)
    ids: set[str] = set()
    models: list[Model] = []
    for col in columns:
        name = col[""]
        model_id = col[ROW_ID].strip("`").strip().lower()
        if not _MODEL_ID.fullmatch(model_id):
            raise CollectError(f"typesafe: unexpected model id {col[ROW_ID]!r} ({name})")
        if model_id in ids:
            raise CollectError(f"typesafe: model id {model_id} appears twice")
        ids.add(model_id)
        standard = _input_price(col[ROW_PRICE], name)
        prices: PriceSet = {"input_mtok": Price(standard), "output_mtok": Price(Decimal(0))}
        entries = [PriceEntry(None, prices, "unknown", ID)]
        if promo := promotions.get(model_id):
            intro, promo_standard, start = promo
            if promo_standard != standard:
                warnings.append(f"typesafe: {name}'s promotion ends at ${promo_standard} per Mtok, but the table "
                                f"says ${standard}; the table's price stands")
            else:
                entries = [PriceEntry(None, {**prices, "input_mtok": Price(intro)}, "unknown", ID),
                           PriceEntry(start, prices, "published", ID)]
        # Latest first: the first variant in effect on a day wins.
        variants = [Variant(REGIONAL, _scaled(e.prices, regional), e.start_date, e.basis, ID)
                    for e in reversed(entries)] if regional is not None else []
        notes = [s for s in prose if mentions(s, name)]
        lts = col.get(ROW_LTS, "")
        if lts and clean(lts) not in ("—", "-", "–"):
            notes.append(f"Long-term support: {clean(lts)}")
        for note in notes:
            if any(d > today for d in dates_in(note)):
                warnings.append(f"typesafe: {name} isn't available yet: {note}")
        context_window = None
        if context := col.get(ROW_CONTEXT):
            notes.append(f"Context length: {context}")
            m = _CONTEXT.match(context)
            if m:
                per_request = number(m.group(1))
                context_window = int(per_request) if per_request is not None else None
            else:
                warnings.append(f"typesafe: can't read {name}'s context length {context!r}; no context window")
        notes += long_context
        models.append(Model(
            id=model_id,
            provider_id=PROVIDER_ID,
            name=name,
            description=None,
            context_window=context_window,
            deprecated=False,
            price_comments=None,
            match=None,
            entries=entries,
            variants=variants,
            aliases=[a for a in aliases.get(model_id, []) if a != model_id],
            source=ID,
            source_url=MODELS_URL,
            notes=list(dict.fromkeys(notes)),
        ))
    for model_id in promotions.keys() - ids:
        warnings.append(f"typesafe: a promotion names {model_id}, which isn't in the Current models table")
    for target, names in aliases.items():
        if target not in ids:
            warnings.append(f"typesafe: aliases {names} point to {target}, which isn't in the Current models table")

    for title, section in sections.items():
        if title not in ("Current models", "Long context") and re.search(r"\$\s*\d", section.replace("\\$", "$")):
            warnings.append(f"typesafe: section {title!r} quotes prices this collector doesn't represent")
    return CollectResult(models=models, warnings=warnings)
