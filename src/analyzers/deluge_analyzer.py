"""
Deluge Function Analyzer

Smart analysis of Deluge scripts to identify field reads and writes.

Strategy:
  1. Track record variables from integrated functions:
       var = zoho.crm.getRecordById("Module", id)
       var = zoho.recruit.getRecordById("Module", id)
  2. Track record variables from invokeurl GET responses:
       var = invokeurl [url:"recruit.zoho.com/recruit/v2/Module/...", type:GET]
       record = var.get("data").get(0)
  3. Track update maps from integrated functions:
       zoho.crm.updateRecord("Module", id, mapVar)
       zoho.recruit.updateRecord("Module", mapVar)
  4. Track update maps from invokeurl PUT/POST:
       invokeurl [url:".../recruit/v2/Module", type:PUT, parameters:DataMap]
       invokeurl [url:".../crm/v6/Deals", type:POST, parameters:DataMap]
  5. .get("field") on record variables -> READ
  6. .get("data").get(N).get("field") on response variables -> READ (chain)
  7. .put("field", val) on update map variables -> WRITE
  8. Heuristics to exclude non-field maps (error logging, API params, etc.)
"""
import re
import logging
from pathlib import Path
from typing import Dict, List, Set, Tuple, Optional

from .rosetta import RosettaStone
from .usage import FieldUsage, UsageType, SourceType, UsageTracker

logger = logging.getLogger(__name__)

# =====================================================
# Integrated Deluge function patterns (zoho.crm.*, zoho.recruit.*, etc.)
# =====================================================
# These match any Zoho product namespace: zoho.crm, zoho.recruit, zoho.desk, etc.
RE_GET_RECORD = re.compile(
    r'(\w+)\s*=\s*zoho\.\w+\.getRecordById\(\s*"(\w+)"', re.IGNORECASE
)
RE_SEARCH_RECORDS = re.compile(
    r'(\w+)\s*=\s*zoho\.\w+\.searchRecords\(\s*"(\w+)"', re.IGNORECASE
)
RE_GET_RELATED = re.compile(
    r'(\w+)\s*=\s*zoho\.\w+\.getRelatedRecords\(\s*"(\w+)"', re.IGNORECASE
)
RE_UPDATE_RECORD = re.compile(
    r'zoho\.\w+\.updateRecord\(\s*"(\w+)"\s*,\s*(\w+)\s*,\s*(\w+)', re.IGNORECASE
)
RE_CREATE_RECORD = re.compile(
    r'zoho\.\w+\.createRecord\(\s*"(\w+)"\s*,\s*(\w+)', re.IGNORECASE
)

# =====================================================
# General Deluge patterns
# =====================================================
RE_MAP_INIT = re.compile(
    r'(\w+)\s*=\s*(?:Map\(\)|map\(\)|{})', re.IGNORECASE
)
RE_DOT_GET = re.compile(
    r'(\w+)\.get\(\s*"(\w+)"\s*\)'
)
RE_DOT_PUT = re.compile(
    r'(\w+)\.put\(\s*"(\w+)"\s*,'
)
RE_FUNCTION_HEADER = re.compile(
    r'(?:void|string|int|bool|list|map)\s+[\w.]+\(([^)]*)\)', re.IGNORECASE
)

# =====================================================
# invokeurl REST API patterns
# =====================================================
RE_INVOKEURL_BLOCK = re.compile(
    r'invokeurl\s*\[([^\]]+)\]', re.DOTALL
)
RE_INVOKEURL_URL = re.compile(r'url\s*:\s*"([^"]+)"')
RE_INVOKEURL_TYPE = re.compile(r'type\s*:\s*(\w+)', re.IGNORECASE)
RE_INVOKEURL_PARAMS = re.compile(r'parameters\s*:\s*(\w+)')
RE_LIST_ADD = re.compile(r'(\w+)\.add\(\s*(\w+)\s*\)')
RE_MAP_PUT_DATA = re.compile(r'(\w+)\.put\(\s*"data"\s*,\s*(\w+)\s*\)')

