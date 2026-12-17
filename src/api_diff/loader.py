"""Loading JSON documents from files or HTTP(S) URLs, and OpenAPI/Swagger helpers."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

USER_AGENT = "api-diff/0.1.0"

HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")


class LoadError(Exception):
    """Raised when an input cannot be read, fetched or parsed."""


def is_url(source: str) -> bool:
    return source.startswith("http://") or source.startswith("https://")


def parse_header(header: str) -> Tuple[str, str]:
    """Parse a ``"Key: Value"`` header string."""
    if ":" not in header:
        raise LoadError("invalid header %r, expected 'Key: Value'" % header)
    key, value = header.split(":", 1)
    key = key.strip()
    if not key:
        raise LoadError("invalid header %r, expected 'Key: Value'" % header)
    return key, value.strip()


def headers_to_dict(headers: Optional[Sequence[str]]) -> Dict[str, str]:
    result: Dict[str, str] = {}
    for h in headers or []:
        k, v = parse_header(h)
        result[k] = v
    return result


def fetch(
    url: str,
    headers: Optional[Mapping[str, str]] = None,
    method: str = "GET",
    timeout: float = 15.0,
) -> Tuple[int, bytes, Dict[str, str]]:
    """Fetch a URL and return ``(status_code, body, response_headers)``.

    HTTP error responses (4xx/5xx) are returned instead of raising, so that
    status code changes can be compared.
    """
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json, */*"}
    if headers:
        req_headers.update(headers)
    try:
        request = urllib.request.Request(url, headers=req_headers, method=method.upper())
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            return resp.getcode(), resp.read(), dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read()
        except Exception:  # pragma: no cover - defensive
            body = b""
        return exc.code, body, dict(exc.headers.items()) if exc.headers else {}
    except urllib.error.URLError as exc:
        raise LoadError("failed to fetch %s: %s" % (url, exc.reason))
    except (TimeoutError, OSError) as exc:
        raise LoadError("failed to fetch %s: %s" % (url, exc))
    except ValueError as exc:
        raise LoadError("invalid URL or method for %s: %s" % (url, exc))


def read_bytes(
    source: str,
    headers: Optional[Mapping[str, str]] = None,
    method: str = "GET",
    timeout: float = 15.0,
) -> Tuple[bytes, Optional[int]]:
    """Read raw bytes from a local file or URL. Returns ``(bytes, status)``."""
    if is_url(source):
        status, body, _ = fetch(source, headers=headers, method=method, timeout=timeout)
        return body, status
    try:
        with open(source, "rb") as fh:
            return fh.read(), None
    except FileNotFoundError:
        raise LoadError("file not found: %s" % source)
    except IsADirectoryError:
        raise LoadError("is a directory: %s" % source)
    except OSError as exc:
        raise LoadError("cannot read %s: %s" % (source, exc))


def parse_json(data: bytes, source: str) -> Any:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise LoadError("%s is not valid UTF-8: %s" % (source, exc))
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise LoadError("%s is not valid JSON: %s" % (source, exc))


def load_json(
    source: str,
    headers: Optional[Mapping[str, str]] = None,
    method: str = "GET",
    timeout: float = 15.0,
) -> Any:
    """Load and parse a JSON document from a local path or URL."""
    data, status = read_bytes(source, headers=headers, method=method, timeout=timeout)
    if status is not None and status >= 400:
        raise LoadError("fetching %s returned HTTP %d" % (source, status))
    return parse_json(data, source)


# ---------------------------------------------------------------------------
# OpenAPI / Swagger helpers
# ---------------------------------------------------------------------------


def detect_spec_version(doc: Any) -> str:
    """Return ``"openapi3"`` or ``"swagger2"``; raise LoadError otherwise."""
    if not isinstance(doc, dict):
        raise LoadError("specification must be a JSON object")
    if "openapi" in doc:
        version = str(doc.get("openapi", ""))
        if version.startswith("3."):
            return "openapi3"
        raise LoadError("unsupported OpenAPI version %r (expected 3.x)" % version)
    if "swagger" in doc:
        version = str(doc.get("swagger", ""))
        if version.startswith("2"):
            return "swagger2"
        raise LoadError("unsupported Swagger version %r (expected 2.0)" % version)
    raise LoadError("not an OpenAPI 3.x or Swagger 2.0 document (missing 'openapi'/'swagger' field)")


def _unescape_pointer(token: str) -> str:
    return token.replace("~1", "/").replace("~0", "~")


class RefResolver:
    """Resolves local JSON Pointer ``$ref`` references inside one document."""

    def __init__(self, doc: Dict[str, Any]):
        self.doc = doc

    def lookup(self, ref: str) -> Any:
        if not ref.startswith("#"):
            raise LoadError("external $ref is not supported: %s" % ref)
        pointer = ref[1:]
        if pointer == "":
            return self.doc
        if not pointer.startswith("/"):
            raise LoadError("unsupported $ref pointer: %s" % ref)
        node: Any = self.doc
        for raw in pointer[1:].split("/"):
            token = _unescape_pointer(raw)
            if isinstance(node, dict) and token in node:
                node = node[token]
            elif isinstance(node, list):
                try:
                    node = node[int(token)]
                except (ValueError, IndexError):
                    raise LoadError("unresolvable $ref: %s" % ref)
            else:
                raise LoadError("unresolvable $ref: %s" % ref)
        return node

    def resolve(self, node: Any, max_depth: int = 100) -> Tuple[Any, Tuple[str, ...]]:
        """Follow ``$ref`` chains. Returns ``(target, refs_followed)``.

        Reference cycles stop the resolution; the returned target is then the
        unresolved reference object.
        """
        chain: List[str] = []
        seen = set()
        depth = 0
        while isinstance(node, dict) and isinstance(node.get("$ref"), str):
            ref = node["$ref"]
            chain.append(ref)
            if ref in seen or depth >= max_depth:
                return node, tuple(chain)
            seen.add(ref)
            try:
                target = self.lookup(ref)
            except LoadError:
                return node, tuple(chain)
            siblings = {k: v for k, v in node.items() if k != "$ref"}
            if siblings and isinstance(target, dict):
                merged = dict(target)
                merged.update(siblings)
                node = merged
            else:
                node = target
            depth += 1
        return node, tuple(chain)

    def resolve_schema(self, node: Any) -> Any:
        """Resolve refs and flatten ``allOf`` compositions into one schema."""
        target, _ = self.resolve(node)
        if not isinstance(target, dict):
            return target
        if isinstance(target.get("allOf"), list):
            return self._flatten_all_of(target, set())
        return target

    def _flatten_all_of(self, schema: Dict[str, Any], seen: set) -> Dict[str, Any]:
        merged: Dict[str, Any] = {k: v for k, v in schema.items() if k != "allOf"}
        props: Dict[str, Any] = {}
        required: List[str] = []
        if isinstance(merged.get("properties"), dict):
            props.update(merged["properties"])
        if isinstance(merged.get("required"), list):
            required.extend(merged["required"])
        for part in schema.get("allOf", []):
            target, chain = self.resolve(part)
            if chain and chain in seen:
                continue
            if chain:
                seen.add(chain)
            if not isinstance(target, dict):
                continue
            if isinstance(target.get("allOf"), list):
                target = self._flatten_all_of(target, seen)
            for k, v in target.items():
                if k == "properties" and isinstance(v, dict):
                    props.update(v)
                elif k == "required" and isinstance(v, list):
                    for r in v:
                        if r not in required:
                            required.append(r)
                elif k not in merged:
                    merged[k] = v
        if props:
            merged["properties"] = props
        if required:
            merged["required"] = required
        if "type" not in merged and props:
            merged["type"] = "object"
        return merged


def schema_types(schema: Mapping[str, Any]) -> Tuple[Optional[frozenset], bool]:
    """Return ``(non_null_types or None, nullable)`` for a schema.

    Understands OpenAPI 3.0 ``nullable: true``, OpenAPI 3.1 type arrays and
    Swagger 2.0 ``x-nullable: true``.
    """
    raw = schema.get("type")
    nullable = bool(schema.get("nullable")) or bool(schema.get("x-nullable"))
    if raw is None:
        types: Optional[frozenset] = None
    elif isinstance(raw, list):
        types = frozenset(str(t) for t in raw if t != "null")
        if "null" in raw:
            nullable = True
    else:
        types = frozenset([str(raw)])
    if types is None:
        if "properties" in schema:
            types = frozenset(["object"])
        elif "items" in schema:
            types = frozenset(["array"])
    if types is not None and not types:
        types = frozenset(["null"])
    return types, nullable


def type_label(schema: Mapping[str, Any]) -> str:
    types, nullable = schema_types(schema)
    if types is None:
        label = "any"
    else:
        label = "|".join(sorted(types))
    if schema.get("format"):
        label += "(%s)" % schema["format"]
    if nullable and types != frozenset(["null"]):
        label += "|null"
    return label


def merge_parameters(
    path_params: Sequence[Any], op_params: Sequence[Any], resolver: RefResolver
) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """Merge path-level and operation-level parameters (operation wins)."""
    merged: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for group in (path_params or [], op_params or []):
        if not isinstance(group, list):
            continue
        for param in group:
            resolved, _ = resolver.resolve(param)
            if not isinstance(resolved, dict):
                continue
            name = resolved.get("name")
            location = resolved.get("in")
            if name is None or location is None:
                continue
            merged[(str(location), str(name))] = normalize_parameter(resolved, resolver)
    return merged


_SCHEMA_KEYS = (
    "type", "format", "enum", "items", "minimum", "maximum", "exclusiveMinimum",
    "exclusiveMaximum", "minLength", "maxLength", "pattern", "minItems", "maxItems",
    "multipleOf", "uniqueItems", "default", "x-nullable",
)


def normalize_parameter(param: Dict[str, Any], resolver: RefResolver) -> Dict[str, Any]:
    """Return a parameter with a ``schema`` key (Swagger 2.0 inline types)."""
    out = dict(param)
    if "schema" in out:
        out["schema"] = resolver.resolve_schema(out["schema"])
    elif isinstance(out.get("content"), dict):
        for media in out["content"].values():
            if isinstance(media, dict) and "schema" in media:
                out["schema"] = resolver.resolve_schema(media["schema"])
                break
        else:
            out["schema"] = {}
    else:
        out["schema"] = {k: v for k, v in out.items() if k in _SCHEMA_KEYS}
    if out.get("in") == "path":
        out["required"] = True
    else:
        out["required"] = bool(out.get("required", False))
    return out
