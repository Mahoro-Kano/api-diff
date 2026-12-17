"""api-diff: detect breaking changes between OpenAPI/Swagger specs and JSON API responses.

Pure Python standard library, zero third-party runtime dependencies.
"""

from __future__ import annotations

__version__ = "0.1.0"

from .models import Change, DiffResult, Severity  # noqa: E402
from .spec_diff import diff_specs  # noqa: E402
from .response_diff import diff_responses  # noqa: E402

__all__ = [
    "__version__",
    "Change",
    "DiffResult",
    "Severity",
    "diff_specs",
    "diff_responses",
]