# Module extraction from API URLs
RE_CRM_API_MODULE = re.compile(r'/crm/v\d+/(\w+?)(?:/|$)')
RE_RECRUIT_API_MODULE = re.compile(r'recruit\.zoho\.com/recruit/v\d+/(\w+?)(?:/|$)')

# REST response field reads: response.get("data").get(N).get("Field")
RE_REST_CHAIN_READ = re.compile(
    r'(\w+)\.get\(\s*"data"\s*\)\.get\(\s*\d+\s*\)\.get\(\s*"(\w+)"\s*\)'
)

# Intermediate variable from response: localVar = response.get("data").get(N)
RE_DATA_DEREF = re.compile(
    r'(\w+)\s*=\s*(\w+)\.get\(\s*"data"\s*\)\.get\(\s*\d+\s*\)'
)

# List extraction from response: listVar = response.getJSON("data")
RE_GETJSON_DATA = re.compile(
    r'(\w+)\s*=\s*(\w+)\.getJSON\(\s*"data"\s*\)'
)

# List extraction via .get("data"): listVar = response.get("data")
RE_GET_DATA = re.compile(
    r'(\w+)\s*=\s*(\w+)\.get\(\s*"data"\s*\)'
)

# =====================================================
# Filtering constants
# =====================================================

# Endpoints that are NOT record writes (queries, actions, file ops)
INVOKEURL_SKIP_MODULES = {'coql', 'functions', 'files', 'upload', 'users', 'org', 'settings'}

# URL sub-paths that indicate non-record endpoints
INVOKEURL_ACTION_PATHS = {'status', 'action', 'actions', 'associate', 'blueprint', 'revoke'}

# Variable names that are clearly NOT field maps
NOISE_VAR_NAMES = {
    'errLogMap', 'errlogmap', 'inputParams', 'inputparams',
    'headers', 'params', 'queryParams', 'body', 'response',
    'resp', 'result', 'config', 'settings', 'options',
    'header_data', 'headerrs',
}

# Field names that are clearly NOT record fields
NOISE_FIELD_NAMES = {
    'Function', 'Email_Error', 'Params', 'See_Line', 'Module',
    'Error', 'status', 'code', 'message', 'data', 'details',
    'id', 'select_query', 'email', 'user_name', 'users',
    'name', 'content', 'result', 'response', 'info',
    '$se_module', 'trigger', 'workflow', 'blueprint', 'approval',
    # Recruit structural keys (not field names)
    'ids', 'comments', 'feedback', 'reason', 'xmlData', 'wfTrigger',
}

# Map variable name patterns to likely purposes
UPDATE_MAP_PATTERNS = re.compile(
    r'^(Up|Cr|Update|Create|update|create)\w*(Mp|Map|Params|Data|Record)$|'
    r'^(mp|map)\w*$',
    re.IGNORECASE
)


