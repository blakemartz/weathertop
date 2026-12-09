"""The HTTP API (FastAPI). Errors are RFC 9457 problem+json with a stable `code`.

Prices are decimal strings (never floats), in USD per `per` units: "5" with per 1000000 is $5 per 1M tokens.
"""

# No `from __future__ import annotations` here: FastAPI resolves route annotations at runtime, and the
# `Repo` dependency type is local to create_app.
import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from . import __version__, pricing
from .catalog import Catalog, Model, PriceSet, RateVersion
from .crosscheck import drift as compute_drift
from .history import CHANGE_KINDS, Change
from .repo import InMemoryRepository, RateRepository
from .serialize import load_prices
from .settings import Settings
from .units import registry

log = logging.getLogger(__name__)

PROBLEM = "application/problem+json"


# ---- API models ------------------------------------------------------------------------------------


class Problem(BaseModel):
    type: str = "about:blank"
    title: str
    status: int
    detail: str | None = None
    code: Literal["not_ready", "unknown_provider", "unknown_model", "invalid_request", "too_many_items",
                  "not_found", "internal_error"]
    errors: list[dict[str, Any]] | None = None


class SourceRef(BaseModel):
    id: str
    url: str
    loaded_at: datetime | None
    sha256: str | None


class Meta(BaseModel):
    generated_at: datetime
    sources: list[SourceRef] = Field(description="The sources whose data is in this response.")


class TierOut(BaseModel):
    above_input_tokens: int = Field(description="Applies to the whole request once its input tokens exceed this.")
    price: Decimal


class PriceComponent(BaseModel):
    dimension: str = Field(description="Usage bucket this price is for, e.g. `input_tokens`, `cache_read_tokens`.")
    price_key: str = Field(description="genai-prices' key, e.g. `input_mtok`.")
    unit: str = Field(description="What is counted: tokens, requests, seconds, ...")
    per: int = Field(description="The price covers this many units, e.g. 1000000 tokens.")
    price: Decimal = Field(description="USD per `per` units (base rate).")
    tiers: list[TierOut] = []


class VariantOut(BaseModel):
    when: dict[str, str] = Field(description='Request conditions, e.g. {"processing": "batch"}.')
    prices: list[PriceComponent] = Field(description="Only the prices that differ from the standard ones.")


class VersionOut(BaseModel):
    effective_from: date | None = Field(description="First UTC day; null: the earliest known price, start unknown.")
    effective_to: date | None = Field(description="Exclusive; null: open-ended.")
    status: Literal["current", "superseded", "scheduled"]
    basis: Literal["published", "observed", "secondary", "unknown"] = Field(
        description="How effective_from is known. published: the provider states it. observed: first seen in a "
                    "dated copy of the provider's source (in effect at least since then). secondary: from "
                    "genai-prices' history, not the provider. unknown: no start known.")
    source: str | None = Field(description="The source the prices of this version come from.")
    prices: list[PriceComponent]
    variants: list[VariantOut] = []


class ModelSummary(BaseModel):
    id: str
    name: str | None
    context_window: int | None
    deprecated: bool
    versions: int


class ProviderOut(BaseModel):
    id: str
    name: str
    pricing_urls: list[str]
    models: int
    sources: list[str] = Field(description="Where its current prices come from: primary collectors, or "
                                           "genai-prices when `fallback`.")
    fallback: bool = Field(description="True while no primary source has loaded: served from genai-prices.")
    warnings: list[str] = []


class ProviderList(BaseModel):
    providers: list[ProviderOut]
    meta: Meta


class ModelList(BaseModel):
    provider: str
    models: list[ModelSummary]
    meta: Meta


class RateCard(BaseModel):
    provider: str
    model: str
    model_name: str | None
    requested: str | None = Field(None, description="The model reference asked for, when it was matched.")
    as_of: date
    deprecated: bool
    retires_on: date | None = None
    context_window: int | None
    source: str | None = Field(description="The source of the model's current price.")
    source_url: str | None = None
    notes: list[str] = Field([], description="What the source says that the price fields can't express.")
    price_comments: str | None
    version: VersionOut


