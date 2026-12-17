# api-diff

[中文文档](README_ZH.md)

**Detect breaking changes between OpenAPI/Swagger specifications and JSON API responses.**

`api-diff` is a small command-line tool that compares two versions of an API and tells you what changed and whether the change is **breaking** for existing clients. It works with OpenAPI 3.0 / 3.1 and Swagger 2.0 JSON specs, and with JSON response snapshots or live HTTP endpoints.

- Pure Python 3.9+ standard library - **zero third-party runtime dependencies**
- Two subcommands: `spec` (API contracts) and `response` (actual payloads)
- Output as `text`, `markdown` or `json`
- `--fail-on-breaking` exits with code `1`, ideal for pull-request checks in CI

## Features

- Deleted endpoints / HTTP methods, added endpoints, deprecations
- Parameter changes (path, query, header, cookie), merging path-level and operation-level parameters
- Request body changes (OpenAPI 3.x `requestBody`, Swagger 2.0 `in: body` / `formData`)
- Response changes: status codes, media types, fields, types, nullability, enums, nested objects and array items
- Security / authentication tightening and relaxation
- Local `$ref` resolution (`#/components/...`, `#/definitions/...`, `#/parameters/...`, `#/responses/...`) with circular-reference protection, `allOf` flattening
- Response diffing of local JSON files or live `http(s)://` URLs (via `urllib`), including HTTP status comparison and custom headers

## Installation

```bash
pip install api-diff
```

Or from source:

```bash
git clone https://github.com/Mahoro-Kano/api-diff.git
cd api-diff
pip install .
```

Without installing:

```bash
PYTHONPATH=src python -m api_diff --version
```

## Usage

```text
api-diff [-h] [-V] {spec,response} ...

api-diff spec <old> <new> [options]
api-diff response <old> <new> [options]
```

### Compare two OpenAPI / Swagger specs

```bash
api-diff spec examples/openapi_v1.json examples/openapi_v2.json
api-diff spec old.json new.json --format markdown > api-changes.md
api-diff spec https://example.com/openapi-v1.json https://example.com/openapi-v2.json --fail-on-breaking
```

### Compare two JSON responses

```bash
# Local snapshots
api-diff response examples/response_v1.json examples/response_v2.json

# Live endpoints (e.g. production vs. staging)
api-diff response https://api.example.com/v1/users https://staging.example.com/v1/users \
  -H "Authorization: Bearer $TOKEN" --timeout 10 --fail-on-breaking

# Different headers per side, custom method, value-level diffs
api-diff response https://old.example.com/items https://new.example.com/items \
  --old-header "X-Api-Version: 1" --new-header "X-Api-Version: 2" --method GET --check-values
```

### Options

| Option | Description |
| --- | --- |
| `-f, --format {text,markdown,json}` | Output format (default: `text`) |
| `--fail-on-breaking` | Exit with status `1` if any breaking change is found |
| `--only-breaking` | Show only breaking changes |
| `--no-color` | Disable ANSI colors (also disabled when `NO_COLOR` is set or stdout is not a TTY) |
| `-V, --version` | Print version and exit |

`response`-only options:

| Option | Description |
| --- | --- |
| `-H, --header 'Key: Value'` | Header sent to both URLs (repeatable) |
| `--old-header 'Key: Value'` / `--new-header 'Key: Value'` | Header sent only to the old / new URL (repeatable) |
| `--method METHOD` | HTTP method for URL requests (default: `GET`) |
| `--timeout SECONDS` | HTTP timeout (default: `15`) |
| `--check-values` | Also report primitive value changes (as non-breaking) |

### Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Completed; no breaking changes, or `--fail-on-breaking` not set |
| `1` | Breaking changes found **and** `--fail-on-breaking` was set |
| `2` | CLI usage error, I/O error, invalid JSON/spec, or network error |

## Output examples

### text

```text
api-diff OpenAPI/Swagger spec comparison: examples/openapi_v1.json -> examples/openapi_v2.json

BREAKING CHANGES (28)
  x securitySchemes.apiKey  [security.scheme_changed]
      Security scheme 'apiKey' changed 'in' from 'header' to 'query'
  x /orders/{orderId}  [path.removed]
      Endpoint /orders/{orderId} was removed
  x GET /pets > query parameter 'cursor'  [parameter.added_required]
      New required query parameter 'cursor' was added
  ...

NON-BREAKING CHANGES (8)
  + /health  [path.added]
      Endpoint /health was added
  ...

Summary: 28 breaking, 8 non-breaking
```

### markdown

