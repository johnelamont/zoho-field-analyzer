"""
Widget Analyzer
Parses CRM widget HTML files for field reads and writes.

Widgets are manually downloaded zip files unpacked into:
  data/<client>/raw/crm/widgets/<widget_name>/app/widget.html

Patterns detected:
  READS:
    - record.Field_Name, r.Field_Name, d.Field_Name after getRecord/getAllRecords
    - response.data[0].Field_Name style access
  WRITES:
    - Fields in APIData: { Field: value } for updateRecord/insertRecord
    - record.Field = value assignments before insertRecord
  MODULE IDENTIFICATION:
    - Entity: "ModuleName" in ZOHO.CRM.API calls

Note: Complex widgets may use separate .js files. This analyzer only
parses widget.html. If external JS files are detected, a warning is logged.
"""
import re
import logging
from pathlib import Path
from typing import Dict, List, Set, Tuple

from .usage import UsageTracker, FieldUsage, UsageType, SourceType

logger = logging.getLogger(__name__)


class WidgetAnalyzer:
    """Analyze CRM widget HTML files for field usage."""

    def __init__(self, rosetta, tracker: UsageTracker):
        self.rosetta = rosetta
        self.tracker = tracker
        self.stats = {
            'widgets_found': 0,
            'widgets_analyzed': 0,
            'total_reads': 0,
            'total_writes': 0,
            'external_js_warnings': 0,
        }

    def analyze_all(self, widgets_dir: Path):
        """
        Analyze all widgets under the widgets directory.

        Expected structure: widgets/<widget_name>/app/widget.html
        """
        if not widgets_dir.exists():
            logger.info(f"No widgets directory found at {widgets_dir}")
            return

        widget_dirs = sorted([
            d for d in widgets_dir.iterdir()
            if d.is_dir() and (d / 'app' / 'widget.html').exists()
        ])

        self.stats['widgets_found'] = len(widget_dirs)

        if not widget_dirs:
            logger.info("No widget.html files found")
            return

        logger.info(f"Found {len(widget_dirs)} widgets to analyze")

        for widget_dir in widget_dirs:
            widget_name = widget_dir.name
            widget_html = widget_dir / 'app' / 'widget.html'

            try:
                self._analyze_widget(widget_name, widget_html, widget_dir / 'app')
                self.stats['widgets_analyzed'] += 1
            except Exception as e:
                logger.error(f"  Error analyzing widget '{widget_name}': {e}")

        logger.info(f"Widget analysis complete: {self.stats['widgets_analyzed']} widgets, "
                     f"{self.stats['total_reads']} reads, {self.stats['total_writes']} writes")
        if self.stats['external_js_warnings'] > 0:
            logger.warning(f"  {self.stats['external_js_warnings']} widgets have external JS files "
                           f"that may contain additional field references")

    def _analyze_widget(self, widget_name: str, html_path: Path, app_dir: Path):
        """Analyze a single widget.html file."""
        logger.info(f"  Analyzing widget: {widget_name}")

        content = html_path.read_text(encoding='utf-8', errors='replace')

        # Check for external JS files that might contain field references
        self._check_external_js(widget_name, content, app_dir)

        # Extract all Entity references to know which modules are used
        modules_used = self._extract_modules(content)
        if modules_used:
            logger.info(f"    Modules referenced: {', '.join(modules_used)}")
        else:
            logger.warning(f"    WARNING: No Entity references found in {widget_name} — "
                           f"widget may use non-standard patterns")

        # Extract API call blocks with their context
        api_calls = self._extract_api_calls(content)

        # Track reads and writes
        reads = self._extract_reads(content, api_calls, modules_used)
        writes = self._extract_writes(content, api_calls, modules_used)

        # Register with tracker
        source_name = f"Widget: {widget_name}"

        for module, field_name, line_context in reads:
            usage = FieldUsage(
                usage_type=UsageType.READ,
                source_type=SourceType.WIDGET,
                source_name=source_name,
                source_id=f"widget_{widget_name}",
                module=module,
                field_api_name=field_name,
                source_product="crm",
                details={"context": line_context},
            )
            self.tracker.add_usage(usage)
            self.stats['total_reads'] += 1

        for module, field_name, line_context in writes:
            usage = FieldUsage(
                usage_type=UsageType.WRITE,
                source_type=SourceType.WIDGET,
                source_name=source_name,
                source_id=f"widget_{widget_name}",
                module=module,
                field_api_name=field_name,
                source_product="crm",
                details={"context": line_context},
            )
            self.tracker.add_usage(usage)
            self.stats['total_writes'] += 1

        logger.info(f"    Found {len(reads)} reads, {len(writes)} writes")

    def _check_external_js(self, widget_name: str, content: str, app_dir: Path):
        """Check for external JS files that might contain field references."""
        # Look for local script src references (not CDN)
        local_scripts = re.findall(
            r'<script\s+[^>]*src=["\'](?!https?://|//)(.*?)["\']',
            content, re.IGNORECASE
        )

        if local_scripts:
            for script in local_scripts:
                script_path = app_dir / script
                if script_path.exists():
                    logger.warning(f"    WARNING: Widget '{widget_name}' has external JS file: "
                                   f"{script} — field references in this file are NOT analyzed")
                    self.stats['external_js_warnings'] += 1
                else:
                    logger.warning(f"    WARNING: Widget '{widget_name}' references JS file '{script}' "
                                   f"but file not found at {script_path}")
                    self.stats['external_js_warnings'] += 1

        # Also check for .js files in the app directory
        js_files = list(app_dir.glob('*.js'))
        # Exclude common SDK/library files
        js_files = [f for f in js_files if f.name not in (
            'ZohoEmbededAppSDK.min.js', 'sweetalert.min.js'
        )]
        if js_files:
            for js_file in js_files:
                # Only warn if not already warned via script src
                if js_file.name not in [Path(s).name for s in local_scripts]:
                    logger.warning(f"    WARNING: Widget '{widget_name}' has JS file in app dir: "
                                   f"{js_file.name} — may contain field references not analyzed")
                    self.stats['external_js_warnings'] += 1

    def _extract_modules(self, content: str) -> Set[str]:
        """Extract all Entity: "ModuleName" references."""
        modules = set()
        # Match Entity: "Name" or Entity: 'Name'
        for m in re.finditer(r'Entity\s*:\s*["\']([A-Za-z_]+)["\']', content):
            modules.add(m.group(1))
        return modules

    def _extract_api_calls(self, content: str) -> List[Dict]:
        """Extract ZOHO.CRM.API call blocks with their type and entity."""
        calls = []

        # Match getRecord, getAllRecords, getRelatedRecords
        for m in re.finditer(
            r'ZOHO\.CRM\.API\.(getRecord|getAllRecords|getRelatedRecords)\s*\(\s*\{([^}]+)\}',
            content
        ):
            call_type = m.group(1)
            block = m.group(2)
            entity_m = re.search(r'Entity\s*:\s*["\']([A-Za-z_]+)["\']', block)
            entity = entity_m.group(1) if entity_m else None
            calls.append({
                'type': 'read',
                'method': call_type,
                'entity': entity,
                'pos': m.start(),
            })

        # Match updateRecord, insertRecord — need to handle nested braces
        for m in re.finditer(
            r'ZOHO\.CRM\.API\.(updateRecord|insertRecord)\s*\(',
            content
        ):
            call_type = m.group(1)
            # Extract the full argument block by counting braces
            start = m.end()
            block = self._extract_brace_block(content, start)
            if block:
                entity_m = re.search(r'Entity\s*:\s*["\']([A-Za-z_]+)["\']', block)
                entity = entity_m.group(1) if entity_m else None
                calls.append({
                    'type': 'write',
                    'method': call_type,
                    'entity': entity,
                    'pos': m.start(),
                    'block': block,
                })

        return calls

    def _extract_reads(self, content: str, api_calls: List[Dict],
                       modules: Set[str]) -> List[Tuple[str, str, str]]:
        """Extract field reads from the widget content.

        Returns list of (module, field_api_name, context)
        """
        reads = []
        seen = set()

        # Determine the primary read module from API calls
        read_modules = {}
        for call in api_calls:
            if call['type'] == 'read' and call['entity']:
                read_modules[call['entity']] = call['method']

        # Pattern: variable.Field_Name where variable is a common record accessor
        # These are typically: record, r, d, v, resp.data[0], response.data[0]
        # Field names start with uppercase or are known CRM API names
        field_pattern = re.compile(
            r'\b(?:record|r|d|v|resp\.data\[\d+\]|response\.data\[\d+\])'
            r'\.([A-Z][A-Za-z_0-9]+)',
        )

        for m in field_pattern.finditer(content):
            field_name = m.group(1)

            # Skip common JS properties that aren't CRM fields
            if field_name in ('Entity', 'RecordID', 'APIData', 'Trigger',
                              'RelatedList', 'innerHTML', 'CRM', 'UI',
                              'API', 'Popup', 'Record', 'Resize'):
                continue

            # Try to find which module this field belongs to
            module = self._resolve_module(field_name, m.start(), content,
                                          api_calls, modules)
            if module:
                key = (module, field_name)
                if key not in seen:
                    seen.add(key)
                    # Get surrounding context
                    line_start = content.rfind('\n', 0, m.start()) + 1
                    line_end = content.find('\n', m.end())
                    if line_end == -1:
                        line_end = len(content)
                    context = content[line_start:line_end].strip()[:120]
                    reads.append((module, field_name, context))

        return reads

    def _extract_writes(self, content: str, api_calls: List[Dict],
                        modules: Set[str]) -> List[Tuple[str, str, str]]:
        """Extract field writes from the widget content.

        Returns list of (module, field_api_name, context)
        """
        writes = []
        seen = set()

        # Pattern 1: Fields in APIData blocks for updateRecord/insertRecord
        for call in api_calls:
            if call['type'] != 'write' or not call.get('entity'):
                continue

            module = call['entity']
            block = call.get('block', '')

            # Look for APIData: { field: value, ... } — may span multiple lines
            data_block = None
            api_data_start = block.find('APIData')
            if api_data_start >= 0:
                brace_pos = block.find('{', api_data_start)
                if brace_pos >= 0:
                    inner = self._extract_brace_block(block, brace_pos)
                    if inner:
                        data_block = inner[1:-1]  # strip outer braces
            if data_block is None:
                fallback = re.search(r'APIData\s*:\s*\{([^}]+)\}', block)
                if fallback:
                    data_block = fallback.group(1)
            if data_block:
                # Extract field names (keys before colons)
                for fm in re.finditer(r'\b([A-Z][A-Za-z_0-9]+)\s*:', data_block):
                    field_name = fm.group(1)
                    if field_name in ('Entity', 'APIData', 'Trigger', 'RecordID'):
                        continue
                    key = (module, field_name)
                    if key not in seen:
                        seen.add(key)
                        writes.append((module, field_name,
                                       f"{call['method']} -> {module}.{field_name}"))

        # Pattern 2: record.Field = value (before insertRecord)
        # Look for patterns like: record.Field_Name = value
        record_assign = re.compile(
            r'\brecord\.([A-Z][A-Za-z_0-9]+)\s*='
        )
        for m in record_assign.finditer(content):
            field_name = m.group(1)
            if field_name in ('Entity', 'APIData', 'Trigger', 'RecordID'):
                continue

            # Find the nearest insertRecord/updateRecord to determine module
            module = self._find_write_module(m.start(), content, api_calls)
            if module:
                key = (module, field_name)
                if key not in seen:
                    seen.add(key)
                    line_start = content.rfind('\n', 0, m.start()) + 1
                    line_end = content.find('\n', m.end())
                    if line_end == -1:
                        line_end = len(content)
                    context = content[line_start:line_end].strip()[:120]
                    writes.append((module, field_name, context))

        return writes

    def _resolve_module(self, field_name: str, pos: int, content: str,
                        api_calls: List[Dict], modules: Set[str]) -> str:
        """Try to determine which module a field read belongs to."""

        # First: check if the rosetta stone knows this field in any of the referenced modules
        for module in modules:
            profile = self.tracker.get_profile(module, field_name)
            if profile:
                return module

        # Second: find the nearest preceding getRecord/getAllRecords call
        nearest_call = None
        nearest_dist = float('inf')
        for call in api_calls:
            if call['type'] == 'read' and call['entity']:
                dist = pos - call['pos']
                if 0 < dist < nearest_dist:
                    nearest_dist = dist
                    nearest_call = call

        if nearest_call and nearest_call['entity']:
            return nearest_call['entity']

        # Third: if only one module is referenced, use it
        if len(modules) == 1:
            return next(iter(modules))

        # Can't determine — use first module as fallback
        if modules:
            return sorted(modules)[0]

        return None

    @staticmethod
    def _extract_brace_block(content: str, start: int) -> str:
        """Extract content between matched braces starting from position."""
        depth = 0
        i = start
        block_start = None
        while i < len(content):
            ch = content[i]
            if ch == '{':
                if depth == 0:
                    block_start = i
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0 and block_start is not None:
                    return content[block_start:i + 1]
            i += 1
        return None

    def _find_write_module(self, pos: int, content: str,
                           api_calls: List[Dict]) -> str:
        """Find the module for a record.Field = value write."""
        # Find the nearest following insertRecord/updateRecord
        nearest_call = None
        nearest_dist = float('inf')
        for call in api_calls:
            if call['type'] == 'write' and call.get('entity'):
                dist = call['pos'] - pos
                if 0 < dist < nearest_dist:
                    nearest_dist = dist
                    nearest_call = call

        if nearest_call:
            return nearest_call['entity']
        return None
