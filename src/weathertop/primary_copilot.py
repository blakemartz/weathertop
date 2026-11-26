"""GitHub Copilot's own prices, read from the github/docs repository (CC-BY-4.0).

- **Per-model token prices**: ``data/tables/copilot/models-and-pricing.yml`` (one row per model and context
  tier) and ``image-models-and-pricing.yml``. Since 2026-06-01 Copilot usage is charged in GitHub AI Credits
  ($0.01 each) at these per-token rates.
- **History**: every commit of ``models-and-pricing.yml`` (GitHub commits API, one call per collect; the file
  at each commit through raw.githubusercontent.com, immutable by sha). A model's first appearance and every
  price change become ``observed`` entries dated by the commit (UTC). The file starts on 2026-04-27, so
  there is no primary data before that.
- **Footnotes** on the models-and-pricing docs page explain promotions; an explicit "Starting <date>, pricing
  is ..." becomes a ``published`` entry.
- **Docs variables**: ``data/variables/copilot.yml`` and ``data/variables/product.yml`` fill the ``{% data
  variables.* %}`` references in the docs page's footnotes, and give the value of one AI credit.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import yaml

from .catalog import Model, Price, PriceEntry, PriceSet, Tier
from .collector import CollectError, CollectResult, Fetch
from .parsing import dates_in, money

ID = "github-docs-copilot"
PROVIDER = "github-copilot"

REPO = "github/docs"
PRICING_PATH = "data/tables/copilot/models-and-pricing.yml"


def raw_url(path: str, ref: str = "main") -> str:
    return f"https://raw.githubusercontent.com/{REPO}/{ref}/{path}"


PRICING_URL = raw_url(PRICING_PATH)
IMAGE_URL = raw_url("data/tables/copilot/image-models-and-pricing.yml")
DEPRECATIONS_URL = raw_url("data/tables/copilot/model-deprecation-history.yml")
RELEASE_URL = raw_url("data/tables/copilot/model-release-status.yml")
VARIABLES_URL = raw_url("data/variables/copilot.yml")
PRODUCT_URL = raw_url("data/variables/product.yml")
PAGE_URL = raw_url("content/copilot/reference/copilot-billing/models-and-pricing.md")
COMMITS_URL = f"https://api.github.com/repos/{REPO}/commits?path={PRICING_PATH}&per_page=100"

# models-and-pricing.yml column -> price key
FIELDS = {
    "input": "input_mtok",
    "cached_input": "cache_read_mtok",
    "output": "output_mtok",
    "cache_write": "cache_write_mtok",
}
# image-models-and-pricing.yml column -> price key
IMAGE_FIELDS = {
    "text_input": "input_mtok",
    "cached_text_input": "cache_read_mtok",
    "image_input": "input_image_mtok",
    "cached_image_input": "cache_image_read_mtok",
    "image_output": "output_image_mtok",
}

_FOOTNOTE_REF = re.compile(r"\[\^([^\]]*)\]")


def model_ref(name: str) -> str:
    """GitHub's display name to a model id: 'GPT-5.4 nano' -> 'gpt-5.4-nano'.

    Footnote markers ('Gemini 3.8 Flash[^promo]') and '(preview)' are dropped; other qualifiers such as
    '(fast mode)' are kept, so a separately priced mode doesn't match the base model. (Same rule as
    crosscheck.copilot_model_ref.)
    """
    name = _FOOTNOTE_REF.sub("", name)
    name = re.sub(r"\(\s*preview\s*\)", "", name, flags=re.IGNORECASE)
    name = re.sub(r"[()]", "", name)
    return re.sub(r"\s+", "-", name.strip().lower())


def display_name(name: str) -> str:
    return re.sub(r"\s+", " ", _FOOTNOTE_REF.sub("", name)).strip()


def _dollars(value: Any) -> Decimal | None:
    """'$1.75' -> 1.75; 'Not applicable', '', None -> None."""
    if value is None:
        return None
    text = str(value).strip().replace("$", "").replace(",", "")
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _threshold(value: Any) -> int | None:
    """'> 200K' -> 200000 (a long-context tier); '≤ 200K', 'Not applicable', None -> None (the base row)."""
    m = re.match(r"\s*>\s*([\d.]+)\s*([KM]?)", str(value or ""), re.IGNORECASE)
    if not m:
        return None
    return int(Decimal(m.group(1)) * {"": 1, "K": 1_000, "M": 1_000_000}[m.group(2).upper()])


def _rows(body: bytes, what: str) -> list[dict[str, Any]]:
    try:
        rows = yaml.safe_load(body)
    except yaml.YAMLError as e:
        raise CollectError(f"{what}: not valid YAML ({e})") from e
    if not isinstance(rows, list):
        raise CollectError(f"{what}: expected a list of rows, got {type(rows).__name__}")
    return [r for r in rows if isinstance(r, dict)]


# ---- per-model token prices --------------------------------------------------------------------------


@dataclass
class Row:
    """One model of models-and-pricing.yml (its base and long-context rows merged)."""

    id: str
    name: str
    prices: PriceSet
    footnotes: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    release_status: str | None = None


def parse_pricing(body: bytes, warnings: list[str] | None = None) -> dict[str, Row]:
    """models-and-pricing.yml -> model id -> Row. '> NK' rows become tiers starting at N*1000 input tokens."""
    warnings = warnings if warnings is not None else []
    base: dict[str, Row] = {}
    tiers: dict[str, dict[str, list[Tier]]] = {}
    for row in _rows(body, "models-and-pricing.yml"):
        raw_name = str(row.get("model") or "").strip()
        if not raw_name:
            continue
        mid = model_ref(raw_name)
        above = _threshold(row.get("threshold"))
        prices = {key: p for col, key in FIELDS.items() if (p := _dollars(row.get(col))) is not None}
        if above is not None:
            for key, price in prices.items():
                tiers.setdefault(mid, {}).setdefault(key, []).append(Tier(above, price))
            continue
        if mid in base:
            warnings.append(f"copilot: {raw_name!r} has more than one base row; kept the first")
            continue
        entry = Row(mid, display_name(raw_name), {k: Price(v) for k, v in prices.items()},
                    footnotes=_FOOTNOTE_REF.findall(raw_name), release_status=row.get("release_status"))
        if row.get("notes"):
            entry.notes.append(str(row["notes"]).strip())
        base[mid] = entry
    for mid, by_key in tiers.items():
        if mid not in base:
            warnings.append(f"copilot: {mid!r} has a long-context row but no base row; skipped")
            continue
        for key, key_tiers in by_key.items():
            if key not in base[mid].prices:
                warnings.append(f"copilot: {mid!r} prices {key} above a threshold but not below it; skipped")
                continue
            ordered = tuple(sorted(key_tiers, key=lambda t: t.start))
            base[mid].prices[key] = Price(base[mid].prices[key].base, ordered)
    return base


def parse_image_pricing(body: bytes) -> dict[str, Row]:
    out: dict[str, Row] = {}
    for row in _rows(body, "image-models-and-pricing.yml"):
        raw_name = str(row.get("model") or "").strip()
        if not raw_name:
            continue
        prices = {key: Price(p) for col, key in IMAGE_FIELDS.items() if (p := _dollars(row.get(col))) is not None}
        r = Row(model_ref(raw_name), display_name(raw_name), prices, footnotes=_FOOTNOTE_REF.findall(raw_name),
                release_status=row.get("release_status"))
        r.notes.append("Image generation model: billed separately from the session's model; text sent to it is "
                       "text input, images sent are image input, the generated image is image output.")
        out[r.id] = r
    return out


def parse_deprecations(body: bytes) -> dict[str, date]:
    """model-deprecation-history.yml -> model id -> retirement date."""
    out: dict[str, date] = {}
    for row in _rows(body, "model-deprecation-history.yml"):
        name, when = row.get("name"), row.get("retirement_date")
        if not name or not when:
            continue
        try:
            day = when if isinstance(when, date) else date.fromisoformat(str(when).strip())
        except ValueError:
            continue
        out[model_ref(str(name))] = day
    return out


def parse_release_status(body: bytes) -> dict[str, str]:
    return {model_ref(str(r["name"])): str(r.get("release_status") or "")
            for r in _rows(body, "model-release-status.yml") if r.get("name")}


# ---- footnotes on the docs page ----------------------------------------------------------------------

_LIQUID_VAR = re.compile(r"\{%-?\s*data\s+variables\.(\w+)\.([\w-]+)\s*-?%\}")
_PER_1M = re.compile(r"\$([0-9][0-9,]*(?:\.[0-9]+)?) per 1M (cached input|cache write|input|output) tokens", re.I)
_PER_1M_KEYS = {"input": "input_mtok", "cached input": "cache_read_mtok", "cache write": "cache_write_mtok",
                "output": "output_mtok"}


def resolve_liquid(text: str, variables: dict[str, dict[str, str]]) -> str:
    """'{% data variables.copilot.gemini_38_flash %}' -> the variable's value (or its key if unknown)."""

    def repl(m: re.Match[str]) -> str:
        return variables.get(m.group(1), {}).get(m.group(2), m.group(2))

    return _LIQUID_VAR.sub(repl, text)


