"""
Diff Engine

File-level comparison between two extraction trees. Volatile fields
(timestamps, last_modified, etc.) are normalized away before comparison
so they don't pollute the report.

Modifications are classified by the set of JSON keys that actually changed.
A file whose only changed key is one of AUDIT_ONLY_KEYS is reported as an
'audit-only' change (excluded from the HTML viewer, captured in audit.csv).
"""
import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional, Set, Any

logger = logging.getLogger(__name__)


# Volatile JSON keys that change every extraction even when nothing functional
# changed. Stripped before comparing JSON files so we don't get noise.
VOLATILE_KEYS = {
    'modified_time', 'modifiedTime', 'last_modified_time',
    'last_accessed_time', 'lastModified', 'modification_date_time',
    'modification_date', 'modification_date_millis',
    'extracted_at', 'last_extracted',
    'next_execution_time', 'last_execution_time', 'last_executed_time',
    'last_run_time',
    # ref-id-style headers that change every page load
    'x-crm-ref-id',
}

# Keys that ARE meaningful (audit trail) but whose changes alone shouldn't
# show up in the visual diff report. They're captured in a separate audit
# CSV instead.
AUDIT_ONLY_KEYS = {
    'modified_by', 'last_modified_by', 'last_run_by',
}

# File patterns to skip entirely (extraction logs, indexes regenerated each run)
SKIP_FILES = {
    '_index.json', 'extraction_log.json', 'failed_log.json',
}

# Header lines we add to extracted .txt function files. Stripped before
# hashing so re-extracting (with a fresh `// Extracted:` timestamp) doesn't
# falsely flag the function as modified.
EXTRACTION_HEADER_PREFIXES = (
    '// Display_Name:',
    '// ID:',
    '// Extracted:',
    '// ==',
)


class ChangeType(Enum):
    ADDED = 'added'
    REMOVED = 'removed'
    MODIFIED = 'modified'
    UNCHANGED = 'unchanged'
    AUDIT_ONLY = 'audit_only'   # only audit-trail keys changed


@dataclass
class AuditChange:
    """A single audit-trail change between two extractions."""
    path: str
    category: str
    key: str
    old_value: str
    new_value: str


@dataclass
class FileDiff:
    """A single file-level change."""
    path: str
    change_type: ChangeType
    category: str = ''
    changed_keys: Set[str] = field(default_factory=set)


@dataclass
class DiffSummary:
    """Aggregate diff result for one app."""
    client: str = ''
    app: str = ''
    from_label: str = ''
    to_label: str = ''
    from_path: str = ''
    to_path: str = ''
    diffs: List[FileDiff] = field(default_factory=list)
    audit_changes: List[AuditChange] = field(default_factory=list)

    def added(self) -> List[FileDiff]:
        return [d for d in self.diffs if d.change_type is ChangeType.ADDED]

    def removed(self) -> List[FileDiff]:
        return [d for d in self.diffs if d.change_type is ChangeType.REMOVED]

    def modified(self) -> List[FileDiff]:
        # Visible modifications only — audit-only changes are excluded
        return [d for d in self.diffs if d.change_type is ChangeType.MODIFIED]

    def by_category(self) -> Dict[str, List[FileDiff]]:
        out: Dict[str, List[FileDiff]] = {}
        for d in self.diffs:
            out.setdefault(d.category or 'other', []).append(d)
        return out


def _is_skipped(rel_path: Path) -> bool:
    return rel_path.name in SKIP_FILES


def _category_of(rel_path: Path) -> str:
    parts = rel_path.parts
    return parts[0] if parts else 'other'


def _strip_volatile(obj):
    """Recursively remove volatile keys from a JSON structure."""
    if isinstance(obj, dict):
        return {k: _strip_volatile(v) for k, v in obj.items() if k not in VOLATILE_KEYS}
    if isinstance(obj, list):
        return [_strip_volatile(item) for item in obj]
    return obj


def _strip_extraction_header(text: str) -> str:
    """Remove the `// Display_Name:` / `// ID:` / `// Extracted:` / `// ===`
    header lines we prepend to extracted function files."""
    lines = text.split('\n')
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line:
            i += 1
            continue
        if any(line.startswith(p) for p in EXTRACTION_HEADER_PREFIXES):
            i += 1
            continue
        break
    return '\n'.join(lines[i:])


def _normalized_bytes(file_path: Path) -> bytes:
    """Return canonical bytes for hashing.

    JSON: parsed, volatile keys stripped, dumped sorted.
    .txt: extraction header stripped.
    Other: raw bytes.
    """
    if file_path.suffix.lower() == '.json':
        try:
            data = json.loads(file_path.read_text(encoding='utf-8'))
            stripped = _strip_volatile(data)
            return json.dumps(stripped, sort_keys=True, separators=(',', ':')).encode('utf-8')
        except (json.JSONDecodeError, UnicodeDecodeError):
            return file_path.read_bytes()
    if file_path.suffix.lower() == '.txt':
        try:
            text = file_path.read_text(encoding='utf-8')
            return _strip_extraction_header(text).encode('utf-8')
        except UnicodeDecodeError:
            return file_path.read_bytes()
    return file_path.read_bytes()


def _hash_file(file_path: Path) -> str:
    return hashlib.sha256(_normalized_bytes(file_path)).hexdigest()


def _walk_files(root: Path) -> Dict[str, Path]:
    """Return {relative_path_str -> absolute path} for all files under root."""
    out: Dict[str, Path] = {}
    if not root.exists():
        return out
    for f in root.rglob('*'):
        if not f.is_file():
            continue
        rel = f.relative_to(root)
        if _is_skipped(rel):
            continue
        out[str(rel).replace('\\', '/')] = f
    return out


