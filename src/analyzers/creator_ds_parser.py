"""
Creator .ds File Parser

Parses Zoho Creator .ds (data source) export files to extract:
  - Application metadata
  - Forms (modules) and their fields with properties
  - Reports and their field references
  - Workflows and their Deluge code
  - Standalone functions and their Deluge code
  - Field usage tracking across all contexts
"""
import re
import logging
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class CreatorField:
    """A field within a Creator form."""
    api_name: str
    display_name: str
    field_type: str
    required: bool = False
    unique: bool = False
    visibility: bool = True
    values: List[str] = field(default_factory=list)  # picklist values
    formula: str = ""
    max_char: int = 0
    form_name: str = ""  # which form this belongs to

    # Usage tracking
    read_by: List[Dict] = field(default_factory=list)
    written_by: List[Dict] = field(default_factory=list)
    evaluated_by: List[Dict] = field(default_factory=list)


@dataclass
class CreatorForm:
    """A form (module) in a Creator application."""
    api_name: str
    display_name: str
    fields: Dict[str, CreatorField] = field(default_factory=dict)
    success_message: str = ""


@dataclass
class CreatorReport:
    """A report in a Creator application."""
    api_name: str
    display_name: str
    report_type: str  # list, calendar, etc.
    source_form: str = ""
    columns: List[str] = field(default_factory=list)
    filter_criteria: str = ""
    is_default: bool = False


@dataclass
class CreatorWorkflow:
    """A workflow in a Creator application."""
    api_name: str
    display_name: str
    workflow_type: str  # form, schedule
    target_form: str = ""
    event: str = ""
    code: str = ""


@dataclass
class CreatorFunction:
    """A standalone function in a Creator application."""
    name: str
    return_type: str
    parameters: str = ""
    code: str = ""


@dataclass
class CreatorApp:
    """Complete parsed Creator application."""
    name: str
    date_format: str = ""
    time_zone: str = ""
    forms: Dict[str, CreatorForm] = field(default_factory=dict)
    reports: List[CreatorReport] = field(default_factory=list)
    workflows: List[CreatorWorkflow] = field(default_factory=list)
    functions: List[CreatorFunction] = field(default_factory=list)


def parse_ds_file(filepath: Path) -> CreatorApp:
    """Parse a .ds file into a CreatorApp structure."""
    content = filepath.read_text(encoding='utf-8', errors='replace')
    lines = content.split('\n')

    logger.info(f"Parsing {filepath.name} ({len(lines)} lines)")

    # Extract application name
    app_match = re.search(r'application\s+"([^"]+)"', content)
    app_name = app_match.group(1) if app_match else filepath.stem

    app = CreatorApp(name=app_name)

    # Extract date format and timezone
    fmt_match = re.search(r'date format\s*=\s*"([^"]+)"', content)
    if fmt_match:
        app.date_format = fmt_match.group(1)
    tz_match = re.search(r'time zone\s*=\s*"([^"]+)"', content)
    if tz_match:
        app.time_zone = tz_match.group(1)

    # Parse forms
    app.forms = _parse_forms(content)
    logger.info(f"  Parsed {len(app.forms)} forms")

    # Parse reports
    app.reports = _parse_reports(content)
    logger.info(f"  Parsed {len(app.reports)} reports")

    # Parse workflows
    app.workflows = _parse_workflows(content)
    logger.info(f"  Parsed {len(app.workflows)} workflows")

    # Parse standalone functions
    app.functions = _parse_functions(content)
    logger.info(f"  Parsed {len(app.functions)} standalone functions")

    # Track field usage
    _track_usage(app, content)

    return app


def _parse_forms(content: str) -> Dict[str, CreatorForm]:
    """Parse all form definitions with their fields."""
    forms = {}

    # Find the forms block
    forms_match = re.search(r'^\s*forms\s*$', content, re.MULTILINE)
    if not forms_match:
        return forms

    # Find form declarations within the forms block
    # Pattern: form <API_Name> at proper indent
    form_pattern = re.compile(r'^\t\tform\s+([A-Za-z_][A-Za-z_0-9]*)\s*$', re.MULTILINE)

    form_starts = list(form_pattern.finditer(content))

    for i, m in enumerate(form_starts):
        form_name = m.group(1)

        # Determine the end of this form block
        form_start = m.start()
        if i + 1 < len(form_starts):
            form_end = form_starts[i + 1].start()
        else:
            # End at the next top-level section (reports, pages, functions, workflow)
            next_section = re.search(
                r'^\s*(?:reports|pages|functions|workflow)\s*$',
                content[form_start + 100:], re.MULTILINE
            )
            form_end = (form_start + 100 + next_section.start()) if next_section else len(content)

        form_content = content[form_start:form_end]

        # Get display name
        title_match = re.search(r'displayname\s*=\s*"([^"]*)"', form_content)
        display_name = title_match.group(1) if title_match else form_name

        form = CreatorForm(api_name=form_name, display_name=display_name)

        # Extract success message
        success_match = re.search(r'success message\s*=\s*"([^"]*)"', form_content)
        if success_match:
            form.success_message = success_match.group(1)

        # Parse fields
        form.fields = _parse_form_fields(form_content, form_name)

        forms[form_name] = form
        logger.info(f"    Form: {form_name} ({display_name}) - {len(form.fields)} fields")

    return forms


