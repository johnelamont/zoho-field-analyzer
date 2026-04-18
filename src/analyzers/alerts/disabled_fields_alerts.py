"""
Disabled-field alert checks.

Scans the per-field Markdown files in <client>/output/fields/ and flags
any field where Status == disabled but the field is still referenced
by a workflow, function, blueprint, widget, or Creator app.

One alert row per reference (where_used), so a field with 3 references
produces 3 alerts.
"""
import logging
import re
from pathlib import Path
from typing import List

from .collector import Alert, Severity

logger = logging.getLogger(__name__)


def check_disabled_fields(output_dir: Path) -> List[Alert]:
    """Scan per-field MD files for disabled fields that are still used.

    Args:
        output_dir: Path to data/<client>/output/ (contains fields/ subdir)

    Returns:
        List of Alert objects — one per reference on a disabled field.
    """
    fields_dir = output_dir / 'fields'
    if not fields_dir.exists():
        logger.info(f"No fields directory at {fields_dir} — skipping disabled-field check")
        return []

    md_files = sorted(fields_dir.glob('*.md'))
    alerts = []

    for md in md_files:
        try:
            content = md.read_text(encoding='utf-8')
        except Exception as e:
            logger.warning(f"Could not read {md}: {e}")
            continue

        # Only care about disabled fields
        if not re.search(r'^\*\*Status:\*\*\s*disabled', content, re.MULTILINE):
            continue

        # Extract module.field from the H1 header: "# Module.Field_Name"
        header_match = re.search(r'^#\s+([A-Za-z_][A-Za-z_0-9]*\.[A-Za-z_][A-Za-z_0-9]*)',
                                 content, re.MULTILINE)
        if not header_match:
            continue
        field_name = header_match.group(1)

        # Extract every usage reference
        references = _extract_references(content)
        if not references:
            continue

        for ref in references:
            alerts.append(Alert(
                source='CRM',
                category='Disabled Field',
                name=field_name,
                details='',
                where_used=ref,
                severity=Severity.WARNING,
                source_id=md.stem,
            ))

    return alerts


def _extract_references(content: str) -> List[str]:
    """Extract all 'where used' references from a field MD file.

    Each reference in the MD looks like:
      - **Function: Name** [crm] (line 12)
        - Code: `...`
      - **Workflow: Name** > Something
        - Details

    We return a string per bullet that starts with ** (the source header),
    keeping the code/context line when present.
    """
    references = []

    lines = content.split('\n')
    in_usage_section = False
    current_ref = None

    for line in lines:
        # Section boundary
        if line.startswith('## Read By') or line.startswith('## Written By') \
                or line.startswith('## Evaluated By'):
            in_usage_section = True
            if current_ref:
                references.append(current_ref)
                current_ref = None
            continue

        if line.startswith('## ') and in_usage_section:
            # End of usage sections
            in_usage_section = False
            if current_ref:
                references.append(current_ref)
                current_ref = None
            continue

        if not in_usage_section:
            continue

        # A new bullet with a bolded source header
        # e.g. "- **Function: Name** [crm] (line 12)"
        m = re.match(r'^\s*-\s+\*\*([^*]+)\*\*(.*)$', line)
        if m:
            if current_ref:
                references.append(current_ref)
            source = m.group(1).strip()
            suffix = m.group(2).strip()
            current_ref = source
            if suffix:
                current_ref = f"{source} {suffix}"
            continue

        # Continuation lines: "  - Code: `...`" or "  - Line: 12"
        cont = re.match(r'^\s+-\s+(Code|Line|Details|Criteria|Condition):\s+(.+)$', line)
        if cont and current_ref:
            # Only append concise context (first code line or line number)
            key = cont.group(1)
            val = cont.group(2).strip()
            # Strip markdown backticks
            val = val.strip('`')
            if key == 'Code':
                current_ref = f"{current_ref} — {val[:100]}"
            elif key == 'Line':
                # Line often already appears in suffix — don't duplicate
                if 'line' not in current_ref.lower():
                    current_ref = f"{current_ref} (line {val})"

    if current_ref:
        references.append(current_ref)

    return references
