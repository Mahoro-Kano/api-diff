import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from api_diff.loader import LoadError  # noqa: E402
from api_diff.response_diff import diff_response_sources, diff_responses, json_type  # noqa: E402


def breaking(result):
    return {c.code for c in result.breaking_changes}


def codes(result):
    return [c.code for c in result.changes]


class JsonTypeTests(unittest.TestCase):
    def test_bool_before_int(self):
        self.assertEqual(json_type(True), "boolean")
        self.assertEqual(json_type(1), "integer")
        self.assertEqual(json_type(1.5), "number")
        self.assertEqual(json_type(None), "null")
        self.assertEqual(json_type("x"), "string")
        self.assertEqual(json_type([]), "array")
        self.assertEqual(json_type({}), "object")


class ResponseDiffTests(unittest.TestCase):
    def test_identical(self):
        data = {"a": 1, "b": [1, {"c": True}], "d": None}
        self.assertEqual(diff_responses(data, json.loads(json.dumps(data))).changes, [])

    def test_deleted_field_breaking(self):
        r = diff_responses({"a": 1, "b": 2}, {"a": 1})
        self.assertEqual(breaking(r), {"response.field_removed"})
        self.assertEqual(r.breaking_changes[0].location, "$.b")

    def test_added_field_non_breaking(self):
        r = diff_responses({"a": 1}, {"a": 1, "b": 2})
        self.assertFalse(r.has_breaking)
        self.assertIn("response.field_added", codes(r))

    def test_type_changed(self):
        for old, new in ((1, "1"), ("x", 1), ({}, []), ([], {}), (True, 1), (1, True), (False, 0)):
            r = diff_responses({"a": old}, {"a": new})
            self.assertIn("response.type_changed", breaking(r), (old, new))

    def test_integer_and_float_are_numbers(self):
        r = diff_responses({"a": 1}, {"a": 1.0})
        self.assertFalse(r.has_breaking)

    def test_became_null(self):
        r = diff_responses({"a": "x"}, {"a": None})
        self.assertIn("response.became_null", breaking(r))
        r2 = diff_responses({"a": None}, {"a": "x"})
        self.assertFalse(r2.has_breaking)

    def test_nested_objects(self):
        old = {"user": {"profile": {"name": "a", "age": 3}}}
        new = {"user": {"profile": {"name": "a", "age": "3"}}}
        r = diff_responses(old, new)
        self.assertEqual(r.breaking_changes[0].location, "$.user.profile.age")
        r2 = diff_responses(old, {"user": {}})
        self.assertEqual(r2.breaking_changes[0].location, "$.user.profile")

    def test_root_type_change(self):
        r = diff_responses([1], {"a": 1})
        self.assertIn("response.type_changed", breaking(r))

    def test_arrays_of_objects(self):
        old = [{"id": 1, "name": "a", "email": "e"}, {"id": 2, "name": "b", "email": "f"}]
        new = [{"id": 3, "name": "c", "sku": "s"}]
        r = diff_responses({"items": old}, {"items": new})
        self.assertIn("response.field_removed", breaking(r))
        self.assertIn("response.field_added", codes(r))
        self.assertEqual([c.location for c in r.breaking_changes], ["$.items[].email"])

    def test_array_element_type_changed(self):
        r = diff_responses({"a": [1, 2]}, {"a": ["1", "2"]})
        self.assertIn("response.array_item_type_changed", breaking(r))
        r2 = diff_responses({"a": [True]}, {"a": [1]})
        self.assertIn("response.array_item_type_changed", breaking(r2))

    def test_array_element_became_null(self):
        r = diff_responses({"a": [{"n": "x"}]}, {"a": [{"n": None}]})
        self.assertIn("response.became_null", breaking(r))

    def test_nested_arrays(self):
        r = diff_responses({"m": [[1, 2], [3]]}, {"m": [["1"]]})
        self.assertIn("response.array_item_type_changed", breaking(r))
        self.assertEqual(r.breaking_changes[0].location, "$.m[][]")

    def test_empty_arrays_do_not_report(self):
        r = diff_responses({"a": [{"x": 1}]}, {"a": []})
        self.assertFalse(r.has_breaking)

    def test_check_values(self):
        old = {"a": 1, "b": "x", "c": [1, 2]}
        new = {"a": 2, "b": "y", "c": [1, 3, 4]}
        self.assertEqual(diff_responses(old, new).changes, [])
        r = diff_responses(old, new, check_values=True)
        self.assertFalse(r.has_breaking)
        c = codes(r)
        self.assertIn("response.value_changed", c)
        self.assertIn("response.array_length_changed", c)

    def test_examples(self):
        base = os.path.join(os.path.dirname(__file__), "..", "examples")
        r = diff_response_sources(os.path.join(base, "response_v1.json"), os.path.join(base, "response_v2.json"))
        b = breaking(r)
        self.assertIn("response.type_changed", b)
        self.assertIn("response.field_removed", b)
        self.assertIn("response.array_item_type_changed", b)
        self.assertIn("response.became_null", b)
        same = diff_response_sources(os.path.join(base, "response_v1.json"), os.path.join(base, "response_v1.json"))
        self.assertEqual(same.changes, [])