def _parse_form_fields(form_content: str, form_name: str) -> Dict[str, CreatorField]:
    """Parse field definitions within a form."""
    fields = {}

    # Field pattern: [must have] [unique] <FieldName> followed by ( properties )
    # Fields start at the beginning of a line (with tab indentation)
    field_pattern = re.compile(
        r'^(\t\t\t)(must have unique|must have)?\s*([A-Za-z_][A-Za-z_0-9]*)\s*$',
        re.MULTILINE
    )

    for m in field_pattern.finditer(form_content):
        modifiers = m.group(2) or ''
        field_name = m.group(3)

        # Find the property block that follows: ( ... )
        after = form_content[m.end():]
        prop_match = re.match(r'\s*\(', after)
        if not prop_match:
            continue

        # Extract the property block by counting parens
        prop_start = m.end() + prop_match.start()
        prop_block = _extract_paren_block(form_content, prop_start)
        if not prop_block:
            continue

        # Parse properties
        field_type = _get_prop(prop_block, 'type')
        if not field_type:
            continue

        # Skip sections (they're not data fields)
        if field_type == 'section':
            continue

        display_name = _get_prop(prop_block, 'displayname') or field_name
        visibility_str = _get_prop(prop_block, 'visibility')
        visibility = visibility_str != 'false' if visibility_str else True

        # Picklist values
        values = []
        values_match = re.search(r'values\s*=\s*\{([^}]+)\}', prop_block)
        if values_match:
            values = [v.strip().strip('"') for v in values_match.group(1).split(',')]

        # Formula
        formula = _get_prop(prop_block, 'value') or ''

        # Max char
        maxchar_str = _get_prop(prop_block, 'maxchar')
        maxchar = int(maxchar_str) if maxchar_str and maxchar_str.isdigit() else 0

        fld = CreatorField(
            api_name=field_name,
            display_name=display_name,
            field_type=field_type,
            required='must have' in modifiers,
            unique='unique' in modifiers,
            visibility=visibility,
            values=values,
            formula=formula,
            max_char=maxchar,
            form_name=form_name,
        )
        fields[field_name] = fld

    return fields


def _parse_reports(content: str) -> List[CreatorReport]:
    """Parse report definitions."""
    reports = []

    # Pattern: [default] <type> <API_Name> { ... }
    report_pattern = re.compile(
        r'^\t\t(default\s+)?(\w+)\s+([A-Za-z_][A-Za-z_0-9]*)\s*\{',
        re.MULTILINE
    )

    for m in report_pattern.finditer(content):
        is_default = bool(m.group(1))
        report_type = m.group(2)
        api_name = m.group(3)

        # Only match actual report types
        if report_type not in ('list', 'calendar', 'chart', 'pivot', 'summary', 'kanban', 'timeline'):
            continue

        # Extract the report block
        block_start = m.start()
        block = _extract_brace_block(content, m.end() - 1)
        if not block:
            continue

        display_match = re.search(r'displayName\s*=\s*"([^"]*)"', block)
        display_name = display_match.group(1) if display_match else api_name

        # Source form
        source_match = re.search(r'show all rows from\s+(\w+)', block)
        source_form = source_match.group(1) if source_match else ""

        # Filter criteria
        filter_match = re.search(r'\[([^\]]+)\]', block)
        filter_criteria = filter_match.group(1) if filter_match else ""

        # Column fields (listed in parentheses after source)
        columns = []
        col_section = re.search(r'show all rows from.*?\(\s*(.*?)\s*\)', block, re.DOTALL)
        if col_section:
            for col_m in re.finditer(r'^\s+([A-Za-z_][A-Za-z_0-9]*)', col_section.group(1), re.MULTILINE):
                columns.append(col_m.group(1))

        reports.append(CreatorReport(
            api_name=api_name,
            display_name=display_name,
            report_type=report_type,
            source_form=source_form,
            columns=columns,
            filter_criteria=filter_criteria,
            is_default=is_default,
        ))

    return reports