def parse_footnotes(body: bytes, variables: dict[str, dict[str, str]] | None = None) -> dict[str, str]:
    """'[^key]: text' definitions on the docs page -> key -> text (liquid variables resolved)."""
    text = body.decode("utf-8", errors="replace")
    out = {}
    for m in re.finditer(r"^\[\^([^\]]+)\]:\s*(.+)$", text, flags=re.M):
        out[m.group(1)] = resolve_liquid(m.group(2).strip(), variables or {})
    return out


def scheduled_prices(text: str) -> tuple[date, dict[str, Decimal]] | None:
    """'Starting December 1, 2026, pricing is $4.00 per 1M input tokens, ...' -> (date, {price_key: price})."""
    m = re.search(r"Starting ([A-Z][a-z]+ \d{1,2}, \d{4}),?\s*(?:the )?(?:standard )?pric(?:ing|es?) (?:is|are|will be)"
                  r"(.+?)(?:\.\s|\.$|$)", text)
    if not m:
        return None
    days = dates_in(m.group(1))
    prices = {_PER_1M_KEYS[k.lower()]: Decimal(v.replace(",", "")) for v, k in _PER_1M.findall(m.group(2))}
    if not days or not prices:
        return None
    return days[0], prices


# ---- history -----------------------------------------------------------------------------------------