class RateCardList(BaseModel):
    as_of: date
    rates: list[RateCard]
    meta: Meta


class History(BaseModel):
    provider: str
    model: str
    model_name: str | None
    versions: list[VersionOut]
    meta: Meta


class EstimateItemIn(BaseModel):
    id: str | None = Field(None, description="Your reference, echoed back.")
    provider: str = Field(examples=["anthropic"])
    model: str = Field(description="Model id as it appears in your usage data; matched to a priced model.",
                       examples=["claude-sonnet-4-5-20250929"])
    timestamp: datetime | date | None = Field(
        None, description="When the usage happened (UTC); selects the rates in effect that day. Default: now.")
    usage: dict[str, Annotated[int, Field(ge=0)]] = Field(
        description="Disjoint usage buckets: each token in exactly one, the most specific that applies. "
                    "`input_tokens` is uncached input (OpenAI: subtract `cached_tokens`). "
                    "Keys: see GET /v1/dimensions.",
        examples=[{"input_tokens": 1200, "cache_read_tokens": 30000, "output_tokens": 800}],
    )
    price_context: dict[str, str] | None = Field(
        None, description='Selects price variants: {"processing": "batch"}, {"service_tier": "flex"|"priority"}, '
                          '{"speed": "fast"}.')
    context_tokens: int | None = Field(
        None, ge=0, description="Total prompt tokens for long-context tiers. Default: the sum of input buckets.")


class EstimateRequest(BaseModel):
    items: list[EstimateItemIn]


class LineOut(BaseModel):
    dimension: str
    quantity: int
    priced_as: str = Field(description="The dimension whose price applied (itself, or a parent such as input_tokens).")
    unit_price: Decimal
    per: int
    tier_above_input_tokens: int | None
    cost: Decimal


class ItemError(BaseModel):
    code: str
    detail: str


class EstimateItemOut(BaseModel):
    id: str | None
    provider: str
    model: str
    matched_model: str | None = None
    rate_date: date | None = None
    price_context: dict[str, str] | None = None
    version_effective_from: date | None = None
    version_effective_to: date | None = None
    currency: Literal["USD"] = "USD"
    total: Decimal | None = None
    lines: list[LineOut] = []
    unpriced: list[str] = Field([], description="Buckets with usage but no price on this model: not in `total`.")
    warnings: list[str] = []
    error: ItemError | None = None


class EstimateResponse(BaseModel):
    items: list[EstimateItemOut]
    total: Decimal = Field(description="Sum over the items without an error.")
    errors: int
    meta: Meta


class Dimension(BaseModel):
    dimension: str
    price_key: str
    unit: str
    per: int
    dimensions: dict[str, str]


class DimensionList(BaseModel):
    dimensions: list[Dimension]


class DriftItem(BaseModel):
    kind: Literal["different", "missing"] = Field(
        description="different: both price it, differently. missing: the source has a price, we have none.")
    provider: str
    model: str
    dimension: str
    price_key: str
    above_input_tokens: int | None
    ours: Decimal | None = Field(description="genai-prices' current price; null when it has none.")
    source: str
    source_model: str
    theirs: Decimal


class DriftReportOut(BaseModel):
    as_of: date
    disagreements: list[DriftItem]
    compared: dict[str, int]
    unmatched: dict[str, list[str]] = Field(
        description="Models a third-party source prices that the official pricing pages don't list.")
    source_warnings: dict[str, list[str]] = Field(
        description="What the primary collectors flagged in the providers' own pages: internal inconsistencies, "
                    "sections skipped.")
    meta: Meta


class SourceOut(BaseModel):
    id: str
    url: str
    role: str
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    loaded_at: datetime | None
    etag: str | None
    sha256: str | None
    records: int | None
    last_error: str | None
    warnings: list[str] | None


