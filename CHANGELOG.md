# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-17

### Added

- `api-diff spec <old> <new>`: compare two OpenAPI 3.0 / 3.1 or Swagger 2.0 JSON specifications.
  - Local `$ref` resolution (`#/components/...`, `#/definitions/...`, `#/parameters/...`, `#/responses/...`) with cycle protection, and `allOf` flattening.
  - Detection of endpoint, method, parameter, request body, response and security (authentication) changes.
- `api-diff response <old> <new>`: compare two JSON response snapshots (files) or live HTTP(S) endpoints.
  - Recursive comparison of objects, arrays and primitives; HTTP status code comparison for URLs.
  - `-H/--header`, `--old-header`, `--new-header`, `--method`, `--timeout`, `--check-values`.
- Output formats: `text`, `markdown`, `json` (`--format`).
- `--fail-on-breaking` (exit code 1), `--only-breaking`, `--no-color` (also honours `NO_COLOR`).
- Zero third-party runtime dependencies; Python 3.9+.