def parse_commits(body: bytes) -> list[tuple[str, date]]:
    """GitHub commits API JSON -> [(sha, UTC commit date)], oldest first."""
    try:
        data = json.loads(body)
    except ValueError as e:
        raise CollectError(f"commits API: not JSON ({e})") from e
    if not isinstance(data, list):
        raise CollectError(f"commits API: expected a list, got {str(data)[:200]}")
    out = []
    for c in data:
        meta = c.get("commit") or {}
        stamp = (meta.get("committer") or {}).get("date") or (meta.get("author") or {}).get("date")
        if not c.get("sha") or not stamp:
            continue
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(UTC).date()
        out.append((c["sha"], when))
    out.reverse()  # the API lists newest first
    out.sort(key=lambda sc: sc[1])  # stable, so same-day commits stay in commit order
    return out


@dataclass
class Observed:
    entries: list[PriceEntry]
    name: str
    first_seen: date
    last_seen: date


def build_history(versions: list[tuple[date, dict[str, Row]]]) -> dict[str, Observed]:
    """Dated file versions (oldest first) -> per model: an observed entry where it first appears and wherever its
    prices change. Of several commits on one day, the last one's prices stand for that day."""
    out: dict[str, Observed] = {}
    for day, rows in versions:
        for mid, row in rows.items():
            hist = out.get(mid)
            if hist is None:
                out[mid] = Observed([PriceEntry(day, row.prices, "observed", ID)], row.name, day, day)
                continue
            hist.last_seen, hist.name = day, row.name
            last = hist.entries[-1]
            if last.prices == row.prices:
                continue
            if last.start_date == day:
                hist.entries[-1] = PriceEntry(day, row.prices, "observed", ID)
                if len(hist.entries) > 1 and hist.entries[-2].prices == row.prices:
                    hist.entries.pop()  # changed and reverted the same day
            else:
                hist.entries.append(PriceEntry(day, row.prices, "observed", ID))
    return out