class StoreOut(BaseModel):
    backend: Literal["postgresql", "sqlite", "memory"] = Field(
        description="memory: no database configured; history and changes are kept from the process's start.")
    url: str | None = Field(None, description="The database, without its password. Only when the deployment "
                            "turns it on (WEATHERTOP_SHOW_STORE_URL); otherwise null.")
    open: bool
    schema_version: int | None = None
    restored_at: datetime | None = Field(None, description="When the history was last rebuilt from the database.")
    snapshots: int = Field(description="Distinct results recorded, all sources.")
    changes: int
    pending_writes: int = Field(description="Writes waiting for the database (it was unreachable).")
    last_write_at: datetime | None = None
    last_error: str | None = None


class SourceList(BaseModel):
    sources: list[SourceOut]
    store: StoreOut


ChangeKind = Literal[CHANGE_KINDS]


class PriceCard(BaseModel):
    prices: list[PriceComponent]
    variants: list[VariantOut] = []


class ChangeOut(BaseModel):
    id: int = Field(description="Increasing; pass the last one seen as `after` to read on.")
    detected_at: datetime = Field(description="When the source was first seen saying it.")
    source: str
    provider: str
    kind: ChangeKind = Field(
        description="model_added, model_removed, price_changed (the prices in effect on `effective_from`), "
                    "scheduled_added and scheduled_removed (a dated future price announced or withdrawn).")
    model: str | None = None
    effective_from: date | None = Field(description="The day detected, or the date a scheduled price starts.")
    before: PriceCard | None = Field(description="The model's prices on `effective_from` (standard and "
                                                 "variants); null when added.")
    after: PriceCard | None = Field(description="The same after the change; null when removed.")


class ChangeList(BaseModel):
    changes: list[ChangeOut]
    next_after: int | None = Field(description="Oldest first (`order=asc`): more may follow, pass this as `after`. "
                                               "Null: that was all.")
    next_before: int | None = Field(None, description="Newest first (`order=desc`): older ones remain, pass this as "
                                                       "`before`. Null: that was all.")
    meta: Meta


class ScheduledPrice(BaseModel):
    provider: str
    model: str
    model_name: str | None
    effective_from: date = Field(description="The first UTC day of the scheduled prices.")
    basis: Literal["published", "observed", "secondary", "unknown"]
    source: str | None
    before: VersionOut = Field(description="The version in effect the day before.")
    after: VersionOut = Field(description="The scheduled version.")


class ScheduledList(BaseModel):
    scheduled: list[ScheduledPrice] = Field(description="Soonest first.")
    meta: Meta


# ---- errors --------------------------------------------------------------------------------------


class ProblemError(Exception):
    def __init__(self, status: int, code: str, title: str, detail: str | None = None):
        self.status, self.code, self.title, self.detail = status, code, title, detail


def _problem(status: int, code: str, title: str, detail: str | None = None, **extra: Any) -> JSONResponse:
    body = Problem(title=title, status=status, detail=detail, code=code, **extra).model_dump(exclude_none=True)
    return JSONResponse(body, status_code=status, media_type=PROBLEM)


PROBLEM_RESPONSES: dict[int | str, dict[str, Any]] = {
    s: {"model": Problem, "content": {PROBLEM: {}}} for s in (404, 422, 503)
}

# ---- helpers ------------------------------------------------------------------------------------


def _components(prices: PriceSet) -> list[PriceComponent]:
    units = registry().by_price_key()
    out = []
    for key, price in prices.items():
        unit = units[key]
        out.append(PriceComponent(
            dimension=unit.usage_key, price_key=key, unit=unit.family, per=unit.per, price=price.base,
            tiers=[TierOut(above_input_tokens=t.start, price=t.price) for t in price.tiers],
        ))
    return out


