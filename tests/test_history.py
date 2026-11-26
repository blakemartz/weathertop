"""History from synthetic snapshot sequences (history.py), and the change feed."""

from datetime import UTC, date, datetime
from decimal import Decimal

from weathertop import serialize
from weathertop.catalog import Model, Price, PriceEntry, Variant
from weathertop.collector import CollectResult
from weathertop.history import Timeline, diff

D = Decimal
SRC = "fake-docs"
BATCH = {"processing": "batch"}


def at(day: str, hour: int = 12) -> datetime:
    return datetime.fromisoformat(day).replace(hour=hour, tzinfo=UTC)


def ps(**prices: str) -> dict[str, Price]:
    return {k: Price(D(v)) for k, v in prices.items()}


def model(mid: str = "m", *, entries: list[PriceEntry] | None = None, variants: list[Variant] | None = None,
          **prices: str) -> Model:
    return Model(id=mid, provider_id="openai", name=None, description=None, context_window=None, deprecated=False,
                 price_comments=None, match=None, entries=entries or [PriceEntry(None, ps(**prices), "unknown", SRC)],
                 variants=variants or [], source=SRC)


def fold(*snapshots: tuple[str, list[Model]]) -> tuple[Timeline, list]:
    tl = Timeline(SRC, "openai")
    changes = []
    for day, models in snapshots:
        result = CollectResult(models=models)
        found = tl.add(serialize.result_sha256(serialize.dump_result(result)), result, at(day))
        changes += found or []
    return tl, changes


def served(tl: Timeline, mid: str = "m") -> Model:
    return next(m for m in tl.result().models if m.id == mid)


def timeline(m: Model, key: str = "input_mtok") -> list[tuple]:
    return [(v.effective_from, v.prices[key].base, v.basis) for v in m.versions()]


def test_first_snapshot_is_taken_as_it_is():
    tl, changes = fold(("2026-11-16", [model(input_mtok="1")]))
    m = served(tl)
    assert [(e.start_date, e.basis) for e in m.entries] == [(None, "unknown")]  # merge.py dates it
    assert tl.since() == {"m": date(2026, 11, 16)}
    assert changes == []  # the first snapshot is no change


def test_unchanged_result_only_moves_last_seen():
    tl = Timeline(SRC, "openai")
    result = CollectResult(models=[model(input_mtok="1")])
    sha = serialize.result_sha256(serialize.dump_result(result))
    assert tl.add(sha, result, at("2026-11-16")) == []
    assert tl.add(sha, result, at("2026-11-20")) is None
    assert tl.snapshots == 1 and tl.latest.last_seen_at == at("2026-11-20")
    assert tl.latest.first_seen_at == at("2026-11-16")


def test_price_that_changes_and_changes_back():
    tl, changes = fold(("2026-11-16", [model(input_mtok="1")]),
                       ("2026-11-20", [model(input_mtok="2")]),
                       ("2026-11-25", [model(input_mtok="1")]))
    assert timeline(served(tl)) == [(None, D(1), "unknown"), (date(2026, 11, 20), D(2), "observed"),
                                    (date(2026, 11, 25), D(1), "observed")]
    assert [(c.kind, c.effective_from) for c in changes] == [
        ("price_changed", date(2026, 11, 20)), ("price_changed", date(2026, 11, 25))]
    assert changes[0].before["prices"]["input_mtok"]["base"] == "1"
    assert changes[0].after["prices"]["input_mtok"]["base"] == "2"


def test_reformatted_price_is_a_snapshot_but_not_a_change():
    tl, changes = fold(("2026-11-16", [model(input_mtok="2.5")]), ("2026-11-17", [model(input_mtok="2.50")]))
    assert tl.snapshots == 2 and changes == []
    assert timeline(served(tl)) == [(None, D("2.5"), "unknown")]


def test_two_snapshots_on_one_day_the_later_wins():
    tl = Timeline(SRC, "openai")
    for seen, price in ((at("2026-11-16"), "1"), (at("2026-11-20", 9), "2"), (at("2026-11-20", 17), "3")):
        r = CollectResult(models=[model(input_mtok=price)])
        tl.add(serialize.result_sha256(serialize.dump_result(r)), r, seen)
    assert timeline(served(tl)) == [(None, D(1), "unknown"), (date(2026, 11, 20), D(3), "observed")]


def test_model_that_disappears_and_returns():
    other = model("other", input_mtok="5")
    tl, changes = fold(("2026-11-16", [model(input_mtok="1"), other]),
                       ("2026-11-18", [other]),
                       ("2026-11-22", [model(input_mtok="1"), other]))
    assert [(c.kind, c.model_id, c.effective_from) for c in changes] == [
        ("model_removed", "m", date(2026, 11, 18)), ("model_added", "m", date(2026, 11, 22))]
    m = served(tl)
    assert not m.deprecated and timeline(m) == [(None, D(1), "unknown")]  # its history continues
    assert tl.since()["m"] == date(2026, 11, 16)


def test_model_missing_from_the_latest_snapshot_is_kept_as_deprecated():
    tl, _ = fold(("2026-11-16", [model(input_mtok="1"), model("other", input_mtok="5")]),
                 ("2026-11-18", [model("other", input_mtok="5")]))
    m = served(tl)
    assert m.deprecated and m.prices_at(date(2026, 11, 17))["input_mtok"].base == D(1)
    assert any("No longer listed by fake-docs since 2026-11-18" in n for n in m.notes)


