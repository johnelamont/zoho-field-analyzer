"""
Alert Collector

Central registry for analysis findings that warrant follow-up.
New alert sources register by adding a check function that returns Alert objects.
"""
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional


class Severity(Enum):
    """Alert severity levels."""
    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


@dataclass
class Alert:
    """A single finding that warrants follow-up.

    Column mapping in the HTML report:
      Source    -> source
      Category  -> category
      Name      -> name
      Details   -> details
      Where Used-> where_used
      Severity  -> severity
    """
    source: str           # CRM, Flow, Creator, Books, Recruit, Widgets, etc.
    category: str         # Deprecated, Disconnected, Unreferenced, etc.
    name: str             # Specific object name (connection name, field name, ...)
    details: str          # Human-readable explanation of the finding
    where_used: str = ""  # Where it's referenced (workflow, function, module, etc.)
    severity: Severity = Severity.WARNING
    source_id: str = ""   # Optional machine-readable ID for cross-referencing


class AlertCollector:
    """Aggregates alerts from multiple sources."""

    def __init__(self):
        self._alerts: List[Alert] = []

    def add(self, alert: Alert):
        self._alerts.append(alert)

    def add_many(self, alerts: List[Alert]):
        self._alerts.extend(alerts)

    def all(self) -> List[Alert]:
        # Sort: critical first, then by source, category, name
        sev_order = {Severity.CRITICAL: 0, Severity.WARNING: 1, Severity.INFO: 2}
        return sorted(
            self._alerts,
            key=lambda a: (sev_order[a.severity], a.source, a.category, a.name)
        )

    def count(self) -> int:
        return len(self._alerts)

    def count_by_severity(self) -> dict:
        counts = {Severity.CRITICAL: 0, Severity.WARNING: 0, Severity.INFO: 0}
        for a in self._alerts:
            counts[a.severity] += 1
        return {k.value: v for k, v in counts.items()}

    def count_by_source(self) -> dict:
        counts = {}
        for a in self._alerts:
            counts[a.source] = counts.get(a.source, 0) + 1
        return counts
