"""Devin's own prices, read from docs.devin.ai.

- **Per-model token rates**: ``desktop/models`` embeds a JS literal with one record per model and plan tier
  (``TEAMS_TIER_PRO``, ``TEAMS_TIER_DEVIN_ENTERPRISE``). The Pro tier is the model's price (the self-serve
  rate for usage beyond the quota, paid from on-demand credits); Enterprise rates that differ are a
  ``{"plan": "enterprise"}`` variant.
- **Dated changes in the page's prose** ("... is free until December 4, 2026 at 18:00 UTC. Afterward, ... cost
  $0.10 per million input tokens ...", "rates change on November 21, 2026 ... from $4 to $5 per million input
  tokens") become ``published`` entries (self-serve tab: the price; Enterprise tab: the variant; outside the
  tabs: both). A promotion without an explicit later price is a note.
  Day granularity: "until <date>" starts the new price on that date (on the next day if the stated time is
  12:00 UTC or later), "through <date>" on the next day, "on <date>" on that date.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser

from .catalog import Model, Price, PriceEntry, PriceSet, Variant
from .collector import CollectError, CollectResult, Fetch
from .parsing import clean, dates_in

ID = "devin-docs"
PROVIDER = "devin"

DOCS = "https://docs.devin.ai"
MODELS_URL = f"{DOCS}/desktop/models"

PRO_TIER = "TEAMS_TIER_PRO"
ENTERPRISE_TIER = "TEAMS_TIER_DEVIN_ENTERPRISE"
ENTERPRISE = {"plan": "enterprise"}

# embedded record field -> price key
FIELDS = {
    "input_cost_per_million_usd": "input_mtok",
    "cache_read_cost_per_million_usd": "cache_read_mtok",
    "cache_write_cost_per_million_usd": "cache_write_mtok",
    "output_cost_per_million_usd": "output_mtok",
}


# ---- embedded model data -------------------------------------------------------------------------------

_RECORD = re.compile(r"\{\\*\"tier\\*\"\s*:\s*[`\\\"]*(TEAMS_TIER_\w+)[`\\\"]*\s*,(.*?)\}", flags=re.S)
_FIELD = re.compile(r"\\*\"(\w+)\\*\"\s*:\s*(`[^`]*`|\\*\"[^\"\\]*\\*\"|-?[0-9.]+(?:[eE][-+]?\d+)?|true|false|null)")


def parse_records(html: bytes) -> list[dict[str, str]]:
    """The page's embedded model cost data -> one dict per (tier, model_uid), values as text."""
    text = html.decode("utf-8", errors="replace")
    seen: dict[tuple[str, str], dict[str, str]] = {}
    for tier, rest in _RECORD.findall(text):
        rec = {"tier": tier}
        for key, value in _FIELD.findall(rest):
            rec[key] = value.strip("`\\\"")
        if rec.get("model_uid"):
            seen.setdefault((tier, rec["model_uid"]), rec)
    if not seen:
        raise CollectError("desktop/models: the embedded model cost data (tier/model_uid records) is missing")
    return list(seen.values())


def _prices(rec: dict[str, str]) -> PriceSet:
    out = {}
    for name, key in FIELDS.items():
        if name in rec:
            try:
                out[key] = Price(Decimal(rec[name]))
            except InvalidOperation:
                continue
    return out


# ---- prose: paragraphs and the tab they sit in -------------------------------------------------------

