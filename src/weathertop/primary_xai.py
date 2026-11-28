"""xAI's own prices: the developer docs' models page and pricing page, both as markdown.

What the pages give and how it is represented:
- Models page, `### Text API Pricing`: input, cached input (cache_read_mtok) and output per model, with the
  context window. A model listed twice, "(< 200k prompt tokens)" and "(≥ 200k prompt tokens)", has long-context
  pricing: the footnote says a request whose prompt *reaches* the threshold is billed at the higher rate for
  all its tokens. A tier here applies once input tokens *exceed* `start`, so "≥ N" is a tier starting at N - 1
  (and "> N" one starting at N). The pricing page repeats the table; a difference from the models page is a
  warning (the models page is served).
- Models page, `### Voice Pricing`: "Speech to Speech (<model>)" rows -> audio_hours (per minute and per hour,
  which must agree) and input_text_messages_kcount ("$0.004 / text input"). Rows without a model id (speech to
  text, text to speech) are warnings.
- Models page, `### Image & Video Pricing`: per image and per second of video. units.yml has no such units, so
  each row is a warning.
- Pricing page, `### Tool Invocation Costs`: Web Search -> web_searches_kcount, Code Execution ->
  code_executions_kcount, on every text model. Tools priced per item or with no unit of their own (X Search
  per post and profile, file attachment and collections search) are warnings; "Token-based" tools are the
  token prices.
- Pricing page, `## Batch API Pricing`: "**N% off standard rates**" and the model list under it -> variant
  {"processing": "batch"}, every token price (and tier) scaled, as the page says the discount applies to all
  token types.
- `## Priority Processing Pricing`: "**2x** premium over standard rates" on all token types -> variant
  {"service_tier": "priority"} on every text model.
- `## US Regional Endpoint Pricing`: "**1.1x** the global token rates" for the models the table names ->
  variant {"region": "regional"}. The worked example ("For `grok-4.7` this is $2.20 / ...") is checked.
- The page doesn't say how batch, priority and the regional endpoint combine (priority isn't available for
  batch requests), so no combined variants are made.
- `## Grok 4.7 Fast pricing (Cursor and Grok Build only)`: not on the public API -> a note on that model.
- Any other section that quotes a dollar amount (file storage, downloads, the usage-guidelines fee) is a
  warning.

The page names model ids directly ("grok-4.7"). Its alias rule (`<modelname>`, `-latest`, `-<date>`) names no
concrete aliases, so none are added here; genai-prices' match rules cover them (merge.py).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from .catalog import Model, Price, PriceEntry, PriceSet, Tier, Variant
from .collector import CollectError, CollectResult, Fetch
from .parsing import Table, clean, md_sections, md_tables, number

ID = "xai-docs"
PROVIDER_ID = "xai"
DOCS = "https://docs.x.ai/developers"
MODELS_URL = f"{DOCS}/models.md"
PRICING_URL = f"{DOCS}/pricing.md"

BATCH = {"processing": "batch"}
PRIORITY = {"service_tier": "priority"}
REGIONAL = {"region": "regional"}

TEXT_COLUMNS = {
    "model": None,
    "context": None,
    "input / 1m tokens": "input_mtok",
    "cached input / 1m tokens": "cache_read_mtok",
    "output / 1m tokens": "output_mtok",
}
MEDIA_COLUMNS = ["model", "cost"]
VOICE_COLUMNS = ["mode", "cost"]
TOOL_COLUMNS = ["tool", "tool name", "description", "cost / 1k calls"]
# Tool -> price key (per 1,000 calls). Other tools with a dollar price are warnings.
TOOL_KEYS = {"web search": "web_searches_kcount", "code execution": "code_executions_kcount"}
TOKEN_KEYS = ("input_mtok", "cache_read_mtok", "output_mtok")

_AMOUNT = r"([0-9][0-9,]*(?:\.[0-9]+)?)"
_PRICE = re.compile(r"\$" + _AMOUNT)
_MODEL_ID = re.compile(r"[a-z0-9][a-z0-9.\-]*")
_ROW_NAME = re.compile(r"^([a-z0-9][a-z0-9.\-]*)(?:\s+\((<|≤|<=|≥|>=|>)\s*([0-9.]+\s*[kKmM]?) prompt tokens\))?$")
_WHOLE_REQUEST = re.compile(r"reaches the listed token threshold are billed at the higher rate for all tokens "
                            r"in the request")
_SPEECH = re.compile(r"^Speech to Speech \(([a-z0-9][a-z0-9.\-]*)\)(?:\s*[—–-]\s*(Deprecated))?$")
_SPEECH_COST = re.compile(r"^\$" + _AMOUNT + r" / min \(\$" + _AMOUNT + r" / hr\)\s*\$" + _AMOUNT
                          + r" / text input$")


class XaiDocsCollector:
    id = ID
    provider_id = PROVIDER_ID
    urls = [MODELS_URL, PRICING_URL]
    min_models = 5

    async def collect(self, fetch: Fetch) -> CollectResult:
        models = await fetch(MODELS_URL)
        pricing = await fetch(PRICING_URL)
        return parse(models, pricing)


@dataclass
class _Text:
    """One model of a Text API Pricing table."""

    model_id: str
    context: str
    prices: dict[str, Price]
    notes: list[str] = field(default_factory=list)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _tidy(d: Decimal) -> Decimal:
    return d.quantize(Decimal(1)) if d == d.to_integral_value() else d.normalize()


def _one_table(tables: list[Table], heading: str, where: str, *, required: bool = True) -> Table | None:
    found = [t for t in tables if t.heading == heading]
    if not found:
        if required:
            raise CollectError(f"xai: no table under {heading!r} on the {where}")
        return None
    if len(found) > 1:
        raise CollectError(f"xai: {len(found)} tables under {heading!r} on the {where}, expected one")
    return found[0]


def _dollars(cell: str, where: str) -> Decimal:
    m = re.fullmatch(r"\$" + _AMOUNT, cell.strip())
    if not m:
        raise CollectError(f"xai: can't read price {cell!r} ({where})")
    return Decimal(m.group(1).replace(",", ""))


def _tier_start(op: str, threshold: str, where: str) -> int:
    n = number(threshold)
    if n is None:
        raise CollectError(f"xai: can't read threshold {threshold!r} ({where})")
    # "≥ N" (the request reaches N) is "more than N - 1" in tier terms.
    return int(n) - 1 if op in ("≥", ">=") else int(n)


def parse_text_table(text: str, where: str) -> list[_Text]:
    """The `Text API Pricing` table -> models with their (tiered) token prices."""
    table = _one_table(md_tables(text), "Text API Pricing", where)
    assert table is not None
    header = [_norm(h) for h in table.header]
    unknown = [h for h in header if h not in TEXT_COLUMNS]
    missing = [c for c in TEXT_COLUMNS if c not in header]
    if unknown or missing:
        raise CollectError(f"xai: Text API Pricing columns changed ({where}): unknown {unknown}, missing {missing}")
    base: dict[str, tuple[str, dict[str, Decimal], int | None]] = {}  # id -> (context, prices, threshold)
    long: dict[str, tuple[int, dict[str, Decimal]]] = {}
    order: list[str] = []
    for row in table.rows:
        if len(row) != len(header):
            raise CollectError(f"xai: Text API Pricing row {row} has {len(row)} cells, expected {len(header)}")
        cells = dict(zip(header, row, strict=True))
        m = _ROW_NAME.match(cells["model"])
        if not m:
            raise CollectError(f"xai: unexpected model cell {cells['model']!r} ({where})")
        model_id, op, threshold = m.group(1), m.group(2), m.group(3)
        prices = {key: _dollars(cells[col], f"{where} / {cells['model']} / {col}")
                  for col, key in TEXT_COLUMNS.items() if key}
        if op in (None, "<", "≤", "<="):
            if model_id in base:
                raise CollectError(f"xai: {model_id} has two base rows ({where})")
            start = None
            if op is not None:
                start = _tier_start("≥" if op == "<" else ">", threshold, where)
            base[model_id] = (cells["context"], prices, start)
            order.append(model_id)
        else:
            if model_id in long:
                raise CollectError(f"xai: {model_id} has two long-context rows ({where})")
            long[model_id] = (_tier_start(op, threshold, where), prices)
    out = []
    for model_id in order:
        context, prices, start = base[model_id]
        tier = long.pop(model_id, None)
        if (start is None) != (tier is None) or (tier is not None and tier[0] != start):
            raise CollectError(f"xai: {model_id}'s short- and long-context rows don't pair up ({where})")
        out.append(_Text(model_id, context, {
            key: Price(value, (Tier(tier[0], tier[1][key]),) if tier else ())
            for key, value in prices.items()
        }))
    if long:
        raise CollectError(f"xai: long-context rows without a base row: {sorted(long)} ({where})")
    if any(p.tiers for t in out for p in t.prices.values()) and not _WHOLE_REQUEST.search(" ".join(text.split())):
        raise CollectError(f"xai: long-context rows but no footnote saying the higher rate applies to the whole "
                           f"request ({where})")
    return out


def _voice(text: str, warnings: list[str]) -> list[Model]:
    table = _one_table(md_tables(text), "Voice Pricing", "models page", required=False)
    if table is None:
        warnings.append("xai: no Voice Pricing table on the models page")
        return []
    if [_norm(h) for h in table.header] != VOICE_COLUMNS:
        raise CollectError(f"xai: Voice Pricing columns changed: {table.header}")
    models = []
    for row in table.rows:
        if len(row) != 2:
            raise CollectError(f"xai: Voice Pricing row {row} doesn't have 2 cells")
        mode, cost = row
        m = _SPEECH.match(mode)
        if not m:
            warnings.append(f"xai: voice price not represented (no model id): {mode}: {cost}")
            continue
        c = _SPEECH_COST.match(cost)
        if not c:
            raise CollectError(f"xai: can't read voice price {cost!r} ({mode})")
        per_min, per_hour, per_text = (Decimal(g.replace(",", "")) for g in c.groups())
        if per_min * 60 != per_hour:
            raise CollectError(f"xai: {mode}: ${per_min} / min and ${per_hour} / hr disagree")
        prices: PriceSet = {
            "audio_hours": Price(per_hour),
            "input_text_messages_kcount": Price(_tidy(per_text * 1000)),
        }
        note = f"Speech to speech: ${per_min} / min (${per_hour} / hr), ${per_text} / text input"
        models.append(_model(m.group(1), prices, [], deprecated=m.group(2) is not None, context=None, notes=[note]))
    return models


def _media(text: str, warnings: list[str]) -> None:
    table = _one_table(md_tables(text), "Image & Video Pricing", "models page", required=False)
    if table is None:
        warnings.append("xai: no Image & Video Pricing table on the models page")
        return
    if [_norm(h) for h in table.header] != MEDIA_COLUMNS:
        raise CollectError(f"xai: Image & Video Pricing columns changed: {table.header}")
    for row in table.rows:
        warnings.append(f"xai: image/video price not represented (no per-image or per-second unit): "
                        f"{' / '.join(row[:1])}: {' '.join(row[1:])}")


@dataclass
class _Tools:
    prices: dict[str, Decimal] = field(default_factory=dict)


def _tools(text: str, warnings: list[str]) -> _Tools:
    tools = _Tools()
    table = _one_table(md_tables(text), "Tool Invocation Costs", "pricing page", required=False)
    if table is None:
        warnings.append("xai: no Tool Invocation Costs table on the pricing page; no tool prices")
        return tools
    if [_norm(h) for h in table.header] != TOOL_COLUMNS:
        raise CollectError(f"xai: Tool Invocation Costs columns changed: {table.header}")
    for row in table.rows:
        if len(row) != 4:
            raise CollectError(f"xai: tool row {row} doesn't have 4 cells")
        tool, names, _, cost = row
        key = TOOL_KEYS.get(_norm(tool))
        if key and re.fullmatch(r"\$" + _AMOUNT, cost.strip()):
            tools.prices[key] = _dollars(cost, f"tools / {tool}")
        elif _norm(cost) == "token-based":
            continue  # billed as the model's tokens
        elif _norm(cost) == "image api rates":
            continue  # the Image & Video table's prices (warned about there)
        else:
            per = "" if "/" in cost else " per 1k calls"
            warnings.append(f"xai: tool price not represented: {tool} ({names}): {cost}{per}")
    for tool, key in TOOL_KEYS.items():
        if key not in tools.prices:
            warnings.append(f"xai: no '{tool}' price ('$N' per 1k calls) in the tools table")
    return tools


def _batch(section: str, warnings: list[str]) -> dict[str, Decimal]:
    """Model id -> batch price factor (0.8 for '20% off')."""
    if not section:
        warnings.append("xai: no 'Batch API Pricing' section; no batch variants")
        return {}
    if "applies to all token types" not in " ".join(section.split()):
        warnings.append("xai: the batch section doesn't say its discount applies to all token types; "
                        "no batch variants")
        return {}
    out: dict[str, Decimal] = {}
    factor: Decimal | None = None
    for line in section.splitlines():
        stripped = line.strip()
        bold = re.fullmatch(r"\*\*(.+)\*\*", stripped)
        if bold:
            m = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)% off standard rates", bold.group(1).strip())
            if m:
                factor = 1 - Decimal(m.group(1)) / 100
            else:
                warnings.append(f"xai: batch group {bold.group(1)!r} not understood; its models get no batch "
                                f"variant")
                factor = None
            continue
        item = re.fullmatch(r"[-*]\s+`?([^`\s]+)`?", stripped)
        if item and factor is not None:
            out[item.group(1).lower()] = factor
        elif stripped and not item:
            factor = None
    if not out:
        warnings.append("xai: no '**N% off standard rates**' model list in the batch section; no batch variants")
    return out


def _multiplier(section: str, pattern: str, label: str, warnings: list[str]) -> Decimal | None:
    m = re.search(pattern, " ".join(section.split()))
    if not m:
        warnings.append(f"xai: no {label} multiplier found; no {label} variants")
        return None
    return Decimal(m.group(1))


def _regional_models(section: str) -> list[str]:
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 2 and clean(cells[0]).lower() == "models":
            return [i.lower() for i in re.findall(r"`([^`]+)`", "|".join(cells[1:]))]
    return []


def _scale_set(prices: PriceSet, factor: Decimal) -> PriceSet:
    return {
        k: Price(_tidy(p.base * factor), tuple(Tier(t.start, _tidy(t.price * factor)) for t in p.tiers))
        for k, p in prices.items() if k in TOKEN_KEYS
    }


def _check_regional_example(section: str, factor: Decimal, texts: dict[str, _Text], warnings: list[str]) -> None:
    """'For `grok-4.7` this is $2.20 / $0.55 / $6.60 per 1M tokens (input / cached input / output) below 200k
    prompt tokens, and $4.40 / $1.10 / $13.20 from 200k.' against our scaled prices."""
    flat = " ".join(section.split())
    m = re.search(r"For `([^`]+)` this is (.+?) per 1M tokens \(input / cached input / output\) below .+? prompt "
                  r"tokens, and (.+?) from", flat)
    if not m:
        return
    model = texts.get(m.group(1).lower())
    if model is None:
        warnings.append(f"xai: the regional example names {m.group(1)!r}, which has no text price")
        return
    stated_base = [Decimal(x.replace(",", "")) for x in _PRICE.findall(m.group(2))]
    stated_long = [Decimal(x.replace(",", "")) for x in _PRICE.findall(m.group(3))]
    ours = _scale_set(model.prices, factor)
    base = [ours[k].base for k in TOKEN_KEYS]
    long = [ours[k].tiers[0].price if ours[k].tiers else None for k in TOKEN_KEYS]
    if stated_base != base or stated_long != long:
        warnings.append(f"xai: the regional example for {model.model_id} ({stated_base}, {stated_long}) isn't "
                        f"{factor}x its listed prices ({base}, {long})")


