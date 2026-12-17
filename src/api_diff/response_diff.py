"""Diff engine for JSON API response snapshots and live HTTP responses."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from .loader import LoadError, fetch, is_url, parse_json, read_bytes
from .models import DiffResult


def json_type(value: Any) -> str:
    """Return the JSON type name of a Python value (bool checked before int)."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _short(value: Any, limit: int = 80) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + "..."
    return value


class _ResponseShape:
    """Merged shape of the elements of an array (or of a single value)."""

    def __init__(self) -> None:
        self.types: set = set()
        self.fields: Dict[str, "_ResponseShape"] = {}
        self.items: Optional["_ResponseShape"] = None
        self.objects = 0
        self.count = 0
        self.nulls = 0


def _merge_shape(shape: _ResponseShape, value: Any) -> None:
    t = json_type(value)
    shape.count += 1
    if t == "null":
        shape.nulls += 1
        return
    shape.types.add(t)
    if t == "object":
        shape.objects += 1
        for k, v in value.items():
            child = shape.fields.setdefault(k, _ResponseShape())
            _merge_shape(child, v)
    elif t == "array":
        if shape.items is None:
            shape.items = _ResponseShape()
        for item in value:
            _merge_shape(shape.items, item)


def _shape_of_array(values: List[Any]) -> _ResponseShape:
    shape = _ResponseShape()
    for v in values:
        _merge_shape(shape, v)
    return shape


class ResponseDiffer:
    def __init__(self, result: DiffResult, check_values: bool = False):
        self.result = result
        self.check_values = check_values

    def compare(self, old: Any, new: Any, path: str = "$") -> None:
        ot, nt = json_type(old), json_type(new)
        if ot != nt:
            if nt == "null":
                self.result.breaking("response.became_null", path,
                                     "Value of type %s became null" % ot, old=ot, new=nt)
                return
            if ot == "null":
                self.result.non_breaking("response.null_replaced", path,
                                         "Previously null value is now %s" % nt, old=ot, new=nt)
                return
            if {ot, nt} == {"integer", "number"}:
                # 1 vs 1.0: same JSON number type family; treat as non-breaking value change
                if self.check_values and old != new:
                    self.result.non_breaking("response.value_changed", path,
                                             "Value changed from %r to %r" % (old, new), old=old, new=new)
                return
            self.result.breaking("response.type_changed", path,
                                 "Type changed from %s to %s" % (ot, nt), old=ot, new=nt)
            return
        if ot == "object":
            self._compare_objects(old, new, path)
        elif ot == "array":
            self._compare_arrays(old, new, path)
        elif self.check_values and old != new:
            self.result.non_breaking("response.value_changed", path,
                                     "Value changed from %r to %r" % (_short(old), _short(new)),
                                     old=_short(old), new=_short(new))

    def _compare_objects(self, old: Dict[str, Any], new: Dict[str, Any], path: str) -> None:
        for key in sorted(old):
            child = "%s.%s" % (path, key)
            if key not in new:
                self.result.breaking("response.field_removed", child, "Field '%s' was removed" % key)
            else:
                self.compare(old[key], new[key], child)
        for key in sorted(set(new) - set(old)):
            self.result.non_breaking("response.field_added", "%s.%s" % (path, key), "Field '%s' was added" % key)

    def _compare_arrays(self, old: List[Any], new: List[Any], path: str) -> None:
        if not old or not new:
            if self.check_values and len(old) != len(new):
                self.result.non_breaking("response.array_length_changed", path,
                                         "Array length changed from %d to %d" % (len(old), len(new)),
                                         old=len(old), new=len(new))
            return
        old_shape = _shape_of_array(old)
        new_shape = _shape_of_array(new)
        self._compare_shapes(old_shape, new_shape, path + "[]")
        if self.check_values:
            if len(old) != len(new):
                self.result.non_breaking("response.array_length_changed", path,
                                         "Array length changed from %d to %d" % (len(old), len(new)),
                                         old=len(old), new=len(new))
            for i, (o, n) in enumerate(zip(old, new)):
                if json_type(o) == json_type(n) and not isinstance(o, (dict, list)) and o != n:
                    self.result.non_breaking("response.value_changed", "%s[%d]" % (path, i),
                                             "Value changed from %r to %r" % (_short(o), _short(n)),
                                             old=_short(o), new=_short(n))

    def _compare_shapes(self, old: _ResponseShape, new: _ResponseShape, path: str) -> None:
        if not old.types or not new.types:
            return  # nothing observable (all null / empty)
        if old.types != new.types:
            if old.types == {"integer", "number"} and new.types <= {"integer", "number"}:
                pass
            elif new.types == {"integer", "number"} and old.types <= {"integer", "number"}:
                pass
            else:
                self.result.breaking("response.array_item_type_changed", path,
                                     "Array element type changed from %s to %s" % (
                                         "|".join(sorted(old.types)), "|".join(sorted(new.types))),
                                     old=sorted(old.types), new=sorted(new.types))
                return
        if "object" in old.types and "object" in new.types and new.objects:
            for key in sorted(old.fields):
                child = "%s.%s" % (path, key)
                if key not in new.fields:
                    self.result.breaking("response.field_removed", child,
                                         "Field '%s' was removed from array elements" % key)
                else:
                    o_child, n_child = old.fields[key], new.fields[key]
                    if n_child.nulls and not o_child.nulls:
                        self.result.breaking("response.became_null", child,
                                             "Field '%s' in array elements became null in some elements" % key)
                    if o_child.types and not n_child.types and n_child.count:
                        self.result.breaking("response.became_null", child,
                                             "Field '%s' in array elements became null" % key)
                        continue
                    self._compare_shapes(o_child, n_child, child)
            for key in sorted(set(new.fields) - set(old.fields)):
                self.result.non_breaking("response.field_added", "%s.%s" % (path, key),
                                         "Field '%s' was added to array elements" % key)
        if old.items is not None and new.items is not None:
            self._compare_shapes(old.items, new.items, path + "[]")


