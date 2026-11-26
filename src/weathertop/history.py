"""History from stored snapshots, and the change feed (docs/design.md).

A *snapshot* is one distinct result of a collector (serialize.py), with the time it was first seen. A source's
snapshots, oldest first, are folded into one model per model id (`Timeline`):

- **The first snapshot that has a model is taken as it is.** Its undated current price stays undated here;
  merge.with_history dates it from genai-prices when they agree, else from the day of that snapshot
  (`basis: observed`).
- **At each later snapshot (its UTC day `d`):**
  - Dated entries the collector provides win: past ones (Copilot's commit-dated entries, a date the provider
    states) are taken as given, by start date, so nothing is counted twice. Future ones (scheduled) replace the
    ones we had, so a withdrawn schedule disappears.
  - If what we then have in effect on `d` differs from what the snapshot says is in effect, an entry starting on
    `d` (`basis: observed`) records the change. A scheduled price that has become current agrees with what
    we had, so "starting December 1" stays December 1.
  - Variants work the same way, as a set: if any price context resolves differently on `d`, or the future
    variants differ, every variant in effect ends on `d` and the snapshot's variants start then (keeping their own
    later start dates). Replacing the set keeps the collector's precedence order (the first match wins).
- **A model missing from the latest snapshot** keeps its history, so past usage can still be priced, and is
  served as deprecated with a note (as primary_copilot does with removed models). If it returns, the fold
  continues from where it was.

`diff` compares two consecutive results of a source: the change feed (`GET /v1/changes`).
Prices compare as numbers, so a reformatted price ("2.5" for "2.50") is a new snapshot but not a change.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from typing import Any

from .catalog import Model, PriceEntry, RateVersion, Variant
from .collector import CollectResult
from .serialize import to_jsonable

CHANGE_KINDS = ("model_added", "model_removed", "price_changed", "scheduled_added", "scheduled_removed")


def day_of(ts: datetime) -> date:
    return ts.astimezone(UTC).date()


# ---- folding snapshots into history --------------------------------------------------------------------


def _active(v: Variant, day: date) -> bool:
    return (v.start_date is None or v.start_date <= day) and (v.end_date is None or day < v.end_date)


def _future(variants: list[Variant], day: date) -> list[tuple]:
    return [(v.when, v.prices, v.start_date, v.end_date) for v in variants if v.start_date and v.start_date > day]


def _sorted_entries(entries: list[PriceEntry]) -> list[PriceEntry]:
    return sorted(entries, key=lambda e: (e.start_date is not None, e.start_date or date.min))


def advance(acc: Model, new: Model, day: date) -> Model:
    """`acc` (the history so far) moved on by `new`, a snapshot of the same model first seen on `day`."""
    # Standard prices: ours up to `day`, then the snapshot's dated entries (past ones correct ours, future ones
    # replace ours), then an observed entry if the price in effect still differs.
    by_start: dict[date | None, PriceEntry] = {
        e.start_date: e for e in acc.entries if e.start_date is None or e.start_date <= day}
    for e in new.entries:
        if e.start_date is not None:
            by_start[e.start_date] = e
    entries = _sorted_entries(list(by_start.values()))
    in_effect = new.prices_at(day)
    if not entries or replace(acc, entries=entries, _versions=None).prices_at(day) != in_effect:
        entries = _sorted_entries([e for e in entries if e.start_date != day]
                                  + [PriceEntry(day, in_effect, "observed", new.entry_at(day).source)])

    # Variants, as a set.
    variants = acc.variants
    trial = replace(acc, entries=entries, variants=variants, _versions=None)
    contexts = trial.variant_contexts() + [c for c in new.variant_contexts() if c not in trial.variant_contexts()]
    differs = any(trial.prices_at(day, c) != new.prices_at(day, c) for c in contexts)
    if differs or _future(acc.variants, day) != _future(new.variants, day):
        ended = [replace(v, end_date=day) if _active(v, day) else v
                 for v in acc.variants if not (v.start_date and v.start_date > day)]
        ended = [v for v in ended if not (v.start_date and v.end_date and v.end_date <= v.start_date)]
        fresh = [v if v.start_date and v.start_date >= day else replace(v, start_date=day, basis="observed")
                 for v in new.variants]
        variants = fresh + ended
    return replace(new, entries=entries, variants=variants, _versions=None)


@dataclass
class Tracked:
    model: Model  # the history so far
    since: date  # UTC day of the first snapshot that had it
    removed_on: date | None = None  # day of the first snapshot without it, while it stays missing


@dataclass
class Latest:
    sha256: str
    first_seen_at: datetime
    last_seen_at: datetime
    result: CollectResult | None  # None for a secondary source (only its document is kept)
    documents: list[tuple[str, str]] = field(default_factory=list)  # (url, sha256) read for it


class Timeline:
    """One source's snapshots, folded. Feed it every snapshot in order (`add`), then read `result()`."""

    def __init__(self, source_id: str, provider_id: str | None):
        self.source_id, self.provider_id = source_id, provider_id
        self.tracked: dict[str, Tracked] = {}
        self.latest: Latest | None = None
        self.snapshots = 0

    def add(self, sha256: str, result: CollectResult | None, seen_at: datetime,
            documents: list[tuple[str, str]] | None = None) -> list[Change] | None:
        """Fold in a result seen at `seen_at`. None when it's the latest snapshot again (only its last_seen_at
        moves); else the changes from the previous snapshot."""
        if self.latest is not None and self.latest.sha256 == sha256:
            self.latest.last_seen_at = max(self.latest.last_seen_at, seen_at)
            return None
        day = day_of(seen_at)
        before = self.latest.result if self.latest else None
        changes = diff(self.provider_id or "", self.source_id, before, result, seen_at) if before and result else []
        if result is not None:
            present = set()
            for m in result.models:
                present.add(m.id)
                t = self.tracked.get(m.id)
                if t is None:
                    self.tracked[m.id] = Tracked(m, day)
                else:
                    t.model, t.removed_on = advance(t.model, m, day), None
            for mid, t in self.tracked.items():
                if mid not in present and t.removed_on is None:
                    t.removed_on = day
        self.latest = Latest(sha256, seen_at, seen_at, result, list(documents or []))
        self.snapshots += 1
        return changes

    def result(self) -> CollectResult | None:
        """What to serve: every model with its history, and the latest snapshot's warnings."""
        if self.latest is None or self.latest.result is None:
            return None
        models = []
        for t in self.tracked.values():
            m = t.model
            if t.removed_on is not None:
                note = (f"No longer listed by {self.source_id} since {t.removed_on}: its last prices are kept to "
                        "price past usage.")
                m = replace(m, deprecated=True, notes=[*m.notes, note], _versions=None)
            models.append(m)
        latest = self.latest.result
        return CollectResult(models=models, warnings=latest.warnings)

    def since(self) -> dict[str, date]:
        return {mid: t.since for mid, t in self.tracked.items()}


