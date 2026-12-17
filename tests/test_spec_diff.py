import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from api_diff.loader import LoadError, RefResolver, detect_spec_version  # noqa: E402
from api_diff.spec_diff import diff_specs  # noqa: E402


def oas3(paths, components=None, **extra):
    doc = {"openapi": "3.0.3", "info": {"title": "t", "version": "1"}, "paths": paths}
    if components is not None:
        doc["components"] = components
    doc.update(extra)
    return doc


def sw2(paths, **extra):
    doc = {"swagger": "2.0", "info": {"title": "t", "version": "1"}, "paths": paths}
    doc.update(extra)
    return doc


def codes(result, severity=None):
    return result.codes(severity)


def breaking(result):
    return set(result.codes()) and {c.code for c in result.breaking_changes}


class VersionDetectionTests(unittest.TestCase):
    def test_detect(self):
        self.assertEqual(detect_spec_version({"openapi": "3.0.0"}), "openapi3")
        self.assertEqual(detect_spec_version({"openapi": "3.1.0"}), "openapi3")
        self.assertEqual(detect_spec_version({"swagger": "2.0"}), "swagger2")

    def test_invalid(self):
        for doc in ([], {"openapi": "2.0"}, {}, {"swagger": "1.2"}):
            with self.assertRaises(LoadError):
                detect_spec_version(doc)


class RefResolverTests(unittest.TestCase):
    def test_components_and_escaped_pointer(self):
        doc = {"components": {"schemas": {"a/b": {"type": "string"}, "x~y": {"type": "integer"}}}}
        r = RefResolver(doc)
        self.assertEqual(r.resolve({"$ref": "#/components/schemas/a~1b"})[0], {"type": "string"})
        self.assertEqual(r.resolve({"$ref": "#/components/schemas/x~0y"})[0], {"type": "integer"})

    def test_cycle_does_not_loop(self):
        doc = {"definitions": {"A": {"$ref": "#/definitions/B"}, "B": {"$ref": "#/definitions/A"}}}
        target, chain = RefResolver(doc).resolve({"$ref": "#/definitions/A"})
        self.assertIn("$ref", target)
        self.assertGreaterEqual(len(chain), 2)

    def test_all_of_flattened(self):
        doc = {"components": {"schemas": {"Base": {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]}}}}
        schema = {"allOf": [{"$ref": "#/components/schemas/Base"}, {"properties": {"name": {"type": "string"}}}]}
        flat = RefResolver(doc).resolve_schema(schema)
        self.assertEqual(set(flat["properties"]), {"id", "name"})
        self.assertEqual(flat["required"], ["id"])


class EndpointTests(unittest.TestCase):
    def test_identical_specs_have_no_changes(self):
        doc = oas3({"/a": {"get": {"responses": {"200": {"description": "ok"}}}}})
        self.assertEqual(diff_specs(doc, copy.deepcopy(doc)).changes, [])

    def test_deleted_path_is_breaking(self):
        old = oas3({"/a": {"get": {"responses": {}}}, "/b": {"get": {"responses": {}}}})
        new = oas3({"/a": {"get": {"responses": {}}}})
        r = diff_specs(old, new)
        self.assertIn("path.removed", breaking(r))
        self.assertTrue(r.has_breaking)

    def test_added_path_is_non_breaking(self):
        old = oas3({"/a": {"get": {"responses": {}}}})
        new = oas3({"/a": {"get": {"responses": {}}}, "/b": {"post": {"responses": {}}}})
        r = diff_specs(old, new)
        self.assertFalse(r.has_breaking)
        self.assertIn("path.added", codes(r))

    def test_deleted_method_is_breaking(self):
        old = oas3({"/a": {"get": {"responses": {}}, "delete": {"responses": {}}}})
        new = oas3({"/a": {"get": {"responses": {}}}})
        r = diff_specs(old, new)
        self.assertEqual([c.code for c in r.breaking_changes], ["method.removed"])
        self.assertEqual(r.breaking_changes[0].location, "DELETE /a")

    def test_added_method_is_non_breaking(self):
        old = oas3({"/a": {"get": {"responses": {}}}})
        new = oas3({"/a": {"get": {"responses": {}}, "post": {"responses": {}}}})
        r = diff_specs(old, new)
        self.assertFalse(r.has_breaking)
        self.assertIn("method.added", codes(r))

    def test_deprecated_operation_is_non_breaking(self):
        old = oas3({"/a": {"get": {"responses": {}}}})
        new = oas3({"/a": {"get": {"deprecated": True, "responses": {}}}})
        r = diff_specs(old, new)
        self.assertFalse(r.has_breaking)
        self.assertIn("operation.deprecated", codes(r))

    def test_path_item_ref(self):
        old = oas3({"/a": {"$ref": "#/components/pathItems/A"}}, {"pathItems": {"A": {"get": {"responses": {}}}}})
        new = oas3({"/a": {}}, {"pathItems": {"A": {"get": {"responses": {}}}}})
        self.assertIn("method.removed", breaking(diff_specs(old, new)))