_BLOCK = {"div", "p", "li", "ul", "ol", "table", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6", "section"}


class _Prose(HTMLParser):
    """Server-rendered text blocks, each with the tab panel (aria-labelledby) it's in, if any."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str | None, str]] = []
        self._text: list[str] = []
        self._skip = 0
        self._div_depth = 0
        self._panels: list[tuple[int, str]] = []
        self._spans: list[bool] = []

    def _flush(self) -> None:
        text = re.sub(r"\s+", " ", "".join(self._text)).strip()
        if text:
            self.blocks.append((self._panels[-1][1] if self._panels else None, text))
        self._text = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
            return
        attr = dict(attrs)
        if tag == "span":
            block = "data-as" in attr
            self._spans.append(block)
            if block:
                self._flush()
            return
        if tag in _BLOCK:
            self._flush()
        if tag == "div":
            self._div_depth += 1
            if attr.get("role") == "tabpanel":
                self._panels.append((self._div_depth, attr.get("aria-labelledby") or attr.get("id") or ""))

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
            return
        if tag == "span":
            if self._spans and self._spans.pop():
                self._flush()
            return
        if tag in _BLOCK:
            self._flush()
        if tag == "div":
            if self._panels and self._panels[-1][0] == self._div_depth:
                self._panels.pop()
            self._div_depth -= 1

    def handle_data(self, data):
        if not self._skip:
            self._text.append(data)


def paragraphs(html: bytes) -> list[tuple[str | None, str]]:
    """(scope, text) for each text block: scope 'pro' (self-serve tab), 'enterprise', 'legacy', None (no tab)."""
    p = _Prose()
    p.feed(html.decode("utf-8", errors="replace"))
    p.close()
    out = []
    for panel, text in p.blocks:
        scope = None
        if panel is not None:
            label = panel.lower()
            scope = "legacy" if "legacy" in label else "enterprise" if "enterprise" in label else (
                "pro" if "self-serve" in label or "self_serve" in label else "other")
        out.append((scope, text))
    return out


# ---- dated changes in the prose ------------------------------------------------------------------------

_PRICE_KEYS = [("cache read", "cache_read_mtok"), ("cache input", "cache_read_mtok"),
               ("cached input", "cache_read_mtok"), ("cache write", "cache_write_mtok"), ("input", "input_mtok"),
               ("output", "output_mtok")]
_PRICE = re.compile(r"\$([0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:/\s*1M|per (?:1M|million))?\s+"
                    r"(cache reads?|cache writes?|cache input|cached input|input|output)", flags=re.I)
_FROM_TO = re.compile(r"from \$([0-9][0-9,]*(?:\.[0-9]+)?) to \$([0-9][0-9,]*(?:\.[0-9]+)?) per (?:1M|million) "
                      r"(cache reads?|cache writes?|cached input|input|output)", flags=re.I)
_MONTH = (r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
          r"\s+\d{1,2},\s*\d{4}")
_UNTIL = re.compile(rf"\b(until|through|on)\s+({_MONTH})(?:\s+at\s+(\d{{1,2}}):(\d{{2}}))?", flags=re.I)
_EFFORTS = {"none", "no", "minimal", "low", "medium", "high", "xhigh", "max", "thinking", "fast", "priority"}


def _key(word: str) -> str:
    word = word.lower().rstrip("s")
    return next(k for w, k in _PRICE_KEYS if word.startswith(w))


def _start(kind: str, day: date, hour: str | None) -> date:
    kind = kind.lower()
    if kind == "through" or (kind == "until" and hour is not None and int(hour) >= 12):
        return day + timedelta(days=1)
    return day


@dataclass
class Change:
    scope: str  # pro, enterprise, both
    start: date
    prices: dict[str, Decimal]
    fast_factor: Decimal | None  # fast/priority variants change by this factor; None: they don't change
    text: str
    was: dict[str, Decimal] = field(default_factory=dict)  # the "from" prices, when stated


def family(label: str) -> tuple[str, bool]:
    """'GPT-5.6 Sol High Thinking Fast' -> ('GPT-5.6 Sol', True): the label without effort/speed words."""
    words = label.split()
    fast = False
    while len(words) > 1 and words[-1].lower() in _EFFORTS:
        fast = fast or words[-1].lower() in ("fast", "priority")
        words.pop()
    return " ".join(words), fast


def families_in(text: str, names: list[str]) -> list[str]:
    """Family names mentioned in `text`, longest first so 'SWE-2 Flash' isn't also read as 'SWE-2'."""
    found = []
    for name in sorted(names, key=len, reverse=True):
        pattern = re.compile(rf"(?<![\w.-]){re.escape(name)}(?![\w]|[.-]\w)", flags=re.I)
        if pattern.search(text):
            found.append(name)
            text = pattern.sub("\x00", text)
    return found


def parse_change(scope: str | None, text: str) -> Change | None:
    """A dated price change with explicit new prices in one paragraph, or None."""
    m = _FROM_TO.findall(text)
    if m:
        when = _UNTIL.search(text)
        if not when:
            return None
        start = _start(when.group(1), dates_in(when.group(2))[0], when.group(3))
        prices = {_key(k): Decimal(new.replace(",", "")) for _, new, k in m}
        was = {_key(k): Decimal(old.replace(",", "")) for old, _, k in m}
        return Change(scope or "both", start, prices, _fast_factor(text), text, was)
    sentences = re.split(r"(?<=[.;])\s+(?=[A-Z])", text)
    for i, sentence in enumerate(sentences):
        if "afterward" not in sentence.lower():
            continue
        before = " ".join(sentences[: i + 1])
        whens = list(_UNTIL.finditer(before))
        prices = {_key(k): Decimal(v.replace(",", "")) for v, k in _PRICE.findall(sentence)}
        if not whens or not prices:
            return None
        when = whens[-1]
        start = _start(when.group(1), dates_in(when.group(2))[0], when.group(3))
        return Change(scope or "both", start, prices, _fast_factor(text), text)
    return None


def _fast_factor(text: str) -> Decimal | None:
    if re.search(r"Fast mode costs twice", text, flags=re.I):
        return Decimal(2)
    return None


# ---- models ------------------------------------------------------------------------------------------


def build_models(html: bytes) -> tuple[list[Model], list[str]]:
    warnings: list[str] = []
    records = parse_records(html)
    by_uid: dict[str, dict[str, dict[str, str]]] = {}
    for rec in records:
        if rec["tier"] not in (PRO_TIER, ENTERPRISE_TIER):
            warnings.append(f"devin: ignored unknown plan tier {rec['tier']} for {rec['model_uid']}")
            continue
        by_uid.setdefault(rec["model_uid"], {})[rec["tier"]] = rec

    blocks = paragraphs(html)
    as_of = next((d for _, t in blocks if "as of" in t and (d := dates_in(t[t.find("as of"):])[:1])), None)
    common = ("Per-1M-token rates for usage beyond a self-serve plan's quota (paid from on-demand credits); quota "
              "consumption can differ from these rates.")
    if as_of:
        common += f" The models page states its tables show prices as of {as_of[0]}."

    names: dict[str, list[tuple[str, bool]]] = {}  # family -> [(uid, fast)]
    for uid, tiers in by_uid.items():
        label = (tiers.get(PRO_TIER) or tiers[ENTERPRISE_TIER]).get("label") or uid
        fam, fast = family(clean(label))
        names.setdefault(fam, []).append((uid, fast))

    changes: dict[str, list[Change]] = {}
    notes: dict[str, list[str]] = {}
    for scope, text in blocks:
        if not dates_in(text) or not re.search(r"free|% off|promotion|introductory|pric|rates? change|cost", text,
                                               flags=re.I):
            continue
        fams = families_in(text, list(names))
        if not fams:
            continue
        label = {"pro": "Self-serve: ", "enterprise": "Enterprise (ACUs): ", "legacy": "Legacy enterprise "
                 "(credits): "}.get(scope or "", "")
        change = parse_change(scope, text) if scope in (None, "pro", "enterprise") else None
        for fam in fams:
            for uid, fast in names[fam]:
                notes.setdefault(uid, []).append(label + text)
                if change is None:
                    continue
                if fast and change.fast_factor is None:
                    notes[uid].append("The dated change above doesn't state a price for this fast variant; not "
                                      "applied.")
                    continue
                factor = change.fast_factor if fast else Decimal(1)
                changes.setdefault(uid, []).append(Change(
                    change.scope, change.start, {k: v * factor for k, v in change.prices.items()}, None, text,
                    {k: v * factor for k, v in change.was.items()}))

    models = []
    for uid, tiers in by_uid.items():
        pro, ent = tiers.get(PRO_TIER), tiers.get(ENTERPRISE_TIER)
        rec = pro or ent
        base = _prices(rec)
        model_notes = [common]
        if pro is None:
            model_notes.append("Listed for Enterprise only; these are the Enterprise rates.")
        mult = (pro or {}).get("credit_multiplier") or (ent or {}).get("credit_multiplier")
        if mult:
            model_notes.append(f"Legacy enterprise (credit-based) plans: {mult} credits per message.")
        model_notes += notes.get(uid, [])

        entries = [PriceEntry(None, base, "unknown", ID)]
        ent_dated: list[Variant] = []
        # Enterprise rates that differ from Pro. Where they're equal, the enterprise price follows Pro's dated
        # changes (same list price), unless the Enterprise tab states its own.
        differ = ({k: p for k, p in _prices(ent).items() if base.get(k) != p}
                  if pro is not None and ent is not None else {})
        for ch in sorted(changes.get(uid, []), key=lambda c: c.start):
            for key, old in ch.was.items():
                current = entries[-1].prices.get(key)
                if current is not None and current.base != old:
                    warnings.append(f"devin: {uid} {key} is {current.base} on the page's table but the prose says it "
                                    f"changes from {old}")
            if ch.scope in ("pro", "both") and pro is not None:
                prices = {**entries[-1].prices, **{k: Price(v) for k, v in ch.prices.items()}}
                if prices != entries[-1].prices:
                    entries.append(PriceEntry(ch.start, prices, "published", ID))
            if ent is None or ch.scope == "pro":
                continue
            # An enterprise-tab change, or one for both plans where the enterprise rate is its own.
            ent_change = {k: Price(v) for k, v in ch.prices.items()
                          if ch.scope == "enterprise" or pro is None or k in differ}
            if ent_change and pro is not None:
                ent_dated.append(Variant(ENTERPRISE, ent_change, ch.start, "published", ID))
            elif ent_change:  # enterprise-only model: its entries are the enterprise rates
                entries.append(PriceEntry(ch.start, {**entries[-1].prices, **ent_change}, "published", ID))
        variants = sorted(ent_dated, key=lambda v: v.start_date, reverse=True)  # latest first: it wins per key
        if differ:
            variants.append(Variant(ENTERPRISE, differ, None, "unknown", ID))
        models.append(Model(
            id=uid.lower(), provider_id=PROVIDER, name=clean(rec.get("label") or uid), description=None,
            context_window=None, deprecated=False, price_comments=None, match=None, entries=entries,
            variants=variants, aliases=[], source=ID, source_url=MODELS_URL, notes=model_notes,
        ))
    return models, warnings


# ---- the collector -----------------------------------------------------------------------------------


class DevinCollector:
    id = ID
    provider_id = PROVIDER
    urls = [MODELS_URL]
    min_models = 50

    async def collect(self, fetch: Fetch) -> CollectResult:
        models, warnings = build_models(await fetch(MODELS_URL))
        return CollectResult(models, warnings)