```markdown
# api-diff API response comparison: examples/response_v1.json -> examples/response_v2.json

**Breaking changes detected** - 5 breaking, 3 non-breaking

## Breaking changes (5)

| Location | Code | Description |
| --- | --- | --- |
| `$.items[].id` | `response.array_item_type_changed` | Array element type changed from integer to string |
| `$.items[].owner.email` | `response.field_removed` | Field 'email' was removed from array elements |
```

### json

```json
{
  "kind": "response",
  "old": "examples/response_v1.json",
  "new": "examples/response_v2.json",
  "summary": { "breaking": 5, "non_breaking": 3, "total": 8, "has_breaking": true },
  "changes": [
    {
      "severity": "breaking",
      "code": "response.array_item_type_changed",
      "location": "$.items[].id",
      "message": "Array element type changed from integer to string",
      "old": ["integer"],
      "new": ["string"]
    }
  ]
}
```

## Detection rules

### `spec`: OpenAPI / Swagger

| Area | Change | Severity |
| --- | --- | --- |
| Endpoints | Path removed | breaking |
| Endpoints | HTTP method removed from an existing path | breaking |
| Endpoints | Path or method added | non-breaking |
| Endpoints | Operation or parameter marked deprecated | non-breaking |
| Parameters | New required parameter added | breaking |
| Parameters | New optional parameter added | non-breaking |
| Parameters | Optional -> required | breaking |
| Parameters | Required -> optional | non-breaking |
| Parameters | Parameter removed | non-breaking |
| Parameters | Type changed incompatibly (`string` -> `integer`, `number` -> `integer`) | breaking |
| Parameters | Enum narrowed | breaking |
| Parameters | Constraint tightened (`minimum` up, `maximum` down, `minLength` up, `maxLength` down, `pattern` added/changed, ...) | breaking |
| Request body | Optional -> required, or new required body | breaking |
| Request body | Supported media type removed | breaking |
| Request body | New required field / optional field became required | breaking |
| Request body | New optional field | non-breaking |
| Request body | Field type changed incompatibly, enum narrowed, constraints tightened | breaking |
| Responses | Response status code removed | breaking |
| Responses | Response status code added | non-breaking |
| Responses | Response media type removed | breaking |
| Responses | Field removed (including nested objects and array `items`) | breaking |
| Responses | Field added | non-breaking |
| Responses | Field type changed | breaking |
| Responses | Field became nullable (3.0 `nullable`, 3.1 `type: [..., "null"]`, 2.0 `x-nullable`) | breaking |
| Responses | Field required -> optional | breaking |
| Responses | Enum values removed or added | breaking |
| Security | Anonymous access removed (authentication now required) | breaking |
| Security | Previously accepted security alternative removed | breaking |
| Security | New required OAuth2/OpenID scopes | breaking |
| Security | Scheme definition changed (`type`, `in`, `name`, `scheme`) or removed | breaking |
| Security | Requirement relaxed / anonymous allowed / new alternative added | non-breaking |

Notes: request-side `integer` -> `number` is treated as a widening (non-breaking). Security requirements are compared as sets of alternatives (OR), where each alternative may require several schemes (AND); `security: []` and `{}` alternatives mean anonymous access.

### `response`: JSON responses

| Change | Severity |
| --- | --- |
| HTTP status changed (URLs only), e.g. `200` -> `500`, `200` -> `404` | breaking |
| Field removed (including fields of objects inside arrays) | breaking |
| Field type changed (`true` is boolean, not integer) | breaking |
| Non-null value became `null` | breaking |
| Array element type changed | breaking |
| Field added | non-breaking |
| `null` replaced by a value | non-breaking |
| Primitive value changed (only with `--check-values`) | non-breaking |

## GitHub Actions PR check

Fail a pull request when the API contract introduces breaking changes:

```yaml
name: API compatibility

on:
  pull_request:
    paths: ["openapi.json"]

jobs:
  api-diff:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: Install api-diff
        run: pip install api-diff

      - name: Get base spec
        run: git show origin/${{ github.base_ref }}:openapi.json > /tmp/openapi-base.json

      - name: Check for breaking changes
        run: api-diff spec /tmp/openapi-base.json openapi.json --format markdown --fail-on-breaking >> "$GITHUB_STEP_SUMMARY"
```

## Python API

```python
import json
from api_diff import diff_specs, diff_responses

old = json.load(open("examples/openapi_v1.json"))
new = json.load(open("examples/openapi_v2.json"))
result = diff_specs(old, new)
print(result.has_breaking, len(result.breaking_changes))
```

## Limitations

- Input specs must be JSON (YAML specs should be converted to JSON first).
- Only local `$ref` pointers are resolved; external/remote references are left unresolved.
- Response comparison infers structure from the observed payload; fields absent from a particular snapshot cannot be checked.

## Development

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE) © 2026 api-diff contributors
