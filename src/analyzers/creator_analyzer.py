"""
Creator DS Analyzer
Parses Zoho Creator .ds files for CRM field references.

Only tracks fields that flow through zoho.crm.* API calls:
  - zoho.crm.searchRecords("Module", criteria) -> evaluate fields in criteria
  - zoho.crm.getRecordById("Module", id)       -> read fields via .get("Field")
  - zoho.crm.getRelatedRecords("Module", ...)   -> read fields via .get("Field")
  - zoho.crm.createRecord("Module", map)        -> write fields via map.put("Field", value)
  - zoho.crm.updateRecord("Module", id, map)    -> write fields via map.put("Field", value)

Creator form fields (input.Field, form fields) are NOT CRM fields and are ignored.

Expected structure:
  data/<client>/raw/creator/<AppName>.ds
"""
import re
import logging
from pathlib import Path
from typing import Dict, List, Set, Tuple, Optional

from .usage import UsageTracker, FieldUsage, UsageType, SourceType

logger = logging.getLogger(__name__)


class CreatorAnalyzer:
    """Analyze Creator .ds files for CRM field usage."""

    def __init__(self, rosetta, tracker: UsageTracker):
        self.rosetta = rosetta
        self.tracker = tracker
        self.stats = {
            'files_found': 0,
            'files_analyzed': 0,
            'total_reads': 0,
            'total_writes': 0,
            'total_evaluations': 0,
            'crm_api_calls': 0,
        }

    def analyze_all(self, creator_dir: Path):
        """Analyze all .ds files in the creator directory."""
        if not creator_dir.exists():
            logger.info(f"No creator directory found at {creator_dir}")
            return

        ds_files = sorted(creator_dir.glob('*.ds'))
        self.stats['files_found'] = len(ds_files)

        if not ds_files:
            logger.info("No .ds files found")
            return

        logger.info(f"Found {len(ds_files)} Creator .ds files to analyze")

        for ds_file in ds_files:
            try:
                self._analyze_ds_file(ds_file)
                self.stats['files_analyzed'] += 1
            except Exception as e:
                logger.error(f"  Error analyzing {ds_file.name}: {e}")

        logger.info(f"Creator analysis complete: {self.stats['files_analyzed']} files, "
                     f"{self.stats['crm_api_calls']} CRM API calls, "
                     f"{self.stats['total_reads']} reads, "
                     f"{self.stats['total_writes']} writes, "
                     f"{self.stats['total_evaluations']} evaluations")

    def _analyze_ds_file(self, ds_file: Path):
        """Analyze a single .ds file."""
        app_name = ds_file.stem
        logger.info(f"  Analyzing Creator app: {app_name}")

        content = ds_file.read_text(encoding='utf-8', errors='replace')

        # Find the application name from the file
        app_match = re.search(r'application\s+"([^"]+)"', content)
        if app_match:
            app_display_name = app_match.group(1)
            logger.info(f"    Application: {app_display_name}")
        else:
            app_display_name = app_name

        # Identify which function/workflow each CRM call belongs to
        # by finding function/workflow boundaries
        contexts = self._find_code_contexts(content)
        if contexts:
            logger.info(f"    Found {len(contexts)} code contexts (functions/workflows)")
        else:
            logger.warning(f"    WARNING: Could not identify function/workflow boundaries "
                           f"— using app name as source")

        # Extract all CRM API calls
        crm_calls = self._extract_crm_calls(content)
        self.stats['crm_api_calls'] += len(crm_calls)
        logger.info(f"    Found {len(crm_calls)} zoho.crm.* API calls")

        # Extract reads: fields accessed via .get("Field") on CRM response variables
        reads = self._extract_crm_reads(content, crm_calls, contexts, app_display_name)

        # Extract writes: fields set via map.put("Field", value) before createRecord/updateRecord
        writes = self._extract_crm_writes(content, crm_calls, contexts, app_display_name)

        # Extract evaluations: fields used in searchRecords criteria
        evaluations = self._extract_crm_evaluations(crm_calls, contexts, app_display_name)

        # Register all with tracker
        source_prefix = f"Creator: {app_display_name}"

        for module, field_name, context_name, detail in reads:
            source = f"{source_prefix} > {context_name}" if context_name else source_prefix
            usage = FieldUsage(
                usage_type=UsageType.READ,
                source_type=SourceType.CREATOR,
                source_name=source,
                source_id=f"creator_{app_name}",
                module=module,
                field_api_name=field_name,
                source_product="crm",
                details={"context": detail},
            )
            self.tracker.add_usage(usage)
            self.stats['total_reads'] += 1

        for module, field_name, context_name, detail in writes:
            source = f"{source_prefix} > {context_name}" if context_name else source_prefix
            usage = FieldUsage(
                usage_type=UsageType.WRITE,
                source_type=SourceType.CREATOR,
                source_name=source,
                source_id=f"creator_{app_name}",
                module=module,
                field_api_name=field_name,
                source_product="crm",
                details={"context": detail},
            )
            self.tracker.add_usage(usage)
            self.stats['total_writes'] += 1

        for module, field_name, context_name, detail in evaluations:
            source = f"{source_prefix} > {context_name}" if context_name else source_prefix
            usage = FieldUsage(
                usage_type=UsageType.EVALUATE,
                source_type=SourceType.CREATOR,
                source_name=source,
                source_id=f"creator_{app_name}",
                module=module,
                field_api_name=field_name,
                source_product="crm",
                details={"context": detail},
            )
            self.tracker.add_usage(usage)
            self.stats['total_evaluations'] += 1

        logger.info(f"    {len(reads)} reads, {len(writes)} writes, "
                     f"{len(evaluations)} evaluations")

    def _find_code_contexts(self, content: str) -> List[Dict]:
        """Find function and workflow names with their position ranges.

        Returns list of {name, start, end} dicts sorted by start position.
        """
        contexts = []

        # Standalone functions: <return_type> <FunctionName>(
        for m in re.finditer(
            r'^\s+(?:void|string|list|map|int|bool|float)\s+([A-Za-z_][A-Za-z_0-9]*)\s*\(',
            content, re.MULTILINE
        ):
            contexts.append({
                'name': f"Function: {m.group(1)}",
                'start': m.start(),
            })

        # Form workflows: <Name> as "<Display Name>"
        for m in re.finditer(
            r'^\s+([A-Za-z_][A-Za-z_0-9]*)\s+as\s+"([^"]+)"',
            content, re.MULTILINE
        ):
            contexts.append({
                'name': f"Workflow: {m.group(2)}",
                'start': m.start(),
            })

        # Sort by position and compute end ranges
        contexts.sort(key=lambda c: c['start'])
        for i, ctx in enumerate(contexts):
            if i + 1 < len(contexts):
                ctx['end'] = contexts[i + 1]['start']
            else:
                ctx['end'] = len(content)

        return contexts

    def _get_context_name(self, pos: int, contexts: List[Dict]) -> Optional[str]:
        """Find which function/workflow a position belongs to."""
        for ctx in contexts:
            if ctx['start'] <= pos < ctx['end']:
                return ctx['name']
        return None

    def _extract_crm_calls(self, content: str) -> List[Dict]:
        """Extract all zoho.crm.* API calls with position and details."""
        calls = []

        # searchRecords
        for m in re.finditer(
            r'zoho\.crm\.searchRecords\(\s*"([A-Za-z_]+)"\s*,\s*"([^"]*(?:"[^"]*)*)',
            content
        ):
            calls.append({
                'method': 'searchRecords',
                'module': m.group(1),
                'criteria': m.group(2),
                'pos': m.start(),
                'line': content[:m.start()].count('\n') + 1,
            })

        # getRecordById
        for m in re.finditer(
            r'zoho\.crm\.getRecordById\(\s*"([A-Za-z_]+)"',
            content
        ):
            calls.append({
                'method': 'getRecordById',
                'module': m.group(1),
                'pos': m.start(),
                'line': content[:m.start()].count('\n') + 1,
            })

        # getRelatedRecords
        for m in re.finditer(
            r'zoho\.crm\.getRelatedRecords\(\s*"([A-Za-z_]+)"\s*,\s*"([A-Za-z_]+)"',
            content
        ):
            calls.append({
                'method': 'getRelatedRecords',
                'module': m.group(1),
                'parent_module': m.group(2),
                'pos': m.start(),
                'line': content[:m.start()].count('\n') + 1,
            })

        # createRecord
        for m in re.finditer(
            r'zoho\.crm\.createRecord\(\s*"([A-Za-z_]+)"',
            content
        ):
            calls.append({
                'method': 'createRecord',
                'module': m.group(1),
                'pos': m.start(),
                'line': content[:m.start()].count('\n') + 1,
            })

        # updateRecord
        for m in re.finditer(
            r'zoho\.crm\.updateRecord\(\s*"([A-Za-z_]+)"',
            content
        ):
            calls.append({
                'method': 'updateRecord',
                'module': m.group(1),
                'pos': m.start(),
                'line': content[:m.start()].count('\n') + 1,
            })

        return calls

    def _extract_crm_reads(self, content: str, crm_calls: List[Dict],
                           contexts: List[Dict],
                           app_name: str) -> List[Tuple[str, str, str, str]]:
        """Extract CRM field reads.

        Tracks .get("Field") calls on variables that hold CRM API responses.
        We trace variable assignments from zoho.crm.getRecordById/searchRecords
        and then find .get("Field") calls on those variables.

        Returns list of (module, field_name, context_name, detail)
        """
        reads = []
        seen = set()

        # Build a map of variable -> module from CRM read calls
        # Pattern: var = zoho.crm.getRecordById("Module", id)
        # Pattern: var = zoho.crm.searchRecords("Module", criteria)
        # Pattern: var = zoho.crm.getRelatedRecords("Module", ...)
        var_modules = {}
        for m in re.finditer(
            r'(\w+)\s*=\s*zoho\.crm\.(getRecordById|searchRecords|getRelatedRecords)'
            r'\(\s*"([A-Za-z_]+)"',
            content
        ):
            var_name = m.group(1)
            module = m.group(3)
            var_modules[var_name] = {
                'module': module,
                'pos': m.start(),
                'is_list': m.group(2) in ('searchRecords', 'getRelatedRecords'),
            }

        # Now find .get("Field") on those variables
        # Direct: var.get("Field")
        # List access: var.get(0).get("Field") or var(0).get("Field")
        for var_name, info in var_modules.items():
            module = info['module']

            # Pattern: var.get("Field") or var.get(N).get("Field")
            pattern = re.compile(
                rf'\b{re.escape(var_name)}(?:\.get\(\d+\))?\.get\(\s*"([A-Za-z_][A-Za-z_0-9]*)"\s*\)'
            )
            for fm in pattern.finditer(content):
                field_name = fm.group(1)
                # Skip meta fields
                if field_name in ('id',):
                    continue
                key = (module, field_name)
                if key not in seen:
                    seen.add(key)
                    ctx = self._get_context_name(fm.start(), contexts)
                    line = content[:fm.start()].count('\n') + 1
                    reads.append((module, field_name, ctx,
                                  f"line {line}: {var_name}.get(\"{field_name}\")"))

        # Also track reads from variables assigned from CRM response fields
        # Pattern: subvar = var.get("Field") then subvar.get("SubField")
        # e.g., contact_info = deal.get("Contact_Name") then contact_id = contact_info.get("id")
        for var_name, info in var_modules.items():
            module = info['module']
            # Find sub-variable assignments: subvar = var.get("Field")
            sub_pattern = re.compile(
                rf'(\w+)\s*=\s*(?:ifnull\()?\b{re.escape(var_name)}'
                rf'(?:\.get\(\d+\))?\.get\(\s*"([A-Za-z_][A-Za-z_0-9]*)"\s*\)'
            )
            for sm in sub_pattern.finditer(content):
                sub_var = sm.group(1)
                parent_field = sm.group(2)
                # The sub_var now holds a nested object — find .get() on it
                sub_get_pattern = re.compile(
                    rf'\b{re.escape(sub_var)}\.get\(\s*"([A-Za-z_][A-Za-z_0-9]*)"\s*\)'
                )
                for sgm in sub_get_pattern.finditer(content):
                    sub_field = sgm.group(1)
                    if sub_field in ('id',):
                        continue
                    # This is a read on the related module's field
                    # e.g., contact.get("First_Name") where contact came from Contacts
                    # Try to determine the actual module from the parent field
                    related_module = self._guess_related_module(parent_field)
                    actual_module = related_module or module
                    key = (actual_module, sub_field)
                    if key not in seen:
                        seen.add(key)
                        ctx = self._get_context_name(sgm.start(), contexts)
                        line = content[:sgm.start()].count('\n') + 1
                        reads.append((actual_module, sub_field, ctx,
                                      f"line {line}: {sub_var}.get(\"{sub_field}\") via {parent_field}"))

        return reads

    def _extract_crm_writes(self, content: str, crm_calls: List[Dict],
                            contexts: List[Dict],
                            app_name: str) -> List[Tuple[str, str, str, str]]:
        """Extract CRM field writes.

        Tracks map.put("Field", value) calls on maps that are passed to
        zoho.crm.createRecord or zoho.crm.updateRecord.

        Because map variables (e.g. crm_data) are reused across different
        CRM modules in the same file, we scope .put() calls between the
        nearest preceding Map() initialization and the createRecord/updateRecord call.

        Returns list of (module, field_name, context_name, detail)
        """
        writes = []
        seen = set()

        # Find all write call sites: createRecord and updateRecord
        write_sites = []

        for m in re.finditer(
            r'zoho\.crm\.createRecord\(\s*"([A-Za-z_]+)"\s*,\s*(\w+)\s*\)',
            content
        ):
            write_sites.append({
                'module': m.group(1),
                'map_var': m.group(2),
                'method': 'createRecord',
                'pos': m.start(),
            })

        for m in re.finditer(
            r'zoho\.crm\.updateRecord\(\s*"([A-Za-z_]+)"\s*,[^,]+,\s*(\w+)\s*\)',
            content
        ):
            write_sites.append({
                'module': m.group(1),
                'map_var': m.group(2),
                'method': 'updateRecord',
                'pos': m.start(),
            })

        # For each write site, find .put() calls between the nearest
        # preceding Map() initialization and the API call
        for site in write_sites:
            map_var = site['map_var']
            module = site['module']
            method = site['method']
            call_pos = site['pos']

            # Find the nearest preceding "map_var = Map()" before call_pos
            init_pattern = re.compile(
                rf'\b{re.escape(map_var)}\s*=\s*(?:Map|map)\s*\(\s*\)'
            )
            init_pos = 0
            for im in init_pattern.finditer(content):
                if im.start() < call_pos:
                    init_pos = im.start()

            # Now find .put() calls between init_pos and call_pos
            put_pattern = re.compile(
                rf'\b{re.escape(map_var)}\.put\(\s*"([A-Za-z_][A-Za-z_0-9]*)"\s*,'
            )
            for fm in put_pattern.finditer(content, init_pos, call_pos):
                field_name = fm.group(1)
                key = (module, field_name)
                if key not in seen:
                    seen.add(key)
                    ctx = self._get_context_name(fm.start(), contexts)
                    line = content[:fm.start()].count('\n') + 1
                    writes.append((module, field_name, ctx,
                                   f"line {line}: {method} -> {module}.{field_name}"))

        return writes

    def _extract_crm_evaluations(self, crm_calls: List[Dict],
                                  contexts: List[Dict],
                                  app_name: str) -> List[Tuple[str, str, str, str]]:
        """Extract CRM field evaluations from searchRecords criteria.

        Criteria format: ((Field:operator:value) and (Field:operator:value))
        Only field names immediately followed by :equals:, :contains:, etc. count.

        Returns list of (module, field_name, context_name, detail)
        """
        evaluations = []
        seen = set()

        # Known Zoho COQL/search operators
        operators = ('equals', 'contains', 'starts_with', 'ends_with',
                     'greater_than', 'less_than', 'greater_equal',
                     'less_equal', 'between', 'not_equal', 'in')

        ops_pattern = '|'.join(operators)

        for call in crm_calls:
            if call['method'] != 'searchRecords':
                continue

            module = call['module']
            criteria = call.get('criteria', '')

            # Match Field:operator: pattern specifically
            for fm in re.finditer(
                rf'([A-Z][A-Za-z_0-9]+):(?:{ops_pattern}):',
                criteria
            ):
                field_name = fm.group(1)
                key = (module, field_name)
                if key not in seen:
                    seen.add(key)
                    ctx = self._get_context_name(call['pos'], contexts)
                    evaluations.append((module, field_name, ctx,
                                        f"searchRecords criteria: {field_name}"))

        return evaluations

    @staticmethod
    def _guess_related_module(field_name: str) -> Optional[str]:
        """Guess the related module from a lookup field name.

        e.g., Contact_Name -> Contacts, Account_Name -> Accounts
        """
        lookup_map = {
            'Contact_Name': 'Contacts',
            'Contact': 'Contacts',
            'Account_Name': 'Accounts',
            'Related_Contact': 'Contacts',
            'Related_Deal': 'Deals',
            'Owner': 'Users',
        }
        return lookup_map.get(field_name)
