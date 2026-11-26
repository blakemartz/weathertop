"""A collector's result as canonical JSON and back (what the store keeps).

The encoding follows the dataclasses' own fields (catalog.Model, PriceEntry, Variant, Price, Tier and
collector.CollectResult), so a field added to one of them is stored without a change here. On the way back,
a field missing from older JSON takes its default and an unknown one is ignored, so stored snapshots stay
readable as the dataclasses evolve.

- Decimals are strings exactly as parsed (`str(Decimal)`), so "2.50" stays "2.50" and the stored result is
  the parse, not a rounding of it. Floats are refused (money is Decimal end to end).
- Dates are ISO strings; tuples are lists.
- Keys are sorted and separators compact, so `result_sha256` is stable across runs and machines. Two results
  that differ only in how a number is written ("2.5" against "2.50") hash differently; the change feed
  compares prices as numbers, so that's a new snapshot but not a change.
- Private fields (a leading underscore: Model._versions, a cache) are left out.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import types
import typing
from datetime import date, datetime
from decimal import Decimal
from functools import cache
from typing import Any

from .catalog import Model, Price, PriceSet
from .collector import CollectResult

FORMAT = 1  # bump on an incompatible change to the encoding; readers check it


def to_jsonable(obj: Any) -> Any:
    if obj is None or isinstance(obj, (bool, int, str)):
        return obj
    if isinstance(obj, float):
        raise TypeError("float in a collector result: money is Decimal end to end (parse floats through str())")
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, datetime):
        raise TypeError("datetime in a collector result: prices are dated by day")
    if isinstance(obj, date):
        return obj.isoformat()
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: to_jsonable(getattr(obj, f.name)) for f in dataclasses.fields(obj)
                if not f.name.startswith("_")}
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v) for v in obj]
    raise TypeError(f"can't serialize {type(obj).__name__}")


def canonical(obj: Any) -> bytes:
    return json.dumps(to_jsonable(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def dump_result(result: CollectResult) -> bytes:
    """The stored form: {"format": 1, "result": {...}} as canonical JSON."""
    return json.dumps({"format": FORMAT, "result": to_jsonable(result)}, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode()


def result_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_result(data: bytes | str | dict) -> CollectResult:
    doc = json.loads(data) if isinstance(data, (bytes, str)) else data
    if doc.get("format") != FORMAT:
        raise ValueError(f"stored result format {doc.get('format')!r}, this code reads {FORMAT}")
    return from_jsonable(CollectResult, doc["result"])


def load_model(data: dict) -> Model:
    return from_jsonable(Model, data)


def load_prices(data: dict) -> PriceSet:
    return from_jsonable(dict[str, Price], data)


@cache
def _hints(cls: type) -> dict[str, Any]:
    return typing.get_type_hints(cls)


def from_jsonable(tp: Any, value: Any) -> Any:
    origin = typing.get_origin(tp)
    if origin in (typing.Union, types.UnionType):
        args = [a for a in typing.get_args(tp) if a is not type(None)]
        if value is None:
            return None
        if len(args) != 1:
            raise TypeError(f"ambiguous union {tp}")
        return from_jsonable(args[0], value)
    if tp is Any:
        return value
    if value is None:
        return None
    if origin is list:
        (arg,) = typing.get_args(tp)
        return [from_jsonable(arg, v) for v in value]
    if origin is tuple:
        args = typing.get_args(tp)
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(from_jsonable(args[0], v) for v in value)
        return tuple(from_jsonable(a, v) for a, v in zip(args, value, strict=True))
    if origin is dict:
        _, val = typing.get_args(tp)
        return {k: from_jsonable(val, v) for k, v in value.items()}
    if tp is Decimal:
        return Decimal(value)
    if tp is date:
        return date.fromisoformat(value)
    if tp in (str, int, bool):
        if not isinstance(value, tp) or (tp is int and isinstance(value, bool)):
            raise TypeError(f"expected {tp.__name__}, got {value!r}")
        return value
    if dataclasses.is_dataclass(tp):
        hints = _hints(tp)
        kwargs = {f.name: from_jsonable(hints[f.name], value[f.name]) for f in dataclasses.fields(tp)
                  if f.init and not f.name.startswith("_") and f.name in value}
        return tp(**kwargs)
    raise TypeError(f"can't deserialize {tp}")