ROUTES = {
    "/v1/users": (200, {"users": [{"id": 1, "name": "a", "email": "a@x"}], "total": 1}, "application/json"),
    "/v2/users": (200, {"users": [{"id": "1", "name": "a"}], "total": 1, "next": None}, "application/json"),
    "/v1/same": (200, {"ok": True}, "application/json"),
    "/v2/error": (500, {"error": "boom"}, "application/json"),
    "/v2/missing": (404, "<html>not found</html>", "text/html"),
    "/v2/created": (201, {"ok": True}, "application/json"),
    "/bad-json": (200, "not json", "text/plain"),
}
RECEIVED = []


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        RECEIVED.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
        if self.path == "/secure":
            if self.headers.get("Authorization") == "Bearer secret":
                status, body, ctype = 200, {"ok": True, "user": "me"}, "application/json"
            else:
                status, body, ctype = 401, {"error": "unauthorized"}, "application/json"
        elif self.path == "/echo-method":
            status, body, ctype = 200, {"method": "GET"}, "application/json"
        elif self.path in ROUTES:
            status, body, ctype = ROUTES[self.path]
        else:
            status, body, ctype = 404, {"error": "no route"}, "application/json"
        data = (json.dumps(body) if not isinstance(body, str) else body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        data = json.dumps({"method": "POST"}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class LiveUrlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def url(self, path):
        return self.base + path

    def test_json_diff_between_urls(self):
        r = diff_response_sources(self.url("/v1/users"), self.url("/v2/users"))
        b = breaking(r)
        self.assertIn("response.array_item_type_changed", b)
        self.assertIn("response.field_removed", b)
        self.assertIn("response.field_added", codes(r))
        self.assertEqual(r.meta["old_status"], 200)

    def test_same_url(self):
        r = diff_response_sources(self.url("/v1/same"), self.url("/v1/same"))
        self.assertEqual(r.changes, [])

    def test_status_200_to_500(self):
        r = diff_response_sources(self.url("/v1/same"), self.url("/v2/error"))
        self.assertIn("response.status_changed", breaking(r))
        self.assertEqual(r.meta["new_status"], 500)

    def test_status_200_to_404_non_json(self):
        r = diff_response_sources(self.url("/v1/same"), self.url("/v2/missing"))
        self.assertIn("response.status_changed", breaking(r))

    def test_status_200_to_201(self):
        r = diff_response_sources(self.url("/v1/same"), self.url("/v2/created"))
        self.assertTrue(r.has_breaking)

    def test_headers_sent(self):
        RECEIVED.clear()
        r = diff_response_sources(
            self.url("/secure"),
            self.url("/secure"),
            headers={"Authorization": "Bearer secret", "X-Trace": "abc"},
        )
        self.assertEqual(r.changes, [])
        self.assertEqual(len(RECEIVED), 2)
        for _, hdrs in RECEIVED:
            self.assertEqual(hdrs.get("authorization"), "Bearer secret")
            self.assertEqual(hdrs.get("x-trace"), "abc")

    def test_per_side_headers(self):
        r = diff_response_sources(
            self.url("/secure"),
            self.url("/secure"),
            old_headers={"Authorization": "Bearer secret"},
        )
        self.assertIn("response.status_changed", breaking(r))
        r2 = diff_response_sources(
            self.url("/secure"),
            self.url("/secure"),
            headers={"Authorization": "Bearer wrong"},
            new_headers={"Authorization": "Bearer secret"},
            old_headers={"Authorization": "Bearer secret"},
        )
        self.assertEqual(r2.changes, [])

    def test_method(self):
        r = diff_response_sources(self.url("/echo-method"), self.url("/echo-method"), method="POST", check_values=True)
        self.assertEqual(r.changes, [])
        r2 = diff_response_sources(self.url("/echo-method"), self.url("/echo-method"), method="POST")
        self.assertEqual(r2.changes, [])
        r3 = diff_response_sources(self.url("/v1/same"), self.url("/echo-method"), check_values=True)
        self.assertIn("response.field_added", codes(r3))

    def test_invalid_json_body(self):
        with self.assertRaises(LoadError):
            diff_response_sources(self.url("/bad-json"), self.url("/v1/same"))

    def test_connection_error(self):
        with self.assertRaises(LoadError):
            diff_response_sources("http://127.0.0.1:9/unreachable", self.url("/v1/same"), timeout=2)

    def test_missing_file(self):
        with self.assertRaises(LoadError):
            diff_response_sources("/nonexistent/file.json", self.url("/v1/same"))


if __name__ == "__main__":
    unittest.main()