class ParameterTests(unittest.TestCase):
    def _spec(self, params, path_params=None, version="3"):
        op = {"parameters": params, "responses": {"200": {"description": "ok"}}}
        item = {"get": op}
        if path_params:
            item["parameters"] = path_params
        return oas3({"/a": item}) if version == "3" else sw2({"/a": item})

    def test_added_required_parameter_breaking(self):
        old = self._spec([])
        new = self._spec([{"name": "q", "in": "query", "required": True, "schema": {"type": "string"}}])
        self.assertIn("parameter.added_required", breaking(diff_specs(old, new)))

    def test_added_optional_parameter_non_breaking(self):
        old = self._spec([])
        new = self._spec([{"name": "q", "in": "query", "schema": {"type": "string"}}])
        r = diff_specs(old, new)
        self.assertFalse(r.has_breaking)
        self.assertIn("parameter.added_optional", codes(r))

    def test_optional_to_required_breaking(self):
        old = self._spec([{"name": "q", "in": "query", "schema": {"type": "string"}}])
        new = self._spec([{"name": "q", "in": "query", "required": True, "schema": {"type": "string"}}])
        self.assertIn("parameter.became_required", breaking(diff_specs(old, new)))

    def test_required_to_optional_non_breaking(self):
        old = self._spec([{"name": "q", "in": "header", "required": True, "schema": {"type": "string"}}])
        new = self._spec([{"name": "q", "in": "header", "schema": {"type": "string"}}])
        r = diff_specs(old, new)
        self.assertFalse(r.has_breaking)
        self.assertIn("parameter.became_optional", codes(r))

    def test_removed_parameter_non_breaking(self):
        old = self._spec([{"name": "q", "in": "cookie", "required": True, "schema": {"type": "string"}}])
        r = diff_specs(old, self._spec([]))
        self.assertFalse(r.has_breaking)
        self.assertIn("parameter.removed", codes(r))

    def test_path_level_parameters_merged_and_overridden(self):
        old = self._spec([], path_params=[{"name": "id", "in": "query", "schema": {"type": "string"}}])
        new = self._spec([{"name": "id", "in": "query", "required": True, "schema": {"type": "string"}}],
                         path_params=[{"name": "id", "in": "query", "schema": {"type": "string"}}])
        self.assertIn("parameter.became_required", breaking(diff_specs(old, new)))
        # operation-level overrides path-level: both optional at operation level => no change
        a = self._spec([{"name": "id", "in": "query", "schema": {"type": "string"}}],
                       path_params=[{"name": "id", "in": "query", "required": True, "schema": {"type": "string"}}])
        self.assertEqual(diff_specs(a, copy.deepcopy(a)).changes, [])

    def test_parameter_ref(self):
        old = oas3({"/a": {"get": {"parameters": [], "responses": {}}}})
        new = oas3(
            {"/a": {"get": {"parameters": [{"$ref": "#/components/parameters/Tenant"}], "responses": {}}}},
            {"parameters": {"Tenant": {"name": "tenant", "in": "header", "required": True, "schema": {"type": "string"}}}},
        )
        self.assertIn("parameter.added_required", breaking(diff_specs(old, new)))

    def test_type_change_breaking(self):
        for a, b in (("string", "integer"), ("number", "integer")):
            old = self._spec([{"name": "q", "in": "query", "schema": {"type": a}}])
            new = self._spec([{"name": "q", "in": "query", "schema": {"type": b}}])
            self.assertIn("request.type_changed", breaking(diff_specs(old, new)), (a, b))

    def test_integer_to_number_is_widening(self):
        old = self._spec([{"name": "q", "in": "query", "schema": {"type": "integer"}}])
        new = self._spec([{"name": "q", "in": "query", "schema": {"type": "number"}}])
        self.assertFalse(diff_specs(old, new).has_breaking)

    def test_enum_narrowed_breaking(self):
        old = self._spec([{"name": "s", "in": "query", "schema": {"type": "string", "enum": ["a", "b", "c"]}}])
        new = self._spec([{"name": "s", "in": "query", "schema": {"type": "string", "enum": ["a", "b"]}}])
        self.assertIn("request.enum_narrowed", breaking(diff_specs(old, new)))
        wider = self._spec([{"name": "s", "in": "query", "schema": {"type": "string", "enum": ["a", "b", "c", "d"]}}])
        self.assertFalse(diff_specs(old, wider).has_breaking)

    def test_constraints_tightened_breaking(self):
        cases = [
            ({"minimum": 1}, {"minimum": 5}),
            ({}, {"minimum": 5}),
            ({"maximum": 100}, {"maximum": 50}),
            ({"minLength": 1}, {"minLength": 3}),
            ({"maxLength": 10}, {"maxLength": 5}),
            ({}, {"maxLength": 5}),
            ({}, {"pattern": "^[a-z]+$"}),
            ({"pattern": "^[a-z]+$"}, {"pattern": "^[a-z]{3}$"}),
        ]
        for o, n in cases:
            old = self._spec([{"name": "q", "in": "query", "schema": dict({"type": "string"}, **o)}])
            new = self._spec([{"name": "q", "in": "query", "schema": dict({"type": "string"}, **n)}])
            self.assertIn("request.constraint_tightened", breaking(diff_specs(old, new)), (o, n))

    def test_constraints_relaxed_non_breaking(self):
        old = self._spec([{"name": "q", "in": "query", "schema": {"type": "integer", "minimum": 5, "maximum": 10}}])
        new = self._spec([{"name": "q", "in": "query", "schema": {"type": "integer", "minimum": 1}}])
        r = diff_specs(old, new)
        self.assertFalse(r.has_breaking)
        self.assertIn("request.constraint_relaxed", codes(r))

    def test_deprecated_parameter_non_breaking(self):
        old = self._spec([{"name": "q", "in": "query", "schema": {"type": "string"}}])
        new = self._spec([{"name": "q", "in": "query", "deprecated": True, "schema": {"type": "string"}}])
        r = diff_specs(old, new)
        self.assertFalse(r.has_breaking)
        self.assertIn("parameter.deprecated", codes(r))

    def test_swagger2_parameters(self):
        old = self._spec([{"name": "limit", "in": "query", "type": "integer", "maximum": 100}], version="2")
        new = self._spec(
            [
                {"name": "limit", "in": "query", "type": "integer", "maximum": 10},
                {"name": "token", "in": "header", "type": "string", "required": True},
            ],
            version="2",
        )
        b = breaking(diff_specs(old, new))
        self.assertIn("request.constraint_tightened", b)
        self.assertIn("parameter.added_required", b)