def test_scheduled_entry_that_becomes_current_keeps_its_published_date():
    # "$2.00 through November 30, 2026. $4.00 starting December 1, 2026." then, after December 1, just $4.
    scheduled = [PriceEntry(None, ps(input_mtok="2"), "unknown", SRC),
                 PriceEntry(date(2026, 12, 1), ps(input_mtok="4"), "published", SRC)]
    tl, changes = fold(("2026-11-16", [model(entries=scheduled)]),
                       ("2026-12-03", [model(input_mtok="4")]))
    assert timeline(served(tl)) == [(None, D(2), "unknown"), (date(2026, 12, 1), D(4), "published")]
    assert changes == []  # what was scheduled happened


def test_scheduled_change_announced_later_and_withdrawn():
    sched = [PriceEntry(None, ps(input_mtok="2"), "unknown", SRC),
             PriceEntry(date(2027, 1, 1), ps(input_mtok="3"), "published", SRC)]
    tl, changes = fold(("2026-11-16", [model(input_mtok="2")]),
                       ("2026-11-20", [model(entries=sched)]),
                       ("2026-11-28", [model(input_mtok="2")]))
    assert [(c.kind, c.effective_from) for c in changes] == [
        ("scheduled_added", date(2027, 1, 1)), ("scheduled_removed", date(2027, 1, 1))]
    assert changes[0].before["prices"]["input_mtok"]["base"] == "2"
    assert changes[0].after["prices"]["input_mtok"]["base"] == "3"
    assert timeline(served(tl)) == [(None, D(2), "unknown")]  # withdrawn: gone from the history


def test_dated_entries_from_the_collector_are_not_counted_twice():
    # Copilot: every entry is dated by the commit that set it; a new commit adds one.
    v1 = [PriceEntry(date(2026, 4, 27), ps(input_mtok="1"), "observed", SRC)]
    v2 = v1 + [PriceEntry(date(2026, 11, 19), ps(input_mtok="2"), "observed", SRC)]
    tl, changes = fold(("2026-11-16", [model(entries=v1)]), ("2026-11-20", [model(entries=v2)]))
    assert [(e.start_date, e.prices["input_mtok"].base, e.basis) for e in served(tl).entries] == [
        (date(2026, 4, 27), D(1), "observed"), (date(2026, 11, 19), D(2), "observed")]
    assert [c.kind for c in changes] == ["price_changed"]


def test_variants_keep_their_own_start_dates():
    batch = Variant(BATCH, ps(input_mtok="0.5"), None, "unknown", SRC)
    flex_later = Variant({"service_tier": "flex"}, ps(input_mtok="0.4"), date(2027, 2, 1), "published", SRC)
    tl, _ = fold(("2026-11-16", [model(input_mtok="1", variants=[batch, flex_later])]),
                 ("2026-11-20", [model(input_mtok="1", variants=[
                     Variant(BATCH, ps(input_mtok="0.6"), None, "unknown", SRC), flex_later])]))
    m = served(tl)
    assert m.prices_at(date(2026, 11, 18), BATCH)["input_mtok"].base == D("0.5")
    assert m.prices_at(date(2026, 11, 20), BATCH)["input_mtok"].base == D("0.6")
    assert m.prices_at(date(2027, 1, 31), {"service_tier": "flex"})["input_mtok"].base == D(1)
    assert m.prices_at(date(2027, 2, 1), {"service_tier": "flex"})["input_mtok"].base == D("0.4")
    v = m.version_at(date(2026, 11, 20))
    assert (v.effective_from, v.basis) == (date(2026, 11, 20), "observed")


def test_variant_precedence_is_the_latest_snapshots():
    # The first match wins per price key: a combined variant listed first must keep winning after a change.
    both = {"processing": "batch", "region": "regional"}
    snap1 = [Variant(both, ps(input_mtok="0.7"), None, "unknown", SRC),
             Variant(BATCH, ps(input_mtok="0.5"), None, "unknown", SRC)]
    snap2 = [Variant(both, ps(input_mtok="0.8"), None, "unknown", SRC),
             Variant(BATCH, ps(input_mtok="0.5"), None, "unknown", SRC)]
    tl, _ = fold(("2026-11-16", [model(input_mtok="1", variants=snap1)]),
                 ("2026-11-20", [model(input_mtok="1", variants=snap2)]))
    m = served(tl)
    assert m.prices_at(date(2026, 11, 19), both)["input_mtok"].base == D("0.7")
    assert m.prices_at(date(2026, 11, 21), both)["input_mtok"].base == D("0.8")
    assert m.prices_at(date(2026, 11, 21), BATCH)["input_mtok"].base == D("0.5")


def test_variant_removed():
    batch = Variant(BATCH, ps(input_mtok="0.5"), None, "unknown", SRC)
    tl, changes = fold(("2026-11-16", [model(input_mtok="1", variants=[batch])]),
                       ("2026-11-20", [model(input_mtok="1")]))
    m = served(tl)
    assert m.prices_at(date(2026, 11, 19), BATCH)["input_mtok"].base == D("0.5")
    assert m.prices_at(date(2026, 11, 20), BATCH)["input_mtok"].base == D(1)
    assert [c.kind for c in changes] == ["price_changed"]
    assert changes[0].before["variants"] == [{"when": BATCH, "prices": {"input_mtok": {"base": "0.5", "tiers": []}}}]


def test_diff_dates_by_utc_day():
    a = CollectResult(models=[model(input_mtok="1")])
    b = CollectResult(models=[model(input_mtok="2")])
    late_evening_us = datetime(2026, 11, 20, 3, 0, tzinfo=UTC)  # 2026-11-19 in New York
    (ch,) = diff("openai", SRC, a, b, late_evening_us)
    assert ch.effective_from == date(2026, 11, 20)