def _version(v: RateVersion, today: date) -> VersionOut:
    return VersionOut(
        effective_from=v.effective_from, effective_to=v.effective_to, status=v.status(today), basis=v.basis,
        source=v.source,
        prices=_components(v.prices),
        variants=[VariantOut(when=w, prices=_components(p)) for w, p in v.variants],
    )


def _card_out(data: dict[str, Any]) -> PriceCard:
    return PriceCard(prices=_components(load_prices(data["prices"])),
                     variants=[VariantOut(when=v["when"], prices=_components(load_prices(v["prices"])))
                               for v in data.get("variants", [])])


def _change_side(data: dict[str, Any] | None) -> PriceCard | None:
    return None if data is None else _card_out(data)


def _change_out(c: Change) -> ChangeOut:
    return ChangeOut(id=c.id or 0, detected_at=c.detected_at, source=c.source_id, provider=c.provider_id,
                     kind=c.kind, model=c.model_id, effective_from=c.effective_from,
                     before=_change_side(c.before), after=_change_side(c.after))


def _today() -> date:
    return datetime.now(UTC).date()


def _day(value: datetime | date | None) -> date:
    if value is None:
        return _today()
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).date()
    return value


def _rate_card(model: Model, day: date, requested: str | None = None) -> RateCard:
    return RateCard(
        provider=model.provider_id, model=model.id, model_name=model.name,
        requested=requested if requested and requested != model.id else None,
        as_of=day, deprecated=model.deprecated, retires_on=model.retires_on, context_window=model.context_window,
        source=model.source, source_url=model.source_url, notes=model.notes,
        price_comments=model.price_comments, version=_version(model.version_at(day), _today()),
    )


# ---- app ----------------------------------------------------------------------------------------


def _store_out(status, settings: Settings) -> StoreOut:
    out = StoreOut(**vars(status))
    return out if settings.show_store_url else out.model_copy(update={"url": None})


