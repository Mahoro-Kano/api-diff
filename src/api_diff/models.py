"""Data models shared by the diff engines, formatters and CLI."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class Severity(str, Enum):
    """Severity of a detected change."""

    BREAKING = "breaking"
    NON_BREAKING = "non-breaking"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


_UNSET = object()


@dataclass
class Change:
    """A single detected change between the old and the new API."""

    severity: Severity
    code: str
    location: str
    message: str
    old: Any = _UNSET
    new: Any = _UNSET

    @property
    def is_breaking(self) -> bool:
        return self.severity == Severity.BREAKING

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "severity": self.severity.value,
            "code": self.code,
            "location": self.location,
            "message": self.message,
        }
        if self.old is not _UNSET:
            data["old"] = self.old
        if self.new is not _UNSET:
            data["new"] = self.new
        return data


@dataclass
class DiffResult:
    """The outcome of comparing two specs or two responses."""

    kind: str  # "spec" or "response"
    old_source: str
    new_source: str
    changes: List[Change] = field(default_factory=list)
    meta: Dict[str, Any] = field(default_factory=dict)

    def add(
        self,
        severity: Severity,
        code: str,
        location: str,
        message: str,
        old: Any = _UNSET,
        new: Any = _UNSET,
    ) -> Change:
        change = Change(severity, code, location, message, old, new)
        self.changes.append(change)
        return change

    def breaking(self, code: str, location: str, message: str, old: Any = _UNSET, new: Any = _UNSET) -> Change:
        return self.add(Severity.BREAKING, code, location, message, old, new)

    def non_breaking(self, code: str, location: str, message: str, old: Any = _UNSET, new: Any = _UNSET) -> Change:
        return self.add(Severity.NON_BREAKING, code, location, message, old, new)

    @property
    def breaking_changes(self) -> List[Change]:
        return [c for c in self.changes if c.severity == Severity.BREAKING]

    @property
    def non_breaking_changes(self) -> List[Change]:
        return [c for c in self.changes if c.severity == Severity.NON_BREAKING]

    @property
    def has_breaking(self) -> bool:
        return any(c.severity == Severity.BREAKING for c in self.changes)

    def sorted_changes(self) -> List[Change]:
        """Breaking changes first, keeping original (stable) order inside each group."""
        return self.breaking_changes + self.non_breaking_changes

    def codes(self, severity: Optional[Severity] = None) -> List[str]:
        return [c.code for c in self.changes if severity is None or c.severity == severity]

    def to_dict(self, only_breaking: bool = False) -> Dict[str, Any]:
        changes = self.breaking_changes if only_breaking else self.sorted_changes()
        data: Dict[str, Any] = {
            "kind": self.kind,
            "old": self.old_source,
            "new": self.new_source,
            "summary": {
                "breaking": len(self.breaking_changes),
                "non_breaking": len(self.non_breaking_changes),
                "total": len(self.changes),
                "has_breaking": self.has_breaking,
            },
            "changes": [c.to_dict() for c in changes],
        }
        if self.meta:
            data["meta"] = self.meta
        return data
