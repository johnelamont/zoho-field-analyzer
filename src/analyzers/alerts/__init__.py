"""
Alerts Framework

Collects and reports issues found during analysis that warrant consultant
or client follow-up. Each alert source is a standalone module that
produces Alert objects; the AlertCollector aggregates them and the
HTML builder renders the consolidated report.
"""
from .collector import Alert, AlertCollector, Severity

__all__ = ['Alert', 'AlertCollector', 'Severity']
