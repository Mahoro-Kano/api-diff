import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from api_diff.formatters import format_json, format_markdown, format_result, format_text  # noqa: E402
from api_diff.models import DiffResult, Severity  # noqa: E402


def sample():
    r = DiffResult("spec", "old.json", "new.json")
    r.non_breaking("path.added", "/health", "Endpoint /health was added")
    r.breaking("path.removed", "/orders", "Endpoint /orders was removed")
    r.breaking("response.type_changed", "GET /pets > id", "Type changed from integer to string | see docs", old="integer", new="string")
    return r


class ModelTests(unittest.TestCase):
    def test_to_dict(self):
        r = sample()
        d = r.to_dict()
        self.assertEqual(d["summary"], {"breaking": 2, "non_breaking": 1, "total": 3, "has_breaking": True})
        self.assertEqual(d["changes"][0]["severity"], "breaking")
        tc = [c for c in d["changes"] if c["code"] == "response.type_changed"][0]; self.assertEqual(tc["old"], "integer")
        self.assertEqual(len(r.to_dict(only_breaking=True)["changes"]), 2)
        self.assertEqual(Severity.BREAKING.value, "breaking")


class TextFormatterTests(unittest.TestCase):
    def test_text(self):
        out = format_text(sample())
        self.assertIn("BREAKING CHANGES (2)", out)
        self.assertIn("NON-BREAKING CHANGES (1)", out)
        self.assertIn("Summary: 2 breaking, 1 non-breaking", out)
        self.assertNotIn("\033[", out)
        self.assertLess(out.index("BREAKING CHANGES"), out.index("NON-BREAKING"))

    def test_color(self):
        self.assertIn("\033[", format_text(sample(), color=True))

    def test_only_breaking(self):
        out = format_text(sample(), only_breaking=True)
        self.assertNotIn("NON-BREAKING", out)
        self.assertNotIn("/health", out)

    def test_no_changes(self):
        out = format_text(DiffResult("response", "a", "b"))
        self.assertIn("No changes detected.", out)


class MarkdownFormatterTests(unittest.TestCase):
    def test_markdown(self):
        out = format_markdown(sample())
        self.assertTrue(out.startswith("# api-diff"))
        self.assertIn("## Breaking changes (2)", out)
        self.assertIn("## Non-breaking changes (1)", out)
        self.assertIn("| Location | Code | Description |", out)
        self.assertIn("\\|", out)  # pipe escaped inside table cell
        self.assertIn("**Breaking changes detected**", out)

    def test_only_breaking(self):
        out = format_markdown(sample(), only_breaking=True)
        self.assertNotIn("Non-breaking changes (", out)


class JsonFormatterTests(unittest.TestCase):
    def test_json_valid(self):
        data = json.loads(format_json(sample()))
        self.assertEqual(data["kind"], "spec")
        self.assertEqual(data["old"], "old.json")
        self.assertEqual(len(data["changes"]), 3)
        self.assertEqual(data["summary"]["breaking"], 2)

    def test_json_only_breaking(self):
        data = json.loads(format_json(sample(), only_breaking=True))
        self.assertEqual(len(data["changes"]), 2)
        self.assertEqual(data["summary"]["non_breaking"], 1)

    def test_unknown_format(self):
        with self.assertRaises(ValueError):
            format_result(sample(), "xml")


if __name__ == "__main__":
    unittest.main()