# ---- the change feed -------------------------------------------------------------------------------------


@dataclass
class Change:
    detected_at: datetime
    source_id: str
    provider_id: str
    kind: str  # CHANGE_KINDS
    model_id: str | None = None
    effective_from: date | None = None  # when the change applies: the day detected, or a scheduled date
    before: dict[str, Any] | None = None  # a price card ({"prices", "variants"}), as JSON
    after: dict[str, Any] | None = None
    id: int | None = None  # set by the store (or the repository, in memory)


def card(v: RateVersion) -> dict[str, Any]:
    return {"prices": to_jsonable(v.prices),
            "variants": [{"when": dict(w), "prices": to_jsonable(p)} for w, p in v.variants]}


def _same(a: RateVersion, b: RateVersion) -> bool:
    return a.prices == b.prices and a.variants == b.variants


def diff(provider_id: str, source_id: str, before: CollectResult, after: CollectResult,
         detected_at: datetime) -> list[Change]:
    day = day_of(detected_at)
    out: list[Change] = []

    def change(kind: str, **kw: Any) -> None:
        out.append(Change(detected_at, source_id, provider_id, kind, **kw))

    old = {m.id: m for m in before.models}
    new = {m.id: m for m in after.models}
    for mid, m in new.items():
        if mid not in old:
            change("model_added", model_id=mid, effective_from=day, after=card(m.version_at(day)))
    for mid, m in old.items():
        if mid not in new:
            change("model_removed", model_id=mid, effective_from=day, before=card(m.version_at(day)))
    for mid in new.keys() & old.keys():
        a, b = old[mid], new[mid]
        va, vb = a.version_at(day), b.version_at(day)
        if not _same(va, vb):
            change("price_changed", model_id=mid, effective_from=day, before=card(va), after=card(vb))
        fa = {v.effective_from: v for v in a.versions() if v.effective_from and v.effective_from > day}
        fb = {v.effective_from: v for v in b.versions() if v.effective_from and v.effective_from > day}
        for start, v in sorted(fb.items()):
            if start not in fa or not _same(fa[start], v):
                change("scheduled_added", model_id=mid, effective_from=start, before=card(a.version_at(start)),
                       after=card(v))
        for start, v in sorted(fa.items()):
            if start not in fb:
                change("scheduled_removed", model_id=mid, effective_from=start, before=card(v),
                       after=card(b.version_at(start)))
    return out