def compare_status(result: DiffResult, old_status: int, new_status: int) -> None:
    if old_status == new_status:
        return
    old_ok = 200 <= old_status < 400
    new_ok = 200 <= new_status < 400
    msg = "HTTP status code changed from %d to %d" % (old_status, new_status)
    if old_ok and not new_ok:
        result.breaking("response.status_changed", "HTTP status", msg, old=old_status, new=new_status)
    elif not old_ok and new_ok:
        result.non_breaking("response.status_changed", "HTTP status", msg + " (now successful)",
                            old=old_status, new=new_status)
    else:
        result.breaking("response.status_changed", "HTTP status", msg, old=old_status, new=new_status)


def load_response(
    source: str,
    headers: Optional[Mapping[str, str]] = None,
    method: str = "GET",
    timeout: float = 15.0,
) -> (Any):
    """Load a response snapshot. Returns ``(parsed_json, status_or_None)``.

    For URLs the HTTP status is returned even for 4xx/5xx responses, and the
    body is parsed as JSON.
    """
    data, status = read_bytes(source, headers=headers, method=method, timeout=timeout)
    if status is not None and not data.strip() and status == 204:
        return None, status
    try:
        return parse_json(data, source), status
    except LoadError:
        if status is not None and status >= 400:
            # error page that is not JSON: still report the status change, body is opaque
            return None, status
        raise


def diff_responses(
    old: Any,
    new: Any,
    old_source: str = "old",
    new_source: str = "new",
    old_status: Optional[int] = None,
    new_status: Optional[int] = None,
    check_values: bool = False,
) -> DiffResult:
    """Compare two parsed JSON responses (optionally with their HTTP statuses)."""
    result = DiffResult(kind="response", old_source=old_source, new_source=new_source)
    if old_status is not None and new_status is not None:
        result.meta["old_status"] = old_status
        result.meta["new_status"] = new_status
        compare_status(result, old_status, new_status)
    if old_status is not None and old_status >= 400 and old is None:
        return result
    if new_status is not None and new_status >= 400 and new is None:
        return result
    ResponseDiffer(result, check_values=check_values).compare(old, new)
    return result


def diff_response_sources(
    old_source: str,
    new_source: str,
    headers: Optional[Mapping[str, str]] = None,
    old_headers: Optional[Mapping[str, str]] = None,
    new_headers: Optional[Mapping[str, str]] = None,
    method: str = "GET",
    timeout: float = 15.0,
    check_values: bool = False,
) -> DiffResult:
    """Load two responses from files or URLs and diff them."""
    base = dict(headers or {})
    oh = dict(base)
    oh.update(old_headers or {})
    nh = dict(base)
    nh.update(new_headers or {})
    old, old_status = load_response(old_source, oh, method, timeout)
    new, new_status = load_response(new_source, nh, method, timeout)
    if (old_status is None) != (new_status is None):
        # one file, one URL: only compare bodies
        old_status = new_status = None
    return diff_responses(old, new, old_source, new_source, old_status, new_status, check_values)


__all__ = ["diff_responses", "diff_response_sources", "json_type", "load_response", "fetch", "is_url"]