def _parse_workflows(content: str) -> List[CreatorWorkflow]:
    """Parse workflow definitions."""
    workflows = []

    # Find workflow section
    wf_section = re.search(r'^\t\tworkflow\s*$', content, re.MULTILINE)
    if not wf_section:
        return workflows

    wf_content = content[wf_section.start():]

    # Find workflow declarations: <Name> as "<Display>"
    wf_pattern = re.compile(
        r'^\t\t\t([A-Za-z_][A-Za-z_0-9]*)\s+as\s+"([^"]*)"',
        re.MULTILINE
    )

    wf_starts = list(wf_pattern.finditer(wf_content))

    for i, m in enumerate(wf_starts):
        api_name = m.group(1)
        display_name = m.group(2)

        # Get the workflow block
        start = m.start()
        if i + 1 < len(wf_starts):
            end = wf_starts[i + 1].start()
        else:
            end = len(wf_content)

        wf_block = wf_content[start:end]

        # Type
        type_match = re.search(r'type\s*=\s*(\w+)', wf_block)
        wf_type = type_match.group(1).strip() if type_match else "unknown"

        # Target form
        form_match = re.search(r'form\s*=\s*(\w+)', wf_block)
        target_form = form_match.group(1) if form_match else ""

        # Event
        event_match = re.search(r'record event\s*=\s*(.*?)$', wf_block, re.MULTILINE)
        event = event_match.group(1).strip() if event_match else ""

        # Extract Deluge code
        code = _extract_deluge_code(wf_block)

        workflows.append(CreatorWorkflow(
            api_name=api_name,
            display_name=display_name,
            workflow_type=wf_type,
            target_form=target_form,
            event=event,
            code=code,
        ))

    return workflows


def _parse_functions(content: str) -> List[CreatorFunction]:
    """Parse standalone function definitions."""
    functions = []

    # Find functions section with Deluge subsection
    # Pattern: void/string/list/etc FuncName(params) { code }
    func_pattern = re.compile(
        r'^\s+(void|string|list|map|int|bool|float)\s+'
        r'([A-Za-z_][A-Za-z_0-9]*)\s*\(([^)]*)\)',
        re.MULTILINE
    )

    for m in func_pattern.finditer(content):
        return_type = m.group(1)
        name = m.group(2)
        params = m.group(3).strip()

        # Extract the function body
        after = content[m.end():]
        brace_match = re.search(r'\s*\{', after)
        if brace_match:
            body_start = m.end() + brace_match.start()
            body = _extract_brace_block(content, body_start)
            code = body[1:-1].strip() if body else ""
        else:
            code = ""

        functions.append(CreatorFunction(
            name=name,
            return_type=return_type,
            parameters=params,
            code=code,
        ))

    return functions


def _track_usage(app: CreatorApp, content: str):
    """Track field usage across workflows, functions, and reports."""

    # Track usage from reports
    for report in app.reports:
        source = f"Report: {report.display_name}"
        form = app.forms.get(report.source_form)
        if not form:
            continue

        # Columns are reads
        for col_name in report.columns:
            if col_name in form.fields:
                form.fields[col_name].read_by.append({
                    'source': source,
                    'context': f"Column in {report.report_type} report",
                })

        # Filter criteria are evaluations
        if report.filter_criteria:
            for fm in re.finditer(r'([A-Za-z_][A-Za-z_0-9]*)\s*[\.\!=<>]', report.filter_criteria):
                field_name = fm.group(1)
                if field_name in form.fields:
                    form.fields[field_name].evaluated_by.append({
                        'source': source,
                        'context': f"Filter: {report.filter_criteria[:100]}",
                    })

    # Track usage from workflows
    for wf in app.workflows:
        source = f"Workflow: {wf.display_name}"
        _track_code_usage(app, wf.code, source, wf.target_form)

    # Track usage from standalone functions
    for func in app.functions:
        source = f"Function: {func.name}"
        _track_code_usage(app, func.code, source, "")

    # Track usage from form actions (on add/edit scripts embedded in forms)
    for form_name, form in app.forms.items():
        # Find on add/edit action scripts for this form in the content
        form_section_pattern = re.compile(
            rf'form\s+{re.escape(form_name)}\s*\{{', re.MULTILINE
        )
        for fm in form_section_pattern.finditer(content):
            block = _extract_brace_block(content, fm.end() - 1)
            if block and 'actions' in block:
                source = f"Form Action: {form.display_name}"
                _track_code_usage(app, block, source, form_name)