def create_app(settings: Settings | None = None, repo: RateRepository | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    repository: RateRepository = repo if repo is not None else InMemoryRepository(settings)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        task = None
        if settings.refresh_on_start and isinstance(repository, InMemoryRepository):
            task = asyncio.create_task(repository.run(), name="refresh")
        yield
        if task:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    app = FastAPI(
        title="Weathertop",
        version=__version__,
        summary="Current and historical AI provider rate cards, and the cost of usage.",
        description=(
            "Prices parsed from each provider's official pricing pages (OpenAI, Anthropic, Google Gemini API, "
            "Google Vertex AI incl. Claude on Vertex, GitHub Copilot, Devin, xAI, TypeSafe, Tavily), refreshed "
            "hourly. "
            "Every distinct result is stored with the documents it came from, so the history of the "
            "official prices grows from the day each was first observed (`basis: observed`), and "
            "GET /v1/changes lists what changed. History before that comes from genai-prices and is labelled "
            "(`basis: secondary`). genai-prices and LiteLLM are cross-checked live (GET /v1/drift). "
            "Prices are decimal strings in USD. "
            "For AI agents: /skill.md is a one-page guide to this API (an Agent Skills SKILL.md), and /llms.txt "
            "an index."
        ),
        lifespan=lifespan,
        responses=PROBLEM_RESPONSES,
        # The reference is the web app's (/learn/reference, docs/ui.md), bundled with the app: FastAPI's own pages
        # load Swagger UI and ReDoc from a CDN, and the app makes no external calls.
        docs_url=None,
        redoc_url=None,
    )
    app.state.repo = repository

    @app.get("/docs", include_in_schema=False)
    @app.get("/redoc", include_in_schema=False)
    def docs_redirect() -> RedirectResponse:
        return RedirectResponse("/learn/reference", status_code=308)

    @app.exception_handler(ProblemError)
    async def _problem_error(_: Request, exc: ProblemError) -> JSONResponse:
        return _problem(exc.status, exc.code, exc.title, exc.detail)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        return _problem(422, "invalid_request", "Invalid request", "See `errors`.", errors=errors)

    @app.exception_handler(HTTPException)
    async def _http(_: Request, exc: HTTPException) -> JSONResponse:
        code = "not_found" if exc.status_code == 404 else "invalid_request"
        return _problem(exc.status_code, code, str(exc.detail))

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error")
        return _problem(500, "internal_error", "Internal error")

    def get_repo() -> RateRepository:
        if not repository.ready():
            raise ProblemError(503, "not_ready", "Rates not loaded yet", "The first load of the rate sources "
                               "hasn't completed; see GET /v1/sources.")
        return repository

    Repo = Annotated[RateRepository, Depends(get_repo)]

    def meta(repo: RateRepository) -> Meta:
        return Meta(generated_at=datetime.now(UTC), sources=[
            SourceRef(id=s.id, url=s.url, loaded_at=s.loaded_at, sha256=s.sha256)
            for s in repo.sources() if s.loaded_at is not None and s.role in ("primary", "secondary")])

    def _provider_out(repo: RateRepository, p) -> ProviderOut:
        st = repo.provider_state(p.id)
        return ProviderOut(id=p.id, name=p.name, pricing_urls=p.pricing_urls, models=len(p.models),
                           sources=st.sources, fallback=st.fallback, warnings=st.warnings)

    def get_provider(repo: RateRepository, provider_id: str):
        provider = repo.provider(provider_id)
        if provider is None:
            known = ", ".join(p.id for p in repo.providers())
            raise ProblemError(404, "unknown_provider", "Unknown provider", f"{provider_id!r}; known: {known}")
        return provider

    def get_model(repo: RateRepository, provider_id: str, ref: str) -> Model:
        provider = get_provider(repo, provider_id)
        model = provider.model_by_id(ref) or provider.find_model(ref)
        if model is None:
            raise ProblemError(404, "unknown_model", "Unknown model",
                               f"No {provider_id} model matches {ref!r}; see GET /v1/providers/{provider_id}/models.")
        return model

    # ---- health ----
    @app.get("/healthz", tags=["health"], include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", tags=["health"], include_in_schema=False)
    def readyz() -> JSONResponse:
        if repository.ready():
            return JSONResponse({"status": "ready"})
        return _problem(503, "not_ready", "Rates not loaded yet")

    # ---- catalogue ----
    @app.get("/v1/providers", tags=["catalogue"], summary="Providers and how many models each prices")
    def list_providers(repo: Repo) -> ProviderList:
        return ProviderList(
            providers=[_provider_out(repo, p) for p in repo.providers()],
            meta=meta(repo),
        )

    @app.get("/v1/providers/{provider}/models", tags=["catalogue"], summary="A provider's priced models")
    def list_models(repo: Repo, provider: str, include_deprecated: bool = True) -> ModelList:
        p = get_provider(repo, provider)
        return ModelList(
            provider=p.id,
            models=[ModelSummary(id=m.id, name=m.name, context_window=m.context_window, deprecated=m.deprecated,
                                 versions=len(m.versions()))
                    for m in p.models if include_deprecated or not m.deprecated],
            meta=meta(repo),
        )

    @app.get("/v1/dimensions", tags=["catalogue"], summary="Usage dimensions (billable units) and their units")
    def list_dimensions() -> DimensionList:
        return DimensionList(dimensions=[
            Dimension(dimension=u.usage_key, price_key=u.price_key, unit=u.family, per=u.per,
                      dimensions=dict(sorted(u.dimensions)))
            for u in registry().units
        ])

    # ---- rates ----
    @app.get("/v1/rates", tags=["rates"], summary="Rate cards in effect on a date (default today)")
    def get_rates(
        repo: Repo,
        provider: Annotated[str | None, Query(description="Limit to one provider.")] = None,
        model: Annotated[str | None, Query(description="A model id or any id it matches (needs `provider`).")] = None,
        as_of: Annotated[date | None, Query(description="UTC day, YYYY-MM-DD. Default: today.")] = None,
        include_deprecated: bool = False,
    ) -> RateCardList:
        day = as_of or _today()
        if model is not None:
            if provider is None:
                raise ProblemError(422, "invalid_request", "`model` needs `provider`")
            return RateCardList(as_of=day, rates=[_rate_card(get_model(repo, provider, model), day, model)],
                                meta=meta(repo))
        providers = [get_provider(repo, provider)] if provider else repo.providers()
        rates = [_rate_card(m, day) for p in providers for m in p.models if include_deprecated or not m.deprecated]
        return RateCardList(as_of=day, rates=rates, meta=meta(repo))

    @app.get("/v1/providers/{provider}/models/{model}/history", tags=["rates"],
             summary="Every rate version of a model, oldest first (including scheduled ones)")
    def get_history(repo: Repo, provider: str, model: str) -> History:
        m = get_model(repo, provider, model)
        today = _today()
        return History(provider=m.provider_id, model=m.id, model_name=m.name,
                       versions=[_version(v, today) for v in m.versions()], meta=meta(repo))

    # ---- estimates ----
    @app.post("/v1/estimates", tags=["estimates"], summary="Cost of usage records at the rates of their date")
    def post_estimates(repo: Repo, body: EstimateRequest) -> EstimateResponse:
        if len(body.items) > settings.max_estimate_items:
            raise ProblemError(422, "too_many_items", "Too many items",
                               f"{len(body.items)} items; at most {settings.max_estimate_items} per request.")
        out = []
        total, errors = Decimal(0), 0
        for item in body.items:
            res = EstimateItemOut(id=item.id, provider=item.provider, model=item.model,
                                  price_context=item.price_context)
            try:
                model = get_model(repo, item.provider, item.model)
                how = get_provider(repo, item.provider).match_model(item.model)[1]
            except ProblemError as exc:
                res.error = ItemError(code=exc.code, detail=exc.detail or exc.title)
                errors += 1
                out.append(res)
                continue
            day = _day(item.timestamp)
            try:
                est = pricing.estimate(model, day, item.usage, context=item.price_context,
                                       context_tokens=item.context_tokens)
            except pricing.UsageError as exc:
                res.error = ItemError(code="invalid_request", detail=str(exc))
                errors += 1
                out.append(res)
                continue
            res.matched_model = model.id
            res.rate_date = day
            res.version_effective_from = est.version.effective_from
            res.version_effective_to = est.version.effective_to
            res.total = est.total
            res.lines = [LineOut(dimension=line.dimension, quantity=line.quantity, priced_as=line.priced_as,
                                 unit_price=line.unit_price, per=line.per,
                                 tier_above_input_tokens=line.tier.start if line.tier else None, cost=line.cost)
                         for line in est.lines]
            res.unpriced = est.unpriced
            if how == "date-stripped":
                res.warnings.append(f"{item.model} isn't listed by the provider: priced as {model.id} (its id without "
                                    "the snapshot date), which may differ")
            if est.unpriced:
                res.warnings.append(f"no price for {', '.join(est.unpriced)} on {model.id}: excluded from total")
            if item.price_context and model.prices_at(day, item.price_context) == model.prices_at(day):
                res.warnings.append(f"no {item.price_context} prices for {model.id} on {day}: standard rates used")
            total += est.total
            out.append(res)
        return EstimateResponse(items=out, total=total, errors=errors, meta=meta(repo))

    # ---- drift and sources ----
    @app.get("/v1/drift", tags=["sources"],
             summary="Where genai-prices and LiteLLM disagree with the providers' own prices")
    def get_drift(repo: Repo, provider: str | None = None) -> DriftReportOut:
        today = _today()
        external = repo.external_prices()
        if provider:
            get_provider(repo, provider)
            external = [e for e in external if e.provider_id == provider]
        catalog = Catalog({p.id: p for p in repo.providers()})
        report = compute_drift(catalog, external, today)
        source_warnings = {s.id: s.warnings for s in repo.sources() if s.role == "primary" and s.warnings}
        units = registry().by_price_key()
        return DriftReportOut(
            as_of=today,
            disagreements=[DriftItem(kind=d.kind, provider=d.provider_id, model=d.model_id,
                                     dimension=units[d.price_key].usage_key, price_key=d.price_key,
                                     above_input_tokens=d.above_input_tokens, ours=d.ours, source=d.source,
                                     source_model=d.external_id, theirs=d.theirs)
                           for d in report.disagreements],
            compared=report.compared,
            unmatched=report.unmatched,
            source_warnings=source_warnings,
            meta=meta(repo),
        )

    @app.get("/v1/sources", tags=["sources"], summary="Each source: URL, last fetch, last error; and the store")
    def get_sources() -> SourceList:
        return SourceList(sources=[SourceOut(**{k: getattr(s, k) for k in SourceOut.model_fields})
                                   for s in repository.sources()],
                          store=_store_out(repository.store_status(), settings))

    # ---- changes ----
    @app.get("/v1/changes", tags=["changes"],
             summary="What changed on the providers' official pricing pages: prices, models, schedules (oldest first)")
    def list_changes(
        repo: Repo,
        after: Annotated[int | None, Query(description="Only changes with a greater `id` (to read on).")] = None,
        since: Annotated[datetime | date | None, Query(
            description="Only changes detected at or after this time (a date: its start, UTC).")] = None,
        provider: str | None = None,
        model: Annotated[str | None, Query(description="A model id (needs `provider`).")] = None,
        kind: Annotated[list[ChangeKind] | None, Query(description="Only these kinds (repeatable).")] = None,
        before: Annotated[int | None, Query(description="Only changes with a smaller `id` (to page back).")] = None,
        order: Annotated[Literal["asc", "desc"], Query(
            description="asc: oldest first (a feed to follow with `after`); desc: newest first.")] = "asc",
        limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    ) -> ChangeList:
        if model is not None and provider is None:
            raise ProblemError(422, "invalid_request", "`model` needs `provider`")
        if provider:
            get_provider(repo, provider)
        if model is not None:
            model = get_model(repo, provider, model).id
        start = None
        if since is not None:
            start = since if isinstance(since, datetime) else datetime(since.year, since.month, since.day)
            start = start.replace(tzinfo=UTC) if start.tzinfo is None else start
        found = [c for c in repo.changes()
                 if (after is None or (c.id or 0) > after) and (before is None or (c.id or 0) < before)
                 and (start is None or c.detected_at >= start)
                 and (provider is None or c.provider_id == provider) and (model is None or c.model_id == model)
                 and (not kind or c.kind in kind)]
        if order == "desc":
            found.reverse()
        page = found[:limit]
        more = len(found) > limit
        return ChangeList(changes=[_change_out(c) for c in page],
                          next_after=page[-1].id if more and order == "asc" else None,
                          next_before=page[-1].id if more and order == "desc" else None, meta=meta(repo))

    @app.get("/v1/scheduled", tags=["changes"],
             summary="Prices the providers have announced for a later date, soonest first")
    def list_scheduled(repo: Repo, provider: str | None = None) -> ScheduledList:
        today = _today()
        providers = [get_provider(repo, provider)] if provider else repo.providers()
        out = []
        for p in providers:
            for m in p.models:
                for v in m.versions():
                    if v.effective_from is None or v.effective_from <= today:
                        continue
                    prev = m.version_at(v.effective_from - timedelta(days=1))
                    out.append(ScheduledPrice(provider=p.id, model=m.id, model_name=m.name,
                                              effective_from=v.effective_from, basis=v.basis, source=v.source,
                                              before=_version(prev, today), after=_version(v, today)))
        out.sort(key=lambda s: (s.effective_from, s.provider, s.model))
        return ScheduledList(scheduled=out, meta=meta(repo))

    return app