def _load_json_safely(path: Path) -> Optional[Any]:
    if path.suffix.lower() != '.json':
        return None
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None


def _classify_top_level_changes(old_obj: Any, new_obj: Any) -> Set[str]:
    """Return the set of top-level keys that differ between two JSON values
    (after volatile stripping). Returns the special key '*' for non-dict roots
    or when whole-tree differences can't be summarized to a key set."""
    # Walk both trees stripping volatile keys
    old_clean = _strip_volatile(old_obj)
    new_clean = _strip_volatile(new_obj)

    if not isinstance(old_clean, dict) or not isinstance(new_clean, dict):
        return {'*'}

    changed: Set[str] = set()
    keys = set(old_clean.keys()) | set(new_clean.keys())
    for k in keys:
        if old_clean.get(k) != new_clean.get(k):
            changed.add(k)
    return changed


def _stringify_audit_value(v: Any) -> str:
    """Render an audit value compactly for the CSV."""
    if isinstance(v, dict):
        # e.g. {"name": "Kasie Patterson", "id": "..."} -> "Kasie Patterson"
        if 'name' in v:
            return str(v['name'])
        return json.dumps(v, sort_keys=True, separators=(',', ':'))
    if v is None:
        return ''
    return str(v)


def _collect_audit_changes(rel_path: str, category: str,
                           old_obj: Any, new_obj: Any) -> List[AuditChange]:
    """Pull out the actual old/new values for any AUDIT_ONLY_KEYS that differ."""
    out: List[AuditChange] = []
    if not isinstance(old_obj, dict) or not isinstance(new_obj, dict):
        return out
    for k in AUDIT_ONLY_KEYS:
        if k in old_obj or k in new_obj:
            ov = old_obj.get(k)
            nv = new_obj.get(k)
            if ov != nv:
                out.append(AuditChange(
                    path=rel_path,
                    category=category,
                    key=k,
                    old_value=_stringify_audit_value(ov),
                    new_value=_stringify_audit_value(nv),
                ))
    return out


def compute_diff(from_root: Path, to_root: Path,
                 client: str = '', app: str = '',
                 from_label: str = '', to_label: str = '') -> DiffSummary:
    """Compare two extraction directory trees."""
    summary = DiffSummary(
        client=client,
        app=app,
        from_label=from_label,
        to_label=to_label,
        from_path=str(from_root),
        to_path=str(to_root),
    )

    from_files = _walk_files(from_root)
    to_files = _walk_files(to_root)

    from_keys: Set[str] = set(from_files)
    to_keys: Set[str] = set(to_files)

    # ADDED
    for key in sorted(to_keys - from_keys):
        summary.diffs.append(FileDiff(
            path=key,
            change_type=ChangeType.ADDED,
            category=_category_of(Path(key)),
        ))

    # REMOVED
    for key in sorted(from_keys - to_keys):
        summary.diffs.append(FileDiff(
            path=key,
            change_type=ChangeType.REMOVED,
            category=_category_of(Path(key)),
        ))

    # MODIFIED — split into MODIFIED vs AUDIT_ONLY based on which keys changed
    for key in sorted(from_keys & to_keys):
        f_from = from_files[key]
        f_to = to_files[key]
        if _hash_file(f_from) == _hash_file(f_to):
            # Even if the canonical hash matches, audit keys may have changed
            # (they're inside AUDIT_ONLY_KEYS, not VOLATILE_KEYS — so they're
            # NOT stripped). Re-check via the raw JSON.
            audit_only = _audit_changes_only(f_from, f_to, key, _category_of(Path(key)))
            if audit_only:
                summary.audit_changes.extend(audit_only)
            continue

        # Hash differs — figure out what kind of change this is
        cat = _category_of(Path(key))
        old_obj = _load_json_safely(f_from)
        new_obj = _load_json_safely(f_to)

        if old_obj is None or new_obj is None:
            # Non-JSON or unparseable — generic modified
            summary.diffs.append(FileDiff(
                path=key,
                change_type=ChangeType.MODIFIED,
                category=cat,
            ))
            continue

        changed_keys = _classify_top_level_changes(old_obj, new_obj)

        # Always record audit changes if any are present
        summary.audit_changes.extend(
            _collect_audit_changes(key, cat, old_obj, new_obj)
        )

        # If every changed key is an audit-only key, classify as AUDIT_ONLY
        # (gets excluded from the HTML viewer)
        if changed_keys and changed_keys.issubset(AUDIT_ONLY_KEYS):
            summary.diffs.append(FileDiff(
                path=key,
                change_type=ChangeType.AUDIT_ONLY,
                category=cat,
                changed_keys=changed_keys,
            ))
        else:
            # Real change — show it
            summary.diffs.append(FileDiff(
                path=key,
                change_type=ChangeType.MODIFIED,
                category=cat,
                changed_keys=changed_keys,
            ))

    audit_only_count = sum(1 for d in summary.diffs if d.change_type is ChangeType.AUDIT_ONLY)
    logger.info(f"Diff complete: {len(summary.added())} added, "
                f"{len(summary.removed())} removed, "
                f"{len(summary.modified())} modified, "
                f"{audit_only_count} audit-only, "
                f"{len(summary.audit_changes)} audit row(s)")
    return summary


def _audit_changes_only(f_from: Path, f_to: Path, rel_path: str, category: str) -> List[AuditChange]:
    """Files whose canonical hash matched but where audit keys still differ."""
    old_obj = _load_json_safely(f_from)
    new_obj = _load_json_safely(f_to)
    if old_obj is None or new_obj is None:
        return []
    return _collect_audit_changes(rel_path, category, old_obj, new_obj)