class RequestBodyTests(unittest.TestCase):
    def _spec(self, schema, required=False, media="application/json"):
        rb = {"required": required, "content": {media: {"schema": schema}}}
        return oas3({"/a": {"post": {"requestBody": rb, "responses": {"200": {"description": "ok"}}}}})

    def test_optional_to_required_body(self):
        s = {"type": "object"}
        self.assertIn("request_body.became_required", breaking(diff_specs(self._spec(s), self._spec(s, required=True))))
        r = diff_specs(self._spec(s, required=True), self._spec(s))
        self.assertFalse(r.has_breaking)

    def test_added_required_body(self):
        old = oas3({"/a": {"post": {"responses": {}}}})
        self.assertIn("request_body.added_required", breaking(diff_specs(old, self._spec({}, required=True))))
        self.assertFalse(diff_specs(old, self._spec({})).has_breaking)

    def test_media_type_removed(self):
        old = oas3({"/a": {"post": {"requestBody": {"content": {
            "application/json": {"schema": {}}, "application/xml": {"schema": {}}}}, "responses": {}}}})
        new = self._spec({})
        self.assertIn("request_body.media_type_removed", breaking(diff_specs(old, new)))

    def test_required_field_added(self):
        old = self._spec({"$ref": "#/components/schemas/N"})
        old["components"] = {"schemas": {"N": {"type": "object", "properties": {"a": {"type": "string"}}}}}
        new = copy.deepcopy(old)
        new["components"]["schemas"]["N"]["properties"]["b"] = {"type": "string"}
        new["components"]["schemas"]["N"]["required"] = ["b"]
        self.assertIn("request.property_added_required", breaking(diff_specs(old, new)))
        opt = copy.deepcopy(old)
        opt["components"]["schemas"]["N"]["properties"]["b"] = {"type": "string"}
        r = diff_specs(old, opt)
        self.assertFalse(r.has_breaking)
        self.assertIn("request.property_added_optional", codes(r))

    def test_optional_field_became_required(self):
        old = self._spec({"type": "object", "properties": {"a": {"type": "string"}}})
        new = self._spec({"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]})
        self.assertIn("request.property_became_required", breaking(diff_specs(old, new)))

    def test_field_type_enum_constraints(self):
        base = {"type": "object", "properties": {
            "a": {"type": "number"},
            "b": {"type": "string", "enum": ["x", "y"]},
            "c": {"type": "string", "maxLength": 20},
            "nested": {"type": "object", "properties": {"d": {"type": "string"}}},
        }}
        new = copy.deepcopy(base)
        new["properties"]["a"]["type"] = "integer"
        new["properties"]["b"]["enum"] = ["x"]
        new["properties"]["c"]["maxLength"] = 5
        new["properties"]["nested"]["properties"]["d"]["type"] = "integer"
        r = diff_specs(self._spec(base), self._spec(new))
        b = breaking(r)
        self.assertIn("request.type_changed", b)
        self.assertIn("request.enum_narrowed", b)
        self.assertIn("request.constraint_tightened", b)
        locs = {c.location for c in r.breaking_changes}
        self.assertTrue(any(l.endswith("nested.d") for l in locs), locs)

    def test_swagger2_body_parameter(self):
        def spec(schema, required=False, consumes=None):
            op = {"parameters": [{"name": "body", "in": "body", "required": required, "schema": schema}],
                  "responses": {"200": {"description": "ok"}}}
            if consumes:
                op["consumes"] = consumes
            return sw2({"/a": {"post": op}}, definitions={"X": {"type": "object", "properties": {"p": {"type": "string"}}}})
        old = spec({"$ref": "#/definitions/X"})
        new = spec({"$ref": "#/definitions/X"}, required=True)
        self.assertIn("request_body.became_required", breaking(diff_specs(old, new)))
        new2 = spec({"type": "object", "properties": {"p": {"type": "string"}, "q": {"type": "string"}}, "required": ["q"]})
        self.assertIn("request.property_added_required", breaking(diff_specs(old, new2)))
        old3 = spec({}, consumes=["application/json", "application/xml"])
        new3 = spec({}, consumes=["application/json"])
        self.assertIn("request_body.media_type_removed", breaking(diff_specs(old3, new3)))

    def test_swagger2_form_data(self):
        def spec(params):
            return sw2({"/a": {"post": {"parameters": params, "consumes": ["multipart/form-data"], "responses": {}}}})
        old = spec([{"name": "f", "in": "formData", "type": "string"}])
        new = spec([{"name": "f", "in": "formData", "type": "string", "required": True}])
        self.assertIn("request.property_became_required", breaking(diff_specs(old, new)))


class ResponseSchemaTests(unittest.TestCase):
    def _spec(self, schema, responses=None, version="3"):
        if responses is None:
            if version == "3":
                responses = {"200": {"description": "ok", "content": {"application/json": {"schema": schema}}}}
            else:
                responses = {"200": {"description": "ok", "schema": schema}}
        return oas3({"/a": {"get": {"responses": responses}}}) if version == "3" else sw2({"/a": {"get": {"responses": responses}}})

    def test_status_removed_and_added(self):
        old = self._spec(None, {"200": {"description": "ok"}, "404": {"description": "nf"}})
        new = self._spec(None, {"200": {"description": "ok"}, "410": {"description": "gone"}})
        r = diff_specs(old, new)
        self.assertIn("response.status_removed", breaking(r))
        self.assertIn("response.status_added", codes(r))
        removed = [c for c in r.breaking_changes if c.code == "response.status_removed"][0]
        self.assertIn("404", removed.message)

    def test_success_status_removed_mentions_success(self):
        old = self._spec(None, {"200": {"description": "ok"}})
        new = self._spec(None, {"201": {"description": "created"}})
        r = diff_specs(old, new)
        self.assertIn("success", [c for c in r.breaking_changes][0].message)

    def test_response_ref(self):
        old = oas3({"/a": {"get": {"responses": {"200": {"$ref": "#/components/responses/Ok"}}}}},
                   {"responses": {"Ok": {"description": "ok"}}})
        new = oas3({"/a": {"get": {"responses": {}}}})
        self.assertIn("response.status_removed", breaking(diff_specs(old, new)))

    def test_media_type_removed(self):
        old = self._spec(None, {"200": {"description": "ok", "content": {
            "application/json": {"schema": {}}, "text/csv": {"schema": {}}}}})
        new = self._spec({})
        self.assertIn("response.media_type_removed", breaking(diff_specs(old, new)))

    def test_deleted_field_breaking_added_field_non_breaking(self):
        old = self._spec({"type": "object", "properties": {"a": {"type": "string"}, "b": {"type": "string"}}})
        new = self._spec({"type": "object", "properties": {"a": {"type": "string"}, "c": {"type": "string"}}})
        r = diff_specs(old, new)
        self.assertIn("response.property_removed", breaking(r))
        self.assertIn("response.property_added", codes(r))

    def test_type_changes(self):
        for a, b in (("integer", "string"), ("object", "array"), ("boolean", "string")):
            old = self._spec({"type": "object", "properties": {"a": {"type": a}}})
            new = self._spec({"type": "object", "properties": {"a": {"type": b}}})
            self.assertIn("response.type_changed", breaking(diff_specs(old, new)), (a, b))

    def test_nullable(self):
        old = self._spec({"type": "object", "properties": {"a": {"type": "string"}}})
        new = self._spec({"type": "object", "properties": {"a": {"type": "string", "nullable": True}}})
        self.assertIn("response.nullable_added", breaking(diff_specs(old, new)))
        self.assertFalse(diff_specs(new, old).has_breaking)

    def test_openapi_31_type_array_nullable(self):
        old = self._spec({"type": "object", "properties": {"a": {"type": "string"}}})
        old["openapi"] = "3.1.0"
        new = self._spec({"type": "object", "properties": {"a": {"type": ["string", "null"]}}})
        new["openapi"] = "3.1.0"
        self.assertIn("response.nullable_added", breaking(diff_specs(old, new)))
        same = self._spec({"type": "object", "properties": {"a": {"type": "string"}}})
        same["openapi"] = "3.1.0"
        self.assertEqual(diff_specs(old, same).changes, [])

    def test_required_to_optional_breaking(self):
        old = self._spec({"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]})
        new = self._spec({"type": "object", "properties": {"a": {"type": "string"}}})
        self.assertIn("response.property_became_optional", breaking(diff_specs(old, new)))
        self.assertFalse(diff_specs(new, old).has_breaking)

    def test_enum_changes(self):
        old = self._spec({"type": "string", "enum": ["a", "b"]})
        narrowed = self._spec({"type": "string", "enum": ["a"]})
        widened = self._spec({"type": "string", "enum": ["a", "b", "c"]})
        self.assertIn("response.enum_narrowed", breaking(diff_specs(old, narrowed)))
        self.assertIn("response.enum_widened", breaking(diff_specs(old, widened)))

    def test_nested_array_items_and_objects(self):
        old = self._spec({"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "integer"},
            "children": {"type": "array", "items": {"type": "object", "properties": {"name": {"type": "string"}}}},
        }}})
        new = copy.deepcopy(old)
        schema = new["paths"]["/a"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
        schema["items"]["properties"]["children"]["items"]["properties"]["name"]["type"] = "integer"
        r = diff_specs(old, new)
        self.assertIn("response.type_changed", breaking(r))
        self.assertTrue(any(c.location.endswith("children[].name") for c in r.breaking_changes),
                        [c.location for c in r.changes])
        del schema["items"]["properties"]["id"]
        self.assertIn("response.property_removed", breaking(diff_specs(old, new)))

    def test_circular_refs_terminate(self):
        def spec(extra_props):
            props = {"name": {"type": "string"}, "children": {"type": "array", "items": {"$ref": "#/components/schemas/Node"}},
                     "parent": {"$ref": "#/components/schemas/Node"}}
            props.update(extra_props)
            return oas3(
                {"/tree": {"get": {"responses": {"200": {"description": "ok", "content": {
                    "application/json": {"schema": {"$ref": "#/components/schemas/Node"}}}}}}}},
                {"schemas": {"Node": {"type": "object", "properties": props}}},
            )
        old = spec({})
        self.assertEqual(diff_specs(old, spec({})).changes, [])
        r = diff_specs(old, spec({}))
        changed = spec({})
        del changed["components"]["schemas"]["Node"]["properties"]["name"]
        r = diff_specs(old, changed)
        self.assertIn("response.property_removed", breaking(r))
        self.assertEqual(len(r.breaking_changes), 1)

    def test_mutual_circular_refs(self):
        def spec(b_type):
            return oas3(
                {"/x": {"get": {"responses": {"200": {"description": "ok", "content": {
                    "application/json": {"schema": {"$ref": "#/components/schemas/A"}}}}}}}},
                {"schemas": {
                    "A": {"type": "object", "properties": {"b": {"$ref": "#/components/schemas/B"}}},
                    "B": {"type": "object", "properties": {"a": {"$ref": "#/components/schemas/A"}, "v": {"type": b_type}}},
                }},
            )
        self.assertEqual(diff_specs(spec("string"), spec("string")).changes, [])
        self.assertIn("response.type_changed", breaking(diff_specs(spec("string"), spec("integer"))))

    def test_swagger2_response_schema_and_definitions(self):
        def spec(props, produces=None):
            op = {"responses": {"200": {"description": "ok", "schema": {"$ref": "#/definitions/Pet"}}}}
            if produces:
                op["produces"] = produces
            return sw2({"/pet": {"get": op}}, definitions={"Pet": {"type": "object", "properties": props}})
        old = spec({"id": {"type": "integer"}, "name": {"type": "string"}})
        new = spec({"id": {"type": "string"}})
        b = breaking(diff_specs(old, new))
        self.assertIn("response.type_changed", b)
        self.assertIn("response.property_removed", b)
        old2 = spec({"id": {"type": "integer"}}, produces=["application/json", "application/xml"])
        new2 = spec({"id": {"type": "integer"}}, produces=["application/json"])
        self.assertIn("response.media_type_removed", breaking(diff_specs(old2, new2)))

    def test_all_of_response(self):
        def spec(props):
            schema = {"allOf": [{"$ref": "#/components/schemas/Base"}, {"type": "object", "properties": props}]}
            return oas3(
                {"/x": {"get": {"responses": {"200": {"description": "ok", "content": {
                    "application/json": {"schema": schema}}}}}}},
                {"schemas": {"Base": {"type": "object", "properties": {"id": {"type": "integer"}}}}},
            )
        old = spec({"name": {"type": "string"}})
        self.assertEqual(diff_specs(old, spec({"name": {"type": "string"}})).changes, [])
        self.assertIn("response.property_removed", breaking(diff_specs(old, spec({}))))


class SecurityTests(unittest.TestCase):
    def _spec(self, op_security=None, global_security=None, schemes=None):
        op = {"responses": {"200": {"description": "ok"}}}
        if op_security is not None:
            op["security"] = op_security
        extra = {}
        if global_security is not None:
            extra["security"] = global_security
        comps = {"securitySchemes": schemes} if schemes is not None else None
        return oas3({"/a": {"get": op}}, comps, **extra)

    def test_open_to_authenticated_global(self):
        old = self._spec()
        new = self._spec(global_security=[{"apiKey": []}])
        self.assertIn("security.authentication_required", breaking(diff_specs(old, new)))

    def test_empty_security_list_is_open(self):
        old = self._spec(op_security=[])
        new = self._spec(op_security=[{"apiKey": []}])
        self.assertIn("security.authentication_required", breaking(diff_specs(old, new)))

    def test_anonymous_option_removed(self):
        old = self._spec(op_security=[{}, {"apiKey": []}])
        new = self._spec(op_security=[{"apiKey": []}])
        self.assertIn("security.authentication_required", breaking(diff_specs(old, new)))

    def test_alternative_removed(self):
        old = self._spec(op_security=[{"apiKey": []}, {"oauth": ["read"]}])
        new = self._spec(op_security=[{"oauth": ["read"]}])
        r = diff_specs(old, new)
        self.assertIn("security.requirement_removed", breaking(r))

    def test_alternative_added_non_breaking(self):
        old = self._spec(op_security=[{"apiKey": []}])
        new = self._spec(op_security=[{"apiKey": []}, {"oauth": ["read"]}])
        r = diff_specs(old, new)
        self.assertFalse(r.has_breaking)
        self.assertIn("security.alternative_added", codes(r))

    def test_scopes_added(self):
        old = self._spec(op_security=[{"oauth": ["read"]}])
        new = self._spec(op_security=[{"oauth": ["read", "write"]}])
        self.assertIn("security.scopes_added", breaking(diff_specs(old, new)))
        r = diff_specs(new, old)
        self.assertFalse(r.has_breaking)

    def test_security_relaxed_non_breaking(self):
        old = self._spec(global_security=[{"apiKey": []}])
        new = self._spec(op_security=[])
        r = diff_specs(old, new)
        self.assertFalse(r.has_breaking)
        self.assertIn("security.relaxed", codes(r))
        r2 = diff_specs(old, self._spec())
        self.assertFalse(r2.has_breaking)

    def test_operation_override_respected(self):
        old = self._spec(op_security=[], global_security=[{"apiKey": []}])
        new = self._spec(op_security=[], global_security=[{"oauth": []}])
        self.assertEqual(diff_specs(old, new).changes, [])

    def test_scheme_definition_changed(self):
        old = self._spec(schemes={"apiKey": {"type": "apiKey", "in": "header", "name": "X-API-Key"}})
        for change in ({"in": "query"}, {"name": "api_key"}, {"type": "http", "scheme": "bearer"}):
            scheme = {"type": "apiKey", "in": "header", "name": "X-API-Key"}
            scheme.update(change)
            self.assertIn("security.scheme_changed", breaking(diff_specs(old, self._spec(schemes={"apiKey": scheme}))), change)
        self.assertEqual(diff_specs(old, copy.deepcopy(old)).changes, [])

    def test_scheme_removed(self):
        old = self._spec(schemes={"apiKey": {"type": "apiKey", "in": "header", "name": "X"}})
        self.assertIn("security.scheme_removed", breaking(diff_specs(old, self._spec(schemes={}))))

    def test_swagger2_security_definitions(self):
        def spec(defs, sec=None):
            op = {"responses": {"200": {"description": "ok"}}}
            doc = sw2({"/a": {"get": op}}, securityDefinitions=defs)
            if sec is not None:
                doc["security"] = sec
            return doc
        old = spec({"k": {"type": "apiKey", "in": "header", "name": "X-Key"}})
        new = spec({"k": {"type": "apiKey", "in": "header", "name": "X-Token"}})
        self.assertIn("security.scheme_changed", breaking(diff_specs(old, new)))
        self.assertIn("security.authentication_required", breaking(diff_specs(old, spec(old["securityDefinitions"], [{"k": []}]))))


class ExamplesTests(unittest.TestCase):
    def test_examples(self):
        import json
        base = os.path.join(os.path.dirname(__file__), "..", "examples")
        with open(os.path.join(base, "openapi_v1.json")) as fh:
            old = json.load(fh)
        with open(os.path.join(base, "openapi_v2.json")) as fh:
            new = json.load(fh)
        r = diff_specs(old, new)
        b = breaking(r)
        for code in ("path.removed", "parameter.added_required", "request.enum_narrowed", "response.property_removed",
                     "response.type_changed", "security.authentication_required", "security.scopes_added",
                     "security.scheme_changed", "response.status_removed", "request.property_added_required"):
            self.assertIn(code, b, code)
        self.assertIn("path.added", codes(r))
        self.assertEqual(diff_specs(old, copy.deepcopy(old)).changes, [])


if __name__ == "__main__":
    unittest.main()