class DelugeAnalyzer:
    """Analyze Deluge function scripts for field reads/writes."""

    def __init__(self, rosetta: RosettaStone, tracker: UsageTracker):
        self.rosetta = rosetta
        self.tracker = tracker
        self.stats = {
            'functions_processed': 0,
            'field_reads': 0,
            'field_writes': 0,
            'unresolved_reads': 0,
            'unresolved_writes': 0,
        }

    def analyze_all(self, functions_dir: Path, source_prefix: str = "Function",
                    source_product: str = "crm"):
        """Analyze all Deluge function scripts in a directory.

        Args:
            functions_dir: Directory containing .txt function files
            source_prefix: Label prefix for source attribution.
                           "Function" for CRM, "Recruit Function" for Recruit,
                           "Flow Function" for Flow.
            source_product: Product identifier ("crm", "recruit", "flow").
        """
        for func_file in sorted(functions_dir.glob("*.txt")):
            try:
                with open(func_file, encoding='utf-8', errors='ignore') as f:
                    content = f.read()

                func_name = self._extract_function_name(content, func_file)
                self._analyze_function(content, func_name, func_file.stem,
                                       source_prefix=source_prefix,
                                       source_product=source_product)
                self.stats['functions_processed'] += 1

            except Exception as e:
                logger.error(f"Error processing {func_file.name}: {e}")

        logger.info(f"Deluge analysis ({source_prefix}): "
                     f"{self.stats['functions_processed']} functions, "
                     f"{self.stats['field_reads']} reads, "
                     f"{self.stats['field_writes']} writes")

    def _extract_function_name(self, content: str, filepath: Path) -> str:
        """Extract display name from the file header."""
        for line in content.split('\n')[:5]:
            if line.startswith('// Display_Name:') or line.startswith('// Function:'):
                return line.split(':', 1)[1].strip()
        return filepath.stem

    def _analyze_function(self, content: str, func_name: str, source_id: str,
                          source_prefix: str = "Function",
                          source_product: str = "crm"):
        """
        Analyze a single Deluge function for field reads, evaluations, and writes.

        Uses variable flow tracking:
        1. Identify record variables (from integrated functions + invokeurl GET)
        2. Identify update maps (from integrated functions + invokeurl PUT/POST)
        3. Track .get() on records -> READ or EVALUATE (context-dependent)
        4. Track .get("data").get(N).get("field") on responses -> READ (chain)
        5. Track .put() on update maps -> WRITE
        """
        lines = content.split('\n')
        source_name = f"{source_prefix}: {func_name}"

        # Count header comment lines added during extraction (// Display_Name, // ID, etc.)
        # so reported line numbers match what the user sees in Zoho's editor.
        # If more/less comments are added to the top of function files, this offset
        # needs to be adjusted to match.
        header_offset = 0
        for line in lines:
            if line.startswith('//') or line.strip() == '':
                header_offset += 1
            else:
                break

        # Phase 1: Identify invokeurl GET response variables and their modules
        invokeurl_responses = self._find_invokeurl_get_responses(content)

        # Phase 2: Identify record variables and their modules
        # (includes integrated functions + invokeurl GET dereferences)
        record_vars = self._find_record_variables(content, invokeurl_responses)

        # Phase 3: Identify update maps and their target modules
        update_maps = self._find_update_maps(content)

        # Phase 4: Scan all .get() calls on record variables -> READ or EVALUATE
        for match in RE_DOT_GET.finditer(content):
            var_name = match.group(1)
            field_name = match.group(2)

            if field_name in NOISE_FIELD_NAMES:
                continue

            if var_name in record_vars:
                module = record_vars[var_name]
                raw_line = content[:match.start()].count('\n') + 1
                line_num = max(1, raw_line - header_offset)
                line_text = lines[raw_line - 1] if raw_line <= len(lines) else ''

                # Determine if this is a condition evaluation or a value read
                usage_type = self._classify_get_usage(line_text)

                resolved = self.rosetta.resolve(module, api_name=field_name)
                self.tracker.add_usage(FieldUsage(
                    usage_type=usage_type,
                    source_type=SourceType.FUNCTION,
                    source_name=source_name,
                    source_id=source_id,
                    module=module,
                    field_api_name=field_name,
                    source_product=source_product,
                    details={
                        'line': line_num,
                        'context': line_text.strip()[:200],
                        'unresolved': not bool(resolved),
                    }
                ))
                if resolved:
                    self.stats['field_reads'] += 1
                else:
                    self.stats['unresolved_reads'] += 1

        # Phase 5: Scan REST API chain reads -> READ
        # Pattern: response.get("data").get(N).get("Field_Name")
        # where response is an invokeurl GET result
        for match in RE_REST_CHAIN_READ.finditer(content):
            var_name = match.group(1)
            field_name = match.group(2)

            if field_name in NOISE_FIELD_NAMES:
                continue

            if var_name in invokeurl_responses:
                module = invokeurl_responses[var_name]
                raw_line = content[:match.start()].count('\n') + 1
                line_num = max(1, raw_line - header_offset)
                line_text = lines[raw_line - 1] if raw_line <= len(lines) else ''

                usage_type = self._classify_get_usage(line_text)

                resolved = self.rosetta.resolve(module, api_name=field_name)
                self.tracker.add_usage(FieldUsage(
                    usage_type=usage_type,
                    source_type=SourceType.FUNCTION,
                    source_name=source_name,
                    source_id=source_id,
                    module=module,
                    field_api_name=field_name,
                    source_product=source_product,
                    details={
                        'line': line_num,
                        'context': line_text.strip()[:200],
                        'unresolved': not bool(resolved),
                    }
                ))
                if resolved:
                    self.stats['field_reads'] += 1
                else:
                    self.stats['unresolved_reads'] += 1

        # Phase 6: Scan all .put() calls on update maps -> WRITEs
        for match in RE_DOT_PUT.finditer(content):
            var_name = match.group(1)
            field_name = match.group(2)

            if field_name in NOISE_FIELD_NAMES:
                continue
            if var_name.lower() in {v.lower() for v in NOISE_VAR_NAMES}:
                continue

            if var_name in update_maps:
                module = update_maps[var_name]
                raw_line = content[:match.start()].count('\n') + 1
                line_num = max(1, raw_line - header_offset)
                line_text = lines[raw_line - 1] if raw_line <= len(lines) else ''

                resolved = self.rosetta.resolve(module, api_name=field_name)
                self.tracker.add_usage(FieldUsage(
                    usage_type=UsageType.WRITE,
                    source_type=SourceType.FUNCTION,
                    source_name=source_name,
                    source_id=source_id,
                    module=module,
                    field_api_name=field_name,
                    source_product=source_product,
                    details={
                        'line': line_num,
                        'context': line_text.strip()[:200],
                        'unresolved': not bool(resolved),
                    }
                ))
                if resolved:
                    self.stats['field_writes'] += 1
                else:
                    self.stats['unresolved_writes'] += 1

    @staticmethod
    def _classify_get_usage(line_text: str) -> UsageType:
        """
        Determine if a .get() on a line is a value READ or a condition EVALUATE.

        EVALUATE: line is part of a conditional test
          if(record.get("Stage") == "Closed Won")
          else if(record.get("Amount") > 1000)
          } else if(record.get("Status") != null)
          record.get("Phone") != null && ...

        READ: line assigns the value to a variable or passes it somewhere
          email = record.get("Email")
          info "The stage is: " + record.get("Stage")
          sendmail(record.get("Email"), ...)
        """
        stripped = line_text.strip()
        lower = stripped.lower()

        # Starts with if / else if -> definitely a condition
        if lower.startswith('if') or lower.startswith('else') or lower.startswith('}'):
            # Check it's actually a conditional keyword, not a variable like 'ifCount'
            for prefix in ('if(', 'if (', 'else if', 'else{', '} else', '}else'):
                if lower.startswith(prefix):
                    return UsageType.EVALUATE

        # Line contains comparison operators around the .get() -> condition
        # Look for patterns like: .get("X") == / != / > / < / >= / <=
        if any(op in stripped for op in (' == ', ' != ', ' > ', ' < ', ' >= ', ' <= ')):
            # But not if it's an assignment: result = (x == y)
            # Heuristic: if line starts with if/while/}, it's a condition
            # If line has = before ==, it could be assignment with comparison
            # Simple: if there's no leading `varname =` before the comparison, it's eval
            eq_pos = stripped.find('=')
            dbl_eq = stripped.find('==')
            neq = stripped.find('!=')
            # Single = before == means assignment; skip those
            if eq_pos >= 0 and (dbl_eq < 0 or eq_pos < dbl_eq) and (neq < 0 or eq_pos < neq):
                return UsageType.READ  # Likely: result = something == something
            return UsageType.EVALUATE

        # .contains(), .startsWith(), .endsWith() -> condition test
        if '.contains(' in stripped or '.startsWith(' in stripped or '.endsWith(' in stripped:
            return UsageType.EVALUATE

        # .containsIgnoreCase(), .equalsIgnoreCase() -> condition test
        if '.containsIgnoreCase(' in stripped or '.equalsIgnoreCase(' in stripped:
            return UsageType.EVALUATE

        # Default: it's a read
        return UsageType.READ

    # =====================================================
    # Record variable tracking
    # =====================================================

    def _find_record_variables(self, content: str,
                                invokeurl_responses: Optional[Dict[str, str]] = None
                                ) -> Dict[str, str]:
        """
        Find variables that hold record data (for field .get() tracking).

        Sources:
        1. Integrated functions: zoho.crm.getRecordById, zoho.recruit.searchRecords, etc.
        2. invokeurl GET responses dereferenced via .get("data").get(0)
        3. invokeurl GET responses iterated via .getJSON("data") + for-each

        Returns: {variable_name: module_name}
        """
        records = {}
        if invokeurl_responses is None:
            invokeurl_responses = {}

        # --- Integrated Deluge functions ---

        # zoho.{product}.getRecordById("Module", id)
        for match in RE_GET_RECORD.finditer(content):
            var_name = match.group(1)
            module = self._normalize_module(match.group(2))
            records[var_name] = module

        # zoho.{product}.searchRecords("Module", criteria)
        for match in RE_SEARCH_RECORDS.finditer(content):
            var_name = match.group(1)
            module = self._normalize_module(match.group(2))
            records[var_name] = module

        # zoho.{product}.getRelatedRecords("Module", ...)
        for match in RE_GET_RELATED.finditer(content):
            var_name = match.group(1)
            module = self._normalize_module(match.group(2))
            records[var_name] = module

        # --- invokeurl GET response dereferences ---

        # Pattern: localVar = responseVar.get("data").get(0)
        # This extracts a single record from a REST API response
        for match in RE_DATA_DEREF.finditer(content):
            local_var = match.group(1)
            response_var = match.group(2)
            if response_var in invokeurl_responses:
                records[local_var] = invokeurl_responses[response_var]

        # Pattern: listVar = responseVar.getJSON("data") / responseVar.get("data")
        # This extracts the data array for iteration
        json_data_lists = {}  # {list_var: module}
        for match in RE_GETJSON_DATA.finditer(content):
            list_var = match.group(1)
            response_var = match.group(2)
            if response_var in invokeurl_responses:
                json_data_lists[list_var] = invokeurl_responses[response_var]

        # Also track .get("data") when used for list extraction
        for match in RE_GET_DATA.finditer(content):
            list_var = match.group(1)
            response_var = match.group(2)
            if response_var in invokeurl_responses and list_var not in records:
                json_data_lists[list_var] = invokeurl_responses[response_var]

        # Track .toList() on data list variables
        for m in re.finditer(r'(\w+)\s*=\s*(\w+)\.toList\(\)', content):
            new_var = m.group(1)
            old_var = m.group(2)
            if old_var in json_data_lists:
                json_data_lists[new_var] = json_data_lists[old_var]

        # --- List iteration (shared by integrated functions + REST responses) ---

        # Handle: for each row in searchResults
        for_pattern = re.compile(r'for\s+each\s+(\w+)\s+in\s+(\w+)')
        for match in for_pattern.finditer(content):
            iter_var = match.group(1)
            list_var = match.group(2)
            if list_var in records:
                records[iter_var] = records[list_var]
            elif list_var in json_data_lists:
                records[iter_var] = json_data_lists[list_var]

        return records

    def _find_invokeurl_get_responses(self, content: str) -> Dict[str, str]:
        """
        Find variables assigned from invokeurl GET calls to Zoho API endpoints.

        Detects:
            CandidateInfo = invokeurl [
                url:"https://recruit.zoho.com/recruit/v2/Candidates/" + id
                type:GET
                connection:"recruitsuper"
            ]

        Returns: {response_variable: module_name}
        """
        responses = {}

        # Find all "var = invokeurl [...]" patterns
        # We need to match the assignment variable with its invokeurl block
        assign_pattern = re.compile(r'(\w+)\s*=\s*invokeurl\s*\[([^\]]+)\]', re.DOTALL)

        for match in assign_pattern.finditer(content):
            var_name = match.group(1)
            block = match.group(2)

            type_match = RE_INVOKEURL_TYPE.search(block)
            if not type_match or type_match.group(1).upper() != 'GET':
                continue

            # Build full URL template from all string literals in the url line
            url_template = self._build_url_template(block)
            if not url_template:
                continue

            module = self._extract_module_from_url(url_template)
            if module:
                responses[var_name] = module

        return responses

    # =====================================================
    # Update map tracking
    # =====================================================

    def _find_update_maps(self, content: str) -> Dict[str, str]:
        """
        Find Map variables used to update/create records.

        Strategy:
        1. Integrated functions: zoho.{product}.updateRecord / createRecord
        2. invokeurl PUT/POST to Zoho API endpoints (CRM + Recruit)
        3. Trace the parameters map chain back to the field map
        """
        update_maps = {}

        # updateRecord("Module", id, mapVar, ...)
        for match in RE_UPDATE_RECORD.finditer(content):
            module = self._normalize_module(match.group(1))
            map_var = match.group(3)
            update_maps[map_var] = module

        # createRecord("Module", mapVar)
        for match in RE_CREATE_RECORD.finditer(content):
            module = self._normalize_module(match.group(1))
            map_var = match.group(2)
            update_maps[map_var] = module

        # invokeurl PUT/POST to Zoho REST API (CRM + Recruit)
        invokeurl_maps = self._find_invokeurl_maps(content)
        for map_var, module in invokeurl_maps.items():
            if map_var not in update_maps:
                update_maps[map_var] = module

        # If no explicit updateRecord found, use heuristics on Map() variables
        if not update_maps:
            for match in RE_MAP_INIT.finditer(content):
                var_name = match.group(1)
                if var_name.lower() not in {v.lower() for v in NOISE_VAR_NAMES}:
                    if UPDATE_MAP_PATTERNS.match(var_name):
                        # Can't determine module without updateRecord call
                        # Skip these - better to miss than to misattribute
                        pass

        return update_maps

    def _find_invokeurl_maps(self, content: str) -> Dict[str, str]:
        """
        Find Map variables used in invokeurl PUT/POST to Zoho REST API.

        Supports both CRM and Recruit API patterns:
          CRM:     zohoapis.com/crm/v{N}/{Module}
          Recruit: recruit.zoho.com/recruit/v{N}/{Module}

        Detects pattern:
            FieldMap = Map()
            FieldMap.put("Field", value)
            DataList = List()
            DataList.add(FieldMap)
            DataMap = Map()
            DataMap.put("data", DataList)
            invokeurl [url: ".../v2/Candidates", type: PUT, parameters: DataMap.toString()]

        Traces: invokeurl params -> .put("data", list) -> list.add(map) -> map is update map

        Returns: {map_variable: module_name}
        """
        invokeurl_maps = {}

        # Pre-compute list.add() and map.put("data", list) relationships
        # {list_var: [map_vars_added_to_it]}
        list_contents = {}
        for match in RE_LIST_ADD.finditer(content):
            list_var = match.group(1)
            added_var = match.group(2)
            list_contents.setdefault(list_var, []).append(added_var)

        # {wrapper_map_var: data_list_var}
        data_wrappers = {}
        for match in RE_MAP_PUT_DATA.finditer(content):
            wrapper_var = match.group(1)
            data_var = match.group(2)
            data_wrappers[wrapper_var] = data_var

        for block_match in RE_INVOKEURL_BLOCK.finditer(content):
            block = block_match.group(1)

            type_match = RE_INVOKEURL_TYPE.search(block)
            params_match = RE_INVOKEURL_PARAMS.search(block)

            if not type_match:
                continue

            method = type_match.group(1).upper()
            params_var = params_match.group(1) if params_match else None

            # Accept PUT and POST for write operations
            if method not in ('POST', 'PUT'):
                continue

            # Build full URL template and extract module
            url_template = self._build_url_template(block)
            if not url_template:
                continue

            # Must be a recognized Zoho API endpoint
            module = self._extract_module_from_url(url_template, for_write=True)
            if not module:
                continue

            # Skip action endpoints (convert, send_mail, cancel, mass_update, add_tags)
            if '/actions/' in url_template or '/action/' in url_template:
                continue

            if not params_var:
                continue

            # Trace: params_var -> .put("data", list_var) -> list_var.add(field_map)
            data_list = data_wrappers.get(params_var)
            if data_list and data_list in list_contents:
                for field_map in list_contents[data_list]:
                    if field_map.lower() not in {v.lower() for v in NOISE_VAR_NAMES}:
                        invokeurl_maps[field_map] = module

            # Fallback: params_var itself may be a list that maps are added to
            # e.g., invokeurl [parameters: listVar.toString()] where listVar has .add(map)
            if params_var in list_contents:
                for field_map in list_contents[params_var]:
                    if field_map.lower() not in {v.lower() for v in NOISE_VAR_NAMES}:
                        invokeurl_maps[field_map] = module

        return invokeurl_maps

    # =====================================================
    # URL parsing helpers
    # =====================================================

    def _build_url_template(self, block: str) -> str:
        """
        Build a URL template from an invokeurl block by combining string literals.

        Deluge URLs often use concatenation:
          url:"https://recruit.zoho.com/recruit/v2/Candidates/" + CandidateID + "/Interviews"

        This combines the string literal parts:
          "https://recruit.zoho.com/recruit/v2/Candidates/" + "/Interviews"
          -> "https://recruit.zoho.com/recruit/v2/Candidates//Interviews"
        """
        url_line = re.search(r'url\s*:([^\n]+)', block)
        if not url_line:
            return ''
        parts = re.findall(r'"([^"]*)"', url_line.group(1))
        return ''.join(parts)

    def _extract_module_from_url(self, url: str, for_write: bool = False) -> Optional[str]:
        """
        Extract target module from a Zoho API URL template.

        Handles:
          recruit.zoho.com/recruit/v2/{Module}
          recruit.zoho.com/recruit/v2/{Module}/{id}
          recruit.zoho.com/recruit/v2/{Module}/{id}/{RelatedModule}
          zohoapis.com/crm/v{N}/{Module}

        For GET (for_write=False): returns the most specific module
          (related module if present, primary otherwise)
        For PUT/POST (for_write=True): always returns the primary module
          (the endpoint being written to)

        Args:
            url: URL template (string literals concatenated)
            for_write: True for write operations (PUT/POST)

        Returns: normalized module name, or None if not a recognized endpoint
        """
        # --- Recruit API ---
        recruit_match = RE_RECRUIT_API_MODULE.search(url)
        if recruit_match:
            primary = recruit_match.group(1)
            if primary.lower() in INVOKEURL_SKIP_MODULES:
                return None

            if not for_write:
                # For reads, check for a related module sub-path
                # URL: .../Module/{id_or_empty}/RelatedModule
                related = re.search(
                    r'recruit\.zoho\.com/recruit/v\d+/\w+/[^/]*/(\w+)', url
                )
                if related:
                    sub = related.group(1)
                    # Only use sub-path as module if it's a capitalized name
                    # and not an action keyword
                    if (sub[0:1].isupper()
                            and sub.lower() not in INVOKEURL_ACTION_PATHS
                            and sub.lower() not in INVOKEURL_SKIP_MODULES):
                        return self._normalize_module(sub)
            else:
                # For writes, skip status endpoint (handled as regular write on primary module)
                if '/status' in url and '/' + primary + '/status' in url:
                    # Status endpoint writes to the primary module
                    return self._normalize_module(primary)

            return self._normalize_module(primary)

        # --- CRM API ---
        if 'zohoapis.com/crm' in url:
            crm_match = RE_CRM_API_MODULE.search(url)
            if crm_match:
                module = crm_match.group(1)
                if module.lower() in INVOKEURL_SKIP_MODULES:
                    return None
                return self._normalize_module(module)

        return None

    def _normalize_module(self, module: str) -> str:
        """Normalize Zoho module names."""
        aliases = {
            'Potentials': 'Deals',
            'Sales_Orders': 'Sales_Orders',
            'Salesorders': 'Sales_Orders',
            'Purchase_Orders': 'Purchase_Orders',
        }
        return aliases.get(module, module)