def _model(model_id: str, prices: PriceSet, variants: list[Variant], *, deprecated: bool, context: str | None,
           notes: list[str]) -> Model:
    window = number(context) if context else None
    return Model(
        id=model_id,
        provider_id=PROVIDER_ID,
        name=model_id,
        description=None,
        context_window=int(window) if window is not None else None,
        deprecated=deprecated,
        price_comments=None,
        match=None,
        entries=[PriceEntry(None, prices, "unknown", ID)],
        variants=variants,
        aliases=[],
        source=ID,
        source_url=MODELS_URL,
        notes=list(dict.fromkeys(notes)),
    )


def _variant(when: dict[str, str], prices: PriceSet) -> Variant:
    return Variant(dict(when), prices, None, "unknown", ID)


def _sentences(section: str) -> list[str]:
    prose = " ".join(clean(line) for line in section.splitlines()
                     if line.strip() and not line.lstrip().startswith(("|", ">")))
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\[])", prose) if s.strip()]


CONSUMED = {"Text API Pricing", "Image & Video Pricing", "Voice Pricing", "Tools Pricing", "Token Costs",
            "Tool Invocation Costs", "Batch API Pricing", "Priority Processing Pricing",
            "US Regional Endpoint Pricing"}


def parse(models_page: bytes, pricing_page: bytes) -> CollectResult:
    models_text = models_page.decode("utf-8")
    pricing_text = pricing_page.decode("utf-8")
    warnings: list[str] = []

    texts = {t.model_id: t for t in parse_text_table(models_text, "models page")}
    if not texts:
        raise CollectError("xai: no models in the models page's Text API Pricing table")
    listed: dict[str, _Text] = {}
    if any(t.heading == "Text API Pricing" for t in md_tables(pricing_text)):
        listed = {t.model_id: t for t in parse_text_table(pricing_text, "pricing page")}
    else:
        warnings.append("xai: no Text API Pricing table on the pricing page to check the models page against")
    for model_id, t in listed.items():
        if model_id not in texts:
            warnings.append(f"xai: {model_id} is on the pricing page but not the models page; not served")
        elif t.prices != texts[model_id].prices:
            warnings.append(f"xai: the pricing page prices {model_id} differently from the models page "
                            f"(the models page is served)")
    for model_id in texts:
        if listed and model_id not in listed:
            warnings.append(f"xai: {model_id} is on the models page but not the pricing page")

    sections = md_sections(pricing_text)
    tools = _tools(pricing_text, warnings)
    batch = _batch(sections.get("Batch API Pricing", ""), warnings)
    for model_id in batch:
        if model_id not in texts:
            warnings.append(f"xai: batch discount for {model_id}, which has no text price; ignored")
    priority_section = sections.get("Priority Processing Pricing", "")
    priority = _multiplier(priority_section, r"billed at a \*\*([0-9.]+)x\*\* premium over standard rates",
                           "priority", warnings)
    if priority is not None and "applies to all token types" not in " ".join(priority_section.split()):
        warnings.append("xai: the priority section doesn't say its multiplier applies to all token types; "
                        "no priority variants")
        priority = None
    priority_notes = [s for s in _sentences(priority_section) if "only billed at the priority rate" in s]

    regional_section = sections.get("US Regional Endpoint Pricing", "")
    regional = _multiplier(regional_section, r"billed at \*\*([0-9.]+)x\*\* the global token rates",
                           "US regional endpoint", warnings)
    regional_ids = _regional_models(regional_section) if regional is not None else []
    if regional is not None:
        if not regional_ids:
            warnings.append("xai: the US regional endpoint table names no models; no regional variants")
        for model_id in regional_ids:
            if model_id not in texts:
                warnings.append(f"xai: US regional endpoint for {model_id}, which has no text price; ignored")
        _check_regional_example(regional_section, regional, texts, warnings)

    fast_notes: dict[str, list[str]] = {}
    for title, body in sections.items():
        m = re.match(r"^(Grok [0-9.]+) Fast pricing\b", title)
        if m:
            target = m.group(1).lower().replace(" ", "-")
            note = f"{title}: " + " ".join(_sentences(body)[:4])
            if target in texts:
                fast_notes.setdefault(target, []).append(note)
            else:
                warnings.append(f"xai: section {title!r} names a model with no text price; not represented")

    models: list[Model] = []
    for model_id, t in texts.items():
        standard: PriceSet = dict(t.prices)
        for key, value in tools.prices.items():
            standard[key] = Price(value)
        variants: list[Variant] = []
        if model_id in batch:
            variants.append(_variant(BATCH, _scale_set(t.prices, batch[model_id])))
        if priority is not None:
            variants.append(_variant(PRIORITY, _scale_set(t.prices, priority)))
        if regional is not None and model_id in regional_ids:
            variants.append(_variant(REGIONAL, _scale_set(t.prices, regional)))
        notes = [*(priority_notes if priority is not None else []), *fast_notes.get(model_id, [])]
        models.append(_model(model_id, standard, variants, deprecated=False, context=t.context, notes=notes))

    _media(models_text, warnings)
    for voice in _voice(models_text, warnings):
        if voice.id in texts:
            raise CollectError(f"xai: {voice.id} is both a text and a voice model")
        models.append(voice)

    for title, body in sections.items():
        if title in CONSUMED or title in ("Pricing", "") or re.match(r"^Grok [0-9.]+ Fast pricing\b", title):
            continue
        if re.search(r"\$\s*\d", body):
            warnings.append(f"xai: section {title!r} of the pricing page quotes prices this collector doesn't "
                            f"represent")
    return CollectResult(models=models, warnings=warnings)