# ---- models ------------------------------------------------------------------------------------------


def credits_note(credit_value: Decimal | None) -> str:
    value = f"${credit_value}" if credit_value is not None else "$0.01"
    return (f"Per-1M-token rates; since 2026-06-01 Copilot usage is charged in GitHub AI Credits ({value} each) at "
            "these rates, after a plan's included allowance.")


def build_models(
    pricing: bytes,
    *,
    today: date,
    image: bytes | None = None,
    deprecations: bytes | None = None,
    release: bytes | None = None,
    page: bytes | None = None,
    variables: dict[str, dict[str, str]] | None = None,
    history: list[tuple[date, dict[str, Row]]] | None = None,
    credit_value: Decimal | None = None,
) -> tuple[list[Model], list[str]]:
    warnings: list[str] = []
    current = parse_pricing(pricing, warnings)
    images = parse_image_pricing(image) if image else {}
    retired = parse_deprecations(deprecations) if deprecations else {}
    status = parse_release_status(release) if release else {}
    footnotes = parse_footnotes(page, variables) if page else {}
    observed = build_history(history) if history else {}
    common = credits_note(credit_value)

    models: list[Model] = []
    for rows, is_image in ((current, False), (images, True)):
        for mid, row in rows.items():
            notes = [common, *row.notes]
            rel = row.release_status or status.get(mid)
            if rel and rel.upper() != "GA":
                notes.append(f"Release status: {rel}.")
            if any(p.tiers for p in row.prices.values()):
                starts = sorted({t.start for p in row.prices.values() for t in p.tiers})
                notes.append(f"Long-context rates apply to the whole request above {', '.join(map(str, starts))} "
                             "input tokens.")
            hist = None if is_image else observed.get(mid)
            if hist:
                entries = list(hist.entries)
                if entries[-1].prices != row.prices:
                    warnings.append(f"copilot: {mid} current prices differ from the newest commit in history; "
                                    f"dated {today} (observed)")
                    entries.append(PriceEntry(today, row.prices, "observed", ID))
                notes.append(f"First listed in GitHub's pricing file on {entries[0].start_date} (observed from git "
                             "history); there is no primary-source price before that.")
            else:
                entries = [PriceEntry(None, row.prices, "unknown", ID)]
            for key in row.footnotes:
                text = footnotes.get(key)
                if text is None:
                    notes.append(f"Footnote [^{key}] on the docs page (text not found).")
                    continue
                notes.append(text)
                scheduled = scheduled_prices(text)
                if scheduled:
                    entries = _add_published(entries, *scheduled, mid, warnings)
            retires = retired.get(mid)
            models.append(_model(mid, row.name, entries, notes, retires, IMAGE_URL if is_image else PRICING_URL))

    # Models GitHub has since removed from the pricing file: their observed prices still price past usage.
    for mid, hist in observed.items():
        if mid in current:
            continue
        notes = [common, f"No longer in GitHub's pricing file: last listed on {hist.last_seen} (git history); "
                          f"first listed on {hist.first_seen}."]
        models.append(_model(mid, hist.name, list(hist.entries), notes, retired.get(mid), PRICING_URL,
                             deprecated=True))
    return models, warnings


def _add_published(entries: list[PriceEntry], day: date, changes: dict[str, Decimal], mid: str,
                   warnings: list[str]) -> list[PriceEntry]:
    last = entries[-1]
    if last.start_date is not None and last.start_date >= day:
        return entries  # already in effect, and observed
    prices = dict(last.prices)
    for key, value in changes.items():
        old = prices.get(key)
        if old is not None and old.tiers:
            warnings.append(f"copilot: {mid} scheduled {key} change on {day} keeps its existing long-context tiers")
        prices[key] = Price(value, old.tiers if old else ())
    return [*entries, PriceEntry(day, prices, "published", ID)]


