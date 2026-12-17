import contextlib
import io
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from api_diff import __version__  # noqa: E402
from api_diff.cli import main  # noqa: E402

EXAMPLES = os.path.join(os.path.dirname(__file__), "..", "examples")
V1 = os.path.join(EXAMPLES, "openapi_v1.json")
V2 = os.path.join(EXAMPLES, "openapi_v2.json")
R1 = os.path.join(EXAMPLES, "response_v1.json")
R2 = os.path.join(EXAMPLES, "response_v2.json")


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(args))
    return code, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    def test_version(self):
        for flag in ("--version", "-V"):
            code, out, _ = run(flag)
            self.assertEqual(code, 0)
            self.assertIn(__version__, out)

    def test_no_command(self):
        code, _, err = run()
        self.assertEqual(code, 2)
        self.assertIn("usage", err)

    def test_unknown_option(self):
        code, _, _ = run("spec", V1, V2, "--bogus")
        self.assertEqual(code, 2)

    def test_missing_file(self):
        code, _, err = run("spec", "/nonexistent/a.json", V2)
        self.assertEqual(code, 2)
        self.assertIn("not found", err)

    def test_invalid_json(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            fh.write("{not json")
            name = fh.name
        try:
            code, _, err = run("response", name, R1)
            self.assertEqual(code, 2)
            self.assertIn("not valid JSON", err)
        finally:
            os.unlink(name)

    def test_not_a_spec(self):
        code, _, err = run("spec", R1, R2)
        self.assertEqual(code, 2)
        self.assertIn("OpenAPI", err)

    def test_formats(self):
        for fmt in ("text", "markdown", "json"):
            code, out, _ = run("spec", V1, V2, "--format", fmt)
            self.assertEqual(code, 0, fmt)
            self.assertTrue(out.strip())
            code, out, _ = run("response", R1, R2, "-f", fmt)
            self.assertEqual(code, 0, fmt)
        _, out, _ = run("spec", V1, V2, "--format", "json")
        data = json.loads(out)
        self.assertTrue(data["summary"]["has_breaking"])
        _, out, _ = run("spec", V1, V2, "--format", "markdown")
        self.assertIn("## Breaking changes", out)

    def test_fail_on_breaking_exit_codes(self):
        code, _, _ = run("spec", V1, V2, "--fail-on-breaking")
        self.assertEqual(code, 1)
        code, _, _ = run("spec", V1, V1, "--fail-on-breaking")
        self.assertEqual(code, 0)
        code, _, _ = run("response", R1, R2, "--fail-on-breaking")
        self.assertEqual(code, 1)
        code, _, _ = run("response", R2, R2, "--fail-on-breaking")
        self.assertEqual(code, 0)
        code, _, _ = run("spec", V1, V2)
        self.assertEqual(code, 0)

    def test_only_breaking(self):
        _, out, _ = run("spec", V1, V2, "--only-breaking")
        self.assertIn("BREAKING CHANGES", out)
        self.assertNotIn("NON-BREAKING CHANGES", out)
        _, out, _ = run("response", R1, R2, "--only-breaking", "--format", "json")
        data = json.loads(out)
        self.assertTrue(all(c["severity"] == "breaking" for c in data["changes"]))

    def test_no_color(self):
        _, out, _ = run("spec", V1, V2, "--no-color")
        self.assertNotIn("\033[", out)
        _, out, _ = run("spec", V1, V2)
        self.assertNotIn("\033[", out)  # stdout is not a TTY here

    def test_check_values(self):
        _, out, _ = run("response", R1, R2, "--check-values", "--format", "json")
        self.assertIn("response.value_changed", out)

    def test_invalid_header(self):
        code, _, err = run("response", R1, R2, "-H", "NoColon")
        self.assertEqual(code, 2)

    def test_examples_exist(self):
        for p in (V1, V2, R1, R2):
            self.assertTrue(os.path.isfile(p), p)


if __name__ == "__main__":
    unittest.main()
