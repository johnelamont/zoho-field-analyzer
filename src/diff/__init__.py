"""
Extraction Diff Framework

Compares two snapshots (or a snapshot vs current) of a client's raw extraction
and produces HTML / Markdown / CSV reports of what changed.
"""
from .engine import compute_diff, FileDiff, DiffSummary

__all__ = ['compute_diff', 'FileDiff', 'DiffSummary']