def _track_code_usage(app: CreatorApp, code: str, source: str, context_form: str):
    """Track field reads and writes in Deluge code."""
    if not code:
        return

    # Pattern: input.Field_Name (read from form input)
    for m in re.finditer(r'\binput\.([A-Za-z_][A-Za-z_0-9]*)', code):
        field_name = m.group(1)
        # Find which form has this field
        for form_name, form in app.forms.items():
            if field_name in form.fields:
                form.fields[field_name].read_by.append({
                    'source': source,
                    'context': _get_line_context(code, m.start()),
                })
                break

    # Pattern: form_name[criteria] (record lookup / evaluation)
    for form_name, form in app.forms.items():
        lookup_pattern = re.compile(
            rf'\b{re.escape(form_name)}\s*\[([^\]]+)\]'
        )
        for m in lookup_pattern.finditer(code):
            criteria = m.group(1)
            for fm in re.finditer(r'([A-Za-z_][A-Za-z_0-9]*)\s*==', criteria):
                crit_field = fm.group(1)
                if crit_field in form.fields:
                    form.fields[crit_field].evaluated_by.append({
                        'source': source,
                        'context': _get_line_context(code, m.start()),
                    })

    # Pattern: record.FieldName = value (write to record)
    for m in re.finditer(r'\b(\w+)\.([A-Za-z_][A-Za-z_0-9]*)\s*=\s*(?!=)', code):
        var_name = m.group(1)
        field_name = m.group(2)
        # Skip common non-field patterns
        if var_name in ('input', 'zoho', 'ZOHO', 'thisapp', 'Math', 'console', 'info'):
            continue
        # Check if this is writing to a form record
        for form_name, form in app.forms.items():
            if field_name in form.fields:
                form.fields[field_name].written_by.append({
                    'source': source,
                    'context': _get_line_context(code, m.start()),
                })
                break


def _extract_deluge_code(block: str) -> str:
    """Extract Deluge script code from a workflow block."""
    # Find all custom deluge script ( ... ) blocks
    code_parts = []
    for m in re.finditer(r'custom deluge script\s*\(', block):
        start = m.end()
        depth = 1
        i = start
        while i < len(block) and depth > 0:
            if block[i] == '(':
                depth += 1
            elif block[i] == ')':
                depth -= 1
            i += 1
        if depth == 0:
            code_parts.append(block[start:i - 1].strip())

    # Also grab on load/on click inline scripts
    for m in re.finditer(r'on (?:load|click)\s*\{', block):
        inner = _extract_brace_block(block, m.end() - 1)
        if inner:
            code_parts.append(inner[1:-1].strip())

    return '\n'.join(code_parts)


def _extract_brace_block(content: str, start: int) -> Optional[str]:
    """Extract content between matched braces."""
    if start >= len(content) or content[start] != '{':
        # Find the opening brace
        idx = content.find('{', start)
        if idx == -1:
            return None
        start = idx

    depth = 0
    i = start
    while i < len(content):
        if content[i] == '{':
            depth += 1
        elif content[i] == '}':
            depth -= 1
            if depth == 0:
                return content[start:i + 1]
        i += 1
    return None


def _extract_paren_block(content: str, start: int) -> Optional[str]:
    """Extract content between matched parentheses."""
    idx = content.find('(', start)
    if idx == -1:
        return None

    depth = 0
    i = idx
    while i < len(content):
        if content[i] == '(':
            depth += 1
        elif content[i] == ')':
            depth -= 1
            if depth == 0:
                return content[idx:i + 1]
        i += 1
    return None


def _get_prop(block: str, prop_name: str) -> Optional[str]:
    """Get a property value from a property block."""
    m = re.search(rf'{prop_name}\s*=\s*"([^"]*)"', block)
    if m:
        return m.group(1)
    m = re.search(rf'{prop_name}\s*=\s*(\S+)', block)
    if m:
        return m.group(1)
    return None


def _get_line_context(code: str, pos: int) -> str:
    """Get the line of code at a position."""
    line_start = code.rfind('\n', 0, pos) + 1
    line_end = code.find('\n', pos)
    if line_end == -1:
        line_end = len(code)
    return code[line_start:line_end].strip()[:150]
