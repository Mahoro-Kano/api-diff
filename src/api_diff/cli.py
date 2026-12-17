"""Command line interface for api-diff."""

from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional, Sequence

from . import __version__
from .formatters import FORMATS, format_result
from .loader import LoadError, headers_to_dict, load_json
from .response_diff import diff_response_sources
from .spec_diff import diff_specs

EXIT_OK = 0
EXIT_BREAKING = 1
EXIT_ERROR = 2


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # type: ignore[override]
        self.print_usage(sys.stderr)
        self.exit(EXIT_ERROR, "%s: error: %s\n" % (self.prog, message))


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("old", help="old version (JSON file path or http(s) URL)")
    parser.add_argument("new", help="new version (JSON file path or http(s) URL)")
    parser.add_argument("-f", "--format", choices=FORMATS, default="text", help="output format (default: text)")
    parser.add_argument(
        "--fail-on-breaking",
        action="store_true",
        help="exit with status 1 if any breaking change is detected",
    )
    parser.add_argument("--only-breaking", action="store_true", help="show only breaking changes")
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="disable ANSI colors in text output (also disabled by NO_COLOR or non-TTY stdout)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="api-diff",
        description="Detect breaking changes between OpenAPI/Swagger specs or JSON API responses.",
    )
    parser.add_argument("-V", "--version", action="version", version="api-diff %s" % __version__)
    sub = parser.add_subparsers(dest="command", metavar="{spec,response}")

    spec = sub.add_parser("spec", help="compare two OpenAPI 3.x / Swagger 2.0 JSON specifications")
    _add_common_options(spec)

    resp = sub.add_parser("response", help="compare two JSON responses (files or live URLs)")
    _add_common_options(resp)
    resp.add_argument(
        "-H",
        "--header",
        action="append",
        default=[],
        metavar="'Key: Value'",
        help="HTTP header sent to both URLs (repeatable)",
    )
    resp.add_argument("--old-header", action="append", default=[], metavar="'Key: Value'",
                      help="HTTP header sent only to the old URL (repeatable)")
    resp.add_argument("--new-header", action="append", default=[], metavar="'Key: Value'",
                      help="HTTP header sent only to the new URL (repeatable)")
    resp.add_argument("--method", default="GET", help="HTTP method used for URL requests (default: GET)")
    resp.add_argument("--timeout", type=float, default=15.0, help="HTTP timeout in seconds (default: 15)")
    resp.add_argument(
        "--check-values",
        action="store_true",
        help="also report primitive value changes (as non-breaking)",
    )
    return parser


def _use_color(args: argparse.Namespace, stream) -> bool:
    if args.format != "text" or args.no_color:
        return False
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("TERM") == "dumb":
        return False
    try:
        return bool(stream.isatty())
    except Exception:  # pragma: no cover
        return False


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else (EXIT_OK if code is None else EXIT_ERROR)

    if not args.command:
        parser.print_help(sys.stderr)
        return EXIT_ERROR

    try:
        if args.command == "spec":
            old = load_json(args.old)
            new = load_json(args.new)
            result = diff_specs(old, new, args.old, args.new)
        else:
            result = diff_response_sources(
                args.old,
                args.new,
                headers=headers_to_dict(args.header),
                old_headers=headers_to_dict(args.old_header),
                new_headers=headers_to_dict(args.new_header),
                method=args.method,
                timeout=args.timeout,
                check_values=args.check_values,
            )
    except LoadError as exc:
        sys.stderr.write("api-diff: error: %s\n" % exc)
        return EXIT_ERROR
    except RecursionError:
        sys.stderr.write("api-diff: error: input is too deeply nested\n")
        return EXIT_ERROR

    output = format_result(
        result,
        fmt=args.format,
        color=_use_color(args, sys.stdout),
        only_breaking=args.only_breaking,
    )
    try:
        sys.stdout.write(output)
    except BrokenPipeError:  # pragma: no cover
        return EXIT_OK

    if args.fail_on_breaking and result.has_breaking:
        return EXIT_BREAKING
    return EXIT_OK


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