def _model(mid: str, name: str, entries: list[PriceEntry], notes: list[str], retires: date | None, url: str,
           deprecated: bool = False) -> Model:
    return Model(
        id=mid, provider_id=PROVIDER, name=name, description=None, context_window=None,
        deprecated=deprecated or retires is not None, price_comments=None, match=None, entries=entries,
        variants=[], aliases=[], source=ID, source_url=url, retires_on=retires, notes=notes,
    )


# ---- docs variables ----------------------------------------------------------------------------------


def parse_variables(body: bytes) -> dict[str, str]:
    """A flat docs variables file ('key: value') -> {key: str(value)}."""
    try:
        data = yaml.safe_load(body)
    except yaml.YAMLError:
        data = None
    if isinstance(data, dict):
        return {str(k): str(v) for k, v in data.items() if not isinstance(v, (dict, list))}
    out = {}
    for line in body.decode("utf-8", errors="replace").splitlines():
        m = re.match(r"^([\w-]+):\s*'?(.*?)'?\s*(?:#.*)?$", line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def _find(variables: dict[str, str], *patterns: str) -> tuple[str, str] | None:
    for pattern in patterns:
        for key, value in variables.items():
            if re.fullmatch(pattern, key):
                return key, value
    return None


def credit_value(product: dict[str, str]) -> Decimal:
    found = _find(product, r"prodname_ai_credits?_value")
    value = money(found[1]) if found else None
    if value is None:
        raise CollectError("product.yml: the value of one GitHub AI Credit (prodname_ai_credits_value) is missing")
    return value



# ---- the collector -----------------------------------------------------------------------------------


class CopilotCollector:
    id = ID
    provider_id = PROVIDER
    urls = [PRICING_URL, IMAGE_URL, DEPRECATIONS_URL, RELEASE_URL, VARIABLES_URL, PRODUCT_URL, PAGE_URL,
            COMMITS_URL]
    min_models = 20

    def __init__(self, history: bool = True, today: date | None = None) -> None:
        self.history = history
        self.today = today

    async def collect(self, fetch: Fetch) -> CollectResult:
        warnings: list[str] = []
        today = self.today or datetime.now(UTC).date()
        pricing = await fetch(PRICING_URL)
        copilot_vars = parse_variables(await fetch(VARIABLES_URL))
        product_vars = parse_variables(await fetch(PRODUCT_URL))

        async def optional(url: str) -> bytes | None:
            try:
                return await fetch(url)
            except Exception as e:  # an optional document; the prices stand without it
                warnings.append(f"copilot: could not fetch {url}: {e}")
                return None

        image = await optional(IMAGE_URL)
        deprecations = await optional(DEPRECATIONS_URL)
        release = await optional(RELEASE_URL)
        page = await optional(PAGE_URL)
        history = await self._history(fetch, warnings) if self.history else None

        models, model_warnings = build_models(
            pricing, today=today, image=image, deprecations=deprecations, release=release, page=page,
            variables={"copilot": copilot_vars, "product": product_vars}, history=history,
            credit_value=credit_value(product_vars),
        )
        return CollectResult(models, warnings + model_warnings)

    async def _history(self, fetch: Fetch, warnings: list[str]) -> list[tuple[date, dict[str, Row]]] | None:
        try:
            commits = parse_commits(await fetch(COMMITS_URL))
        except Exception as e:  # rate limits (403) and the like: current prices still stand
            warnings.append(f"copilot: no price history (commits API: {e}); serving current prices only")
            return None
        if len(commits) >= 100:
            warnings.append("copilot: the commits API returned a full page (100); older history isn't read")
        versions = []
        for sha, day in commits:
            try:
                versions.append((day, parse_pricing(await fetch(raw_url(PRICING_PATH, sha)))))
            except Exception as e:  # skip a version that can't be fetched or parsed
                warnings.append(f"copilot: skipped {PRICING_PATH} at {sha[:10]} ({day}): {e}")
        return versions or None
