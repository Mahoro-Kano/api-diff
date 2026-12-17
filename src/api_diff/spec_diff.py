"""Diff engine for OpenAPI 3.x and Swagger 2.0 specifications."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from .loader import (
    HTTP_METHODS,
    LoadError,
    RefResolver,
    detect_spec_version,
    merge_parameters,
    schema_types,
    type_label,
)
from .models import DiffResult, Severity

BREAKING = Severity.BREAKING
NON_BREAKING = Severity.NON_BREAKING


def _fmt(value: Any) -> str:
    if isinstance(value, (list, tuple, set, frozenset)):
        return "[" + ", ".join(_fmt(v) for v in sorted(value, key=repr)) + "]"
    if isinstance(value, str):
        return repr(value)
    return repr(value)


class _SpecView:
    """Normalized view over an OpenAPI 3.x or Swagger 2.0 document."""

    def __init__(self, doc: Dict[str, Any]):
        self.doc = doc
        self.kind = detect_spec_version(doc)
        self.resolver = RefResolver(doc)
        paths = doc.get("paths")
        self.paths: Dict[str, Any] = paths if isinstance(paths, dict) else {}
        sec = doc.get("security")
        self.global_security = sec if isinstance(sec, list) else None
        if self.kind == "openapi3":
            comps = doc.get("components")
            schemes = comps.get("securitySchemes") if isinstance(comps, dict) else None
        else:
            schemes = doc.get("securityDefinitions")
        self.security_schemes: Dict[str, Any] = schemes if isinstance(schemes, dict) else {}

    def path_item(self, path: str) -> Dict[str, Any]:
        item, _ = self.resolver.resolve(self.paths.get(path))
        return item if isinstance(item, dict) else {}

    def operations(self, path: str) -> Dict[str, Dict[str, Any]]:
        item = self.path_item(path)
        ops = {}
        for method in HTTP_METHODS:
            op = item.get(method)
            if isinstance(op, dict):
                ops[method] = op
        return ops

    def parameters(self, path: str, op: Dict[str, Any]) -> Dict[Tuple[str, str], Dict[str, Any]]:
        return merge_parameters(self.path_item(path).get("parameters", []), op.get("parameters", []), self.resolver)

    def media_types(self, obj: Dict[str, Any], op: Dict[str, Any], request: bool) -> Dict[str, Any]:
        """Return ``{media_type: schema_or_None}`` for a request body or response."""
        if self.kind == "openapi3":
            content = obj.get("content")
            if not isinstance(content, dict):
                return {}
            result = {}
            for mt, media in content.items():
                schema = None
                if isinstance(media, dict) and "schema" in media:
                    schema = self.resolver.resolve_schema(media["schema"])
                result[str(mt)] = schema
            return result
        # Swagger 2.0
        if request:
            produces = None
            consumes = op.get("consumes", self.doc.get("consumes"))
            mts = consumes if isinstance(consumes, list) and consumes else ["application/json"]
        else:
            produces = op.get("produces", self.doc.get("produces"))
            mts = produces if isinstance(produces, list) and produces else ["application/json"]
        schema = self.resolver.resolve_schema(obj["schema"]) if "schema" in obj else None
        if schema is None and not request:
            return {}
        return {str(m): schema for m in mts}

    def request_body(self, path: str, op: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Return ``{"required": bool, "media": {mt: schema}}`` or None."""
        if self.kind == "openapi3":
            if "requestBody" not in op:
                return None
            rb, _ = self.resolver.resolve(op["requestBody"])
            if not isinstance(rb, dict):
                return None
            return {"required": bool(rb.get("required", False)), "media": self.media_types(rb, op, True)}
        params = self.parameters(path, op)
        body = None
        form: Dict[str, Dict[str, Any]] = {}
        form_required: List[str] = []
        for (loc, name), p in params.items():
            if loc == "body":
                body = p
            elif loc == "formData":
                form[name] = p.get("schema", {})
                if p.get("required"):
                    form_required.append(name)
        if body is not None:
            schema = self.resolver.resolve_schema(body.get("schema", {}))
            media = {mt: schema for mt in self.media_types(body, op, True)}
            return {"required": bool(body.get("required", False)), "media": media}
        if form:
            schema = {"type": "object", "properties": form, "required": form_required}
            consumes = op.get("consumes", self.doc.get("consumes"))
            mts = consumes if isinstance(consumes, list) and consumes else ["application/x-www-form-urlencoded"]
            return {"required": bool(form_required), "media": {str(m): schema for m in mts}}
        return None

    def responses(self, op: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        responses = op.get("responses")
        if not isinstance(responses, dict):
            return {}
        result = {}
        for code, resp in responses.items():
            resolved, _ = self.resolver.resolve(resp)
            result[str(code)] = resolved if isinstance(resolved, dict) else {}
        return result

    def effective_security(self, op: Dict[str, Any]) -> Optional[List[Any]]:
        sec = op.get("security")
        if isinstance(sec, list):
            return sec
        return self.global_security


def _media_matches(old_mt: str, new_mts: Mapping[str, Any]) -> Optional[str]:
    if old_mt in new_mts:
        return old_mt
    return None


class SpecDiffer:
    def __init__(self, old: Dict[str, Any], new: Dict[str, Any], result: DiffResult):
        self.old = _SpecView(old)
        self.new = _SpecView(new)
        self.result = result

    # -- entry ---------------------------------------------------------------
    def run(self) -> None:
        self.result.meta["old_version"] = self.old.doc.get("openapi", self.old.doc.get("swagger"))
        self.result.meta["new_version"] = self.new.doc.get("openapi", self.new.doc.get("swagger"))
        self._compare_security_schemes()
        old_paths = set(self.old.paths)
        new_paths = set(self.new.paths)
        for path in sorted(old_paths - new_paths):
            self.result.breaking("path.removed", path, "Endpoint %s was removed" % path)
        for path in sorted(new_paths - old_paths):
            self.result.non_breaking("path.added", path, "Endpoint %s was added" % path)
        for path in sorted(old_paths & new_paths):
            self._compare_path(path)

    def _compare_path(self, path: str) -> None:
        old_ops = self.old.operations(path)
        new_ops = self.new.operations(path)
        for method in sorted(set(old_ops) - set(new_ops)):
            loc = "%s %s" % (method.upper(), path)
            self.result.breaking("method.removed", loc, "Operation %s was removed" % loc)
        for method in sorted(set(new_ops) - set(old_ops)):
            loc = "%s %s" % (method.upper(), path)
            self.result.non_breaking("method.added", loc, "Operation %s was added" % loc)
        for method in sorted(set(old_ops) & set(new_ops)):
            self._compare_operation(path, method, old_ops[method], new_ops[method])

    def _compare_operation(self, path: str, method: str, old_op: Dict[str, Any], new_op: Dict[str, Any]) -> None:
        loc = "%s %s" % (method.upper(), path)
        if not old_op.get("deprecated") and new_op.get("deprecated"):
            self.result.non_breaking("operation.deprecated", loc, "Operation %s was marked deprecated" % loc)
        self._compare_parameters(loc, self.old.parameters(path, old_op), self.new.parameters(path, new_op))
        self._compare_request_body(loc, self.old.request_body(path, old_op), self.new.request_body(path, new_op))
        self._compare_responses(loc, old_op, new_op)
        self._compare_security(loc, self.old.effective_security(old_op), self.new.effective_security(new_op))

    # -- parameters ----------------------------------------------------------
    def _compare_parameters(
        self,
        loc: str,
        old_params: Dict[Tuple[str, str], Dict[str, Any]],
        new_params: Dict[Tuple[str, str], Dict[str, Any]],
    ) -> None:
        def visible(params):
            # body/formData are handled as the request body
            return {k: v for k, v in params.items() if k[0] not in ("body", "formData")}

        old_p = visible(old_params)
        new_p = visible(new_params)
        for key in sorted(set(new_p) - set(old_p)):
            p = new_p[key]
            ploc = "%s > %s parameter '%s'" % (loc, key[0], key[1])
            if p.get("required"):
                self.result.breaking("parameter.added_required", ploc, "New required %s parameter '%s' was added" % key)
            else:
                self.result.non_breaking("parameter.added_optional", ploc, "New optional %s parameter '%s' was added" % key)
        for key in sorted(set(old_p) - set(new_p)):
            ploc = "%s > %s parameter '%s'" % (loc, key[0], key[1])
            self.result.non_breaking("parameter.removed", ploc, "%s parameter '%s' was removed" % (key[0].capitalize(), key[1]))
        for key in sorted(set(old_p) & set(new_p)):
            o, n = old_p[key], new_p[key]
            ploc = "%s > %s parameter '%s'" % (loc, key[0], key[1])
            if not o.get("required") and n.get("required"):
                self.result.breaking("parameter.became_required", ploc, "Optional %s parameter '%s' became required" % key)
            elif o.get("required") and not n.get("required"):
                self.result.non_breaking("parameter.became_optional", ploc, "Required %s parameter '%s' became optional" % key)
            if not o.get("deprecated") and n.get("deprecated"):
                self.result.non_breaking("parameter.deprecated", ploc, "%s parameter '%s' was marked deprecated" % (key[0].capitalize(), key[1]))
            self._compare_schema(o.get("schema", {}), n.get("schema", {}), ploc, "request",
                                 self.old.resolver, self.new.resolver, set())

    # -- request body --------------------------------------------------------
    def _compare_request_body(self, loc: str, old_rb: Optional[Dict[str, Any]], new_rb: Optional[Dict[str, Any]]) -> None:
        bloc = loc + " > requestBody"
        if old_rb is None and new_rb is None:
            return
        if old_rb is None and new_rb is not None:
            if new_rb["required"]:
                self.result.breaking("request_body.added_required", bloc, "A required request body was added")
            else:
                self.result.non_breaking("request_body.added_optional", bloc, "An optional request body was added")
            return
        if old_rb is not None and new_rb is None:
            self.result.non_breaking("request_body.removed", bloc, "Request body was removed")
            return
        assert old_rb is not None and new_rb is not None
        if not old_rb["required"] and new_rb["required"]:
            self.result.breaking("request_body.became_required", bloc, "Request body changed from optional to required")
        elif old_rb["required"] and not new_rb["required"]:
            self.result.non_breaking("request_body.became_optional", bloc, "Request body changed from required to optional")
        old_media, new_media = old_rb["media"], new_rb["media"]
        for mt in sorted(set(old_media) - set(new_media)):
            self.result.breaking("request_body.media_type_removed", "%s > %s" % (bloc, mt),
                                 "Request media type '%s' is no longer supported" % mt)
        for mt in sorted(set(new_media) - set(old_media)):
            self.result.non_breaking("request_body.media_type_added", "%s > %s" % (bloc, mt),
                                     "Request media type '%s' was added" % mt)
        for mt in sorted(set(old_media) & set(new_media)):
            o, n = old_media[mt], new_media[mt]
            if isinstance(o, dict) and isinstance(n, dict):
                self._compare_schema(o, n, "%s > %s" % (bloc, mt), "request", self.old.resolver, self.new.resolver, set())

    # -- responses -----------------------------------------------------------
    def _compare_responses(self, loc: str, old_op: Dict[str, Any], new_op: Dict[str, Any]) -> None:
        old_resps = self.old.responses(old_op)
        new_resps = self.new.responses(new_op)
        for code in sorted(set(old_resps) - set(new_resps)):
            kind = "success " if code.startswith("2") else ""
            self.result.breaking("response.status_removed", "%s > response %s" % (loc, code),
                                 "Response status code %s (%sresponse) was removed" % (code, kind))
        for code in sorted(set(new_resps) - set(old_resps)):
            self.result.non_breaking("response.status_added", "%s > response %s" % (loc, code),
                                     "Response status code %s was added" % code)
        for code in sorted(set(old_resps) & set(new_resps)):
            rloc = "%s > response %s" % (loc, code)
            old_media = self.old.media_types(old_resps[code], old_op, False)
            new_media = self.new.media_types(new_resps[code], new_op, False)
            for mt in sorted(set(old_media) - set(new_media)):
                self.result.breaking("response.media_type_removed", "%s > %s" % (rloc, mt),
                                     "Response media type '%s' was removed from response %s" % (mt, code))
            for mt in sorted(set(new_media) - set(old_media)):
                self.result.non_breaking("response.media_type_added", "%s > %s" % (rloc, mt),
                                         "Response media type '%s' was added to response %s" % (mt, code))
            for mt in sorted(set(old_media) & set(new_media)):
                o, n = old_media[mt], new_media[mt]
                if isinstance(o, dict) and isinstance(n, dict):
                    self._compare_schema(o, n, "%s > %s" % (rloc, mt), "response", self.old.resolver, self.new.resolver, set())

    # -- schemas -------------------------------------------------------------
    def _compare_schema(
        self,
        old: Any,
        new: Any,
        loc: str,
        direction: str,
        old_res: RefResolver,
        new_res: RefResolver,
        seen: Set[Tuple[int, int]],
    ) -> None:
        old_chain: Tuple[str, ...] = ()
        new_chain: Tuple[str, ...] = ()
        if isinstance(old, dict) and "$ref" in old:
            _, old_chain = old_res.resolve(old)
        if isinstance(new, dict) and "$ref" in new:
            _, new_chain = new_res.resolve(new)
        old = old_res.resolve_schema(old)
        new = new_res.resolve_schema(new)
        if not isinstance(old, dict) or not isinstance(new, dict):
            return
        pair = (id(old), id(new))
        if pair in seen:
            return  # circular reference: already being compared
        seen = seen | {pair}

        is_request = direction == "request"
        prefix = "request" if is_request else "response"

        # Type
        old_types, old_null = schema_types(old)
        new_types, new_null = schema_types(new)
        type_changed = False
        if old_types is not None and new_types is not None and old_types != new_types:
            if is_request and new_types >= old_types:
                # widened accepted input types, e.g. integer -> integer|string
                self.result.non_breaking("request.type_widened", loc,
                                         "Accepted type widened from %s to %s" % (type_label(old), type_label(new)),
                                         old=type_label(old), new=type_label(new))
            elif is_request and old_types == frozenset(["integer"]) and new_types == frozenset(["number"]):
                self.result.non_breaking("request.type_widened", loc,
                                         "Accepted type widened from integer to number",
                                         old="integer", new="number")
            else:
                type_changed = True
        elif old_types is not None and new_types is None and not is_request:
            pass
        if type_changed:
            self.result.breaking(prefix + ".type_changed", loc,
                                 "Type changed from %s to %s" % (type_label(old), type_label(new)),
                                 old=type_label(old), new=type_label(new))
            return  # nested comparison is meaningless after a type change

        # Nullability
        if old_null != new_null:
            if is_request:
                if old_null and not new_null:
                    self.result.breaking("request.nullable_removed", loc, "Null is no longer accepted", old=True, new=False)
                else:
                    self.result.non_breaking("request.nullable_added", loc, "Null is now accepted", old=False, new=True)
            else:
                if new_null and not old_null:
                    self.result.breaking("response.nullable_added", loc,
                                         "Field became nullable (clients may not expect null)", old=False, new=True)
                else:
                    self.result.non_breaking("response.nullable_removed", loc, "Field is no longer nullable", old=True, new=False)

        # Enum
        self._compare_enum(old, new, loc, prefix)

        # Constraints (request side only: tightened input validation breaks clients)
        if is_request:
            self._compare_constraints(old, new, loc)

        effective = new_types if new_types is not None else old_types

        # Objects
        old_props = old.get("properties") if isinstance(old.get("properties"), dict) else {}
        new_props = new.get("properties") if isinstance(new.get("properties"), dict) else {}
        if old_props or new_props or (effective and "object" in effective):
            old_req = set(old.get("required") or []) if isinstance(old.get("required"), list) else set()
            new_req = set(new.get("required") or []) if isinstance(new.get("required"), list) else set()
            for name in sorted(set(new_props) - set(old_props)):
                ploc = "%s.%s" % (loc, name)
                if is_request:
                    if name in new_req:
                        self.result.breaking("request.property_added_required", ploc,
                                             "New required request field '%s' was added" % name)
                    else:
                        self.result.non_breaking("request.property_added_optional", ploc,
                                                 "New optional request field '%s' was added" % name)
                else:
                    self.result.non_breaking("response.property_added", ploc, "Response field '%s' was added" % name)
            for name in sorted(set(old_props) - set(new_props)):
                ploc = "%s.%s" % (loc, name)
                if is_request:
                    self.result.non_breaking("request.property_removed", ploc, "Request field '%s' was removed" % name)
                else:
                    self.result.breaking("response.property_removed", ploc, "Response field '%s' was removed" % name)
            for name in sorted(set(old_props) & set(new_props)):
                ploc = "%s.%s" % (loc, name)
                was_req, is_req = name in old_req, name in new_req
                if is_request:
                    if not was_req and is_req:
                        self.result.breaking("request.property_became_required", ploc,
                                             "Optional request field '%s' became required" % name)
                    elif was_req and not is_req:
                        self.result.non_breaking("request.property_became_optional", ploc,
                                                 "Required request field '%s' became optional" % name)
                else:
                    if was_req and not is_req:
                        self.result.breaking("response.property_became_optional", ploc,
                                             "Response field '%s' is no longer guaranteed (required -> optional)" % name)
                    elif not was_req and is_req:
                        self.result.non_breaking("response.property_became_required", ploc,
                                                 "Response field '%s' became required" % name)
                o_prop, n_prop = old_props[name], new_props[name]
                if (isinstance(o_prop, dict) and isinstance(n_prop, dict)
                        and not o_prop.get("deprecated") and n_prop.get("deprecated")):
                    self.result.non_breaking(prefix + ".property_deprecated", ploc, "Field '%s' was marked deprecated" % name)
                self._compare_schema(o_prop, n_prop, ploc, direction, old_res, new_res, seen)
            # required names without a declared property
            if is_request:
                for name in sorted((new_req - old_req) - set(new_props) - set(old_props)):
                    self.result.breaking("request.property_added_required", "%s.%s" % (loc, name),
                                         "New required request field '%s' was added" % name)

        # Arrays
        if "items" in old or "items" in new:
            o_items, n_items = old.get("items"), new.get("items")
            if isinstance(o_items, dict) and isinstance(n_items, dict):
                self._compare_schema(o_items, n_items, loc + "[]", direction, old_res, new_res, seen)
            elif isinstance(o_items, list) and isinstance(n_items, list):
                for i, (oi, ni) in enumerate(zip(o_items, n_items)):
                    self._compare_schema(oi, ni, "%s[%d]" % (loc, i), direction, old_res, new_res, seen)

        # additionalProperties schema
        o_add, n_add = old.get("additionalProperties"), new.get("additionalProperties")
        if isinstance(o_add, dict) and isinstance(n_add, dict):
            self._compare_schema(o_add, n_add, loc + ".{key}", direction, old_res, new_res, seen)
        if is_request and o_add is not False and n_add is False and (old_props or new_props):
            self.result.breaking("request.additional_properties_forbidden", loc,
                                 "Additional properties are no longer allowed in the request")

        # oneOf / anyOf: compare by position when the number of alternatives is unchanged
        for key in ("oneOf", "anyOf"):
            o_list, n_list = old.get(key), new.get(key)
            if isinstance(o_list, list) and isinstance(n_list, list):
                if len(n_list) < len(o_list):
                    self.result.breaking(prefix + ".composition_narrowed", loc,
                                         "%s alternatives reduced from %d to %d" % (key, len(o_list), len(n_list)))
                for i, (oi, ni) in enumerate(zip(o_list, n_list)):
                    self._compare_schema(oi, ni, "%s.%s[%d]" % (loc, key, i), direction, old_res, new_res, seen)

    def _compare_enum(self, old: Dict[str, Any], new: Dict[str, Any], loc: str, prefix: str) -> None:
        old_enum = old.get("enum") if isinstance(old.get("enum"), list) else None
        new_enum = new.get("enum") if isinstance(new.get("enum"), list) else None
        if old_enum is None and new_enum is None:
            return
        if old_enum is None and new_enum is not None:
            if prefix == "request":
                self.result.breaking("request.enum_added", loc,
                                     "Enum restriction was added, allowed values: %s" % _fmt(new_enum), new=new_enum)
            return
        if old_enum is not None and new_enum is None:
            self.result.non_breaking(prefix + ".enum_removed", loc, "Enum restriction was removed", old=old_enum)
            return
        assert old_enum is not None and new_enum is not None
        removed = [v for v in old_enum if v not in new_enum]
        added = [v for v in new_enum if v not in old_enum]
        if removed:
            self.result.breaking(prefix + ".enum_narrowed", loc,
                                 "Enum values removed: %s" % _fmt(removed), old=old_enum, new=new_enum)
        if added:
            if prefix == "response":
                self.result.breaking("response.enum_widened", loc,
                                     "New enum values added to response: %s (clients may not handle them)" % _fmt(added),
                                     old=old_enum, new=new_enum)
            else:
                self.result.non_breaking("request.enum_widened", loc,
                                         "Enum values added: %s" % _fmt(added), old=old_enum, new=new_enum)

    _LOWER_BOUNDS = ("minimum", "minLength", "minItems", "minProperties", "exclusiveMinimum")
    _UPPER_BOUNDS = ("maximum", "maxLength", "maxItems", "maxProperties", "exclusiveMaximum")

    def _compare_constraints(self, old: Dict[str, Any], new: Dict[str, Any], loc: str) -> None:
        def num(v: Any) -> Optional[float]:
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                return None
            return v

        for key in self._LOWER_BOUNDS + self._UPPER_BOUNDS:
            if key not in new:
                if key in old and num(old[key]) is not None:
                    self.result.non_breaking("request.constraint_relaxed", loc,
                                             "Constraint '%s' (%s) was removed" % (key, old[key]), old={key: old[key]})
                continue
            n_val = num(new[key])
            if n_val is None:
                continue
            o_val = num(old.get(key)) if key in old else None
            if o_val is None:
                self.result.breaking("request.constraint_tightened", loc,
                                     "Constraint '%s: %s' was added" % (key, new[key]), new={key: new[key]})
            elif key in self._LOWER_BOUNDS and n_val > o_val:
                self.result.breaking("request.constraint_tightened", loc,
                                     "Constraint '%s' increased from %s to %s" % (key, old[key], new[key]),
                                     old={key: old[key]}, new={key: new[key]})
            elif key in self._UPPER_BOUNDS and n_val < o_val:
                self.result.breaking("request.constraint_tightened", loc,
                                     "Constraint '%s' decreased from %s to %s" % (key, old[key], new[key]),
                                     old={key: old[key]}, new={key: new[key]})
            elif n_val != o_val:
                self.result.non_breaking("request.constraint_relaxed", loc,
                                         "Constraint '%s' relaxed from %s to %s" % (key, old[key], new[key]),
                                         old={key: old[key]}, new={key: new[key]})
        # boolean exclusive flags (OpenAPI 3.0 / Swagger 2.0)
        for key, bound in (("exclusiveMinimum", "minimum"), ("exclusiveMaximum", "maximum")):
            o_flag, n_flag = old.get(key), new.get(key)
            if isinstance(n_flag, bool) or isinstance(o_flag, bool):
                if n_flag is True and o_flag is not True and bound in new:
                    self.result.breaking("request.constraint_tightened", loc,
                                         "Constraint '%s' became exclusive" % bound)
        if "pattern" in new:
            if "pattern" not in old:
                self.result.breaking("request.constraint_tightened", loc,
                                     "Pattern constraint %s was added" % _fmt(new["pattern"]), new={"pattern": new["pattern"]})
            elif old["pattern"] != new["pattern"]:
                self.result.breaking("request.constraint_tightened", loc,
                                     "Pattern constraint changed from %s to %s" % (_fmt(old["pattern"]), _fmt(new["pattern"])),
                                     old={"pattern": old["pattern"]}, new={"pattern": new["pattern"]})
        elif "pattern" in old:
            self.result.non_breaking("request.constraint_relaxed", loc, "Pattern constraint was removed", old={"pattern": old["pattern"]})
        if "multipleOf" in new and num(new["multipleOf"]) is not None:
            if "multipleOf" not in old:
                self.result.breaking("request.constraint_tightened", loc, "Constraint 'multipleOf: %s' was added" % new["multipleOf"])
            elif num(old["multipleOf"]) is not None and old["multipleOf"] != new["multipleOf"]:
                self.result.breaking("request.constraint_tightened", loc,
                                     "Constraint 'multipleOf' changed from %s to %s" % (old["multipleOf"], new["multipleOf"]))

    # -- security ------------------------------------------------------------
    def _compare_security_schemes(self) -> None:
        old_s, new_s = self.old.security_schemes, self.new.security_schemes
        for name in sorted(set(old_s) - set(new_s)):
            self.result.breaking("security.scheme_removed", "securitySchemes.%s" % name,
                                 "Security scheme '%s' was removed" % name)
        for name in sorted(set(new_s) - set(old_s)):
            self.result.non_breaking("security.scheme_added", "securitySchemes.%s" % name,
                                     "Security scheme '%s' was added" % name)
        for name in sorted(set(old_s) & set(new_s)):
            o, _ = self.old.resolver.resolve(old_s[name])
            n, _ = self.new.resolver.resolve(new_s[name])
            if not isinstance(o, dict) or not isinstance(n, dict):
                continue
            loc = "securitySchemes.%s" % name
            for key in ("type", "in", "name", "scheme", "openIdConnectUrl"):
                if key in o or key in n:
                    ov, nv = o.get(key), n.get(key)
                    if isinstance(ov, str) and isinstance(nv, str) and key in ("scheme", "type"):
                        same = ov.lower() == nv.lower()
                    else:
                        same = ov == nv
                    if not same:
                        self.result.breaking("security.scheme_changed", loc,
                                             "Security scheme '%s' changed '%s' from %s to %s" % (name, key, _fmt(ov), _fmt(nv)),
                                             old={key: ov}, new={key: nv})
            o_flows = o.get("flows") if isinstance(o.get("flows"), dict) else None
            n_flows = n.get("flows") if isinstance(n.get("flows"), dict) else None
            if o_flows is not None and n_flows is not None:
                for flow in sorted(set(o_flows) - set(n_flows)):
                    self.result.non_breaking("security.flow_removed", loc,
                                             "OAuth2 flow '%s' was removed from scheme '%s'" % (flow, name))

    @staticmethod
    def _alternatives(sec: Optional[List[Any]]) -> List[Dict[str, Set[str]]]:
        """Normalize a security requirement list into alternatives.

        ``None`` (no security declared), ``[]`` and alternatives equal to ``{}``
        mean anonymous access is allowed, represented by an empty dict.
        """
        if not sec:
            return [{}]
        alts: List[Dict[str, Set[str]]] = []
        for item in sec:
            if isinstance(item, dict):
                alts.append({str(k): set(v or []) if isinstance(v, list) else set() for k, v in item.items()})
        return alts or [{}]

    @staticmethod
    def _alt_label(alt: Dict[str, Set[str]]) -> str:
        if not alt:
            return "anonymous"
        return " + ".join(
            "%s%s" % (k, "[" + ", ".join(sorted(v)) + "]" if v else "") for k, v in sorted(alt.items())
        )

    @staticmethod
    def _accepts(new_alt: Dict[str, Set[str]], old_alt: Dict[str, Set[str]]) -> bool:
        """True if a client satisfying ``old_alt`` also satisfies ``new_alt``.

        ``new_alt`` must not demand schemes beyond ``old_alt`` and must not
        demand scopes beyond those of ``old_alt``.
        """
        if not set(new_alt) <= set(old_alt):
            return False
        for scheme, scopes in new_alt.items():
            if not scopes <= old_alt.get(scheme, set()):
                return False
        return True

    def _compare_security(self, loc: str, old_sec: Optional[List[Any]], new_sec: Optional[List[Any]]) -> None:
        old_alts = self._alternatives(old_sec)
        new_alts = self._alternatives(new_sec)
        sloc = loc + " > security"
        old_anon = any(not a for a in old_alts)
        new_anon = any(not a for a in new_alts)
        for old_alt in old_alts:
            if any(self._accepts(n, old_alt) for n in new_alts):
                continue
            label = self._alt_label(old_alt)
            if not old_alt:
                self.result.breaking("security.authentication_required", sloc,
                                     "Authentication is now required (previously accessible without credentials)")
                continue
            # Same schemes but more scopes?
            same_schemes = [n for n in new_alts if set(n) == set(old_alt)]
            if same_schemes:
                extra: Set[str] = set()
                for n in same_schemes:
                    for scheme, scopes in n.items():
                        extra |= scopes - old_alt.get(scheme, set())
                self.result.breaking("security.scopes_added", sloc,
                                     "Security requirement '%s' now requires additional scopes: %s" % (label, ", ".join(sorted(extra))))
            else:
                self.result.breaking("security.requirement_removed", sloc,
                                     "Previously accepted security option '%s' is no longer accepted" % label)
        if new_anon and not old_anon:
            self.result.non_breaking("security.relaxed", sloc, "Authentication is no longer required (anonymous access allowed)")
        for new_alt in new_alts:
            if not new_alt and new_anon:
                continue
            if any(self._accepts(new_alt, o) for o in old_alts):
                continue
            if not new_alt:
                if not old_anon:
                    self.result.non_breaking("security.relaxed", sloc, "Anonymous access is now allowed")
            elif not any(set(new_alt) == set(o) for o in old_alts) and not any(self._accepts(o, new_alt) for o in old_alts):
                self.result.non_breaking("security.alternative_added", sloc,
                                         "New security alternative '%s' was added" % self._alt_label(new_alt))


def diff_specs(old: Dict[str, Any], new: Dict[str, Any], old_source: str = "old", new_source: str = "new") -> DiffResult:
    """Compare two parsed OpenAPI 3.x / Swagger 2.0 documents."""
    result = DiffResult(kind="spec", old_source=old_source, new_source=new_source)
    differ = SpecDiffer(old, new, result)
    differ.run()
    return result


__all__ = ["diff_specs", "SpecDiffer", "LoadError"]
