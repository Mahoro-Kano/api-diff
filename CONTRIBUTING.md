# Contributing to api-diff

Thanks for your interest in contributing! Bug reports, feature requests and pull requests are welcome.

## Development setup

`api-diff` uses **only the Python standard library** (Python 3.9+). No third-party runtime dependencies are allowed.

```bash
git clone https://github.com/Mahoro-Kano/api-diff.git
cd api-diff
python -m venv .venv
source .venv/bin/activate
PYTHONPATH=src python -m api_diff --version
```

## Running tests

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

Try the CLI against the bundled examples:

```bash
PYTHONPATH=src python -m api_diff spec examples/openapi_v1.json examples/openapi_v2.json
PYTHONPATH=src python -m api_diff response examples/response_v1.json examples/response_v2.json
```

## Guidelines

- Keep compatibility with Python 3.9 (use `from __future__ import annotations` for modern type hints; avoid `match`).
- Do not add third-party runtime dependencies.
- Add unit tests for every new detection rule or bug fix.
- Give each change a stable, descriptive `code` (e.g. `parameter.added_required`) and classify it as `breaking` or `non-breaking`.
- Update `README.md`, `README_ZH.md` and `CHANGELOG.md` when behaviour changes.
- Keep code style consistent with the existing code (PEP 8).

## Pull requests

1. Fork the repository and create a feature branch.
2. Make your changes and ensure all tests pass on Python 3.9+.
3. Open a pull request describing the change and its motivation.

## Reporting bugs

Please include the api-diff version (`api-diff --version`), Python version, the command you ran, and minimal input files that reproduce the issue.
