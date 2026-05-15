"""
Blueprint Analyzer

Extracts field usage from blueprint transitions:
  - Fields array (DURING tab) -> ENTRY usage (user manually fills in)
  - Actions.Fieldupdate (AFTER tab) -> WRITE usage (automatic updates)
  - Actions.Deluge -> function references (analyzed separately by deluge analyzer)
    + function_calls[].arguments -> READ usage (fields passed into bound function)
  - CriteriaString -> EVALUATE usage (transition conditions)

Uses FieldsMeta + Rosetta Stone to resolve column_name -> api_name.
"""
import json
import logging
import re
from pathlib import Path
from typing import List, Dict, Optional, Tuple

from .rosetta import RosettaStone
from .usage import FieldUsage, UsageType, SourceType, UsageTracker

logger = logging.getLogger(__name__)


# Map Zoho internal module names to API module names
MODULE_MAP = {
    'Potentials': 'Deals',
    'Leads': 'Leads',
    'Accounts': 'Accounts',
    'Contacts': 'Contacts',
    'Events': 'Events',
    'Tasks': 'Tasks',
    'Cases': 'Cases',
}

# ${!Deals.id} or ${!Deals.Account_Name.Phone} (Deluge-arg / Convert merge fields)
RE_MERGE_FIELD = re.compile(r'\$\{!([^}]+)\}')

# ${Tasks.Subject} or ${Leads.Last Name} (workflow-style merge in Task.Name,
# Alert subjects/bodies, etc. — same shape as workflow merge tokens, no "!")
RE_WF_MERGE_FIELD = re.compile(r'\$\{([A-Za-z][A-Za-z0-9_]*)\.([^}]+?)\}')

# System tokens that look like merge fields but aren't field references
WF_SYSTEM_TOKENS = {'ZSURVEY', 'CURRENTTIME', 'TRIGGERTIME', 'TODAY', 'NOW'}


def parse_transition_filename(stem: str) -> Tuple[Optional[str], Optional[str]]:
    """Pull (blueprint_id, transition_id) from a transition filename stem.

    Supports both layouts:
      new: <transition_name>_<blueprint_id>_<transition_id>
      old: <blueprint_id>_<transition_name>_<transition_id>

    Returns (None, None) if neither shape matches.
    """
    # New layout: last two underscore-separated segments are numeric IDs
    tail = stem.rsplit('_', 2)
    if len(tail) == 3 and tail[1].isdigit() and tail[2].isdigit():
        return tail[1], tail[2]
    # Old layout: first segment is the blueprint id, last is transition id
    head = stem.split('_', 1)
    if len(head) >= 1 and head[0].isdigit():
        last = stem.rsplit('_', 1)
        trans_id = last[1] if len(last) == 2 and last[1].isdigit() else None
        return head[0], trans_id
    return None, None


class BlueprintAnalyzer:
    """Analyze blueprint transitions for field usage."""
    
    def __init__(self, rosetta: RosettaStone, tracker: UsageTracker):
        self.rosetta = rosetta
        self.tracker = tracker
        self.stats = {
            'blueprints_processed': 0,
            'transitions_processed': 0,
            'field_updates_found': 0,
            'entry_fields_found': 0,
            'criteria_fields_found': 0,
            'function_arg_reads_found': 0,
            'task_field_reads_found': 0,
            'convert_writes_found': 0,
            'convert_reads_found': 0,
            'unresolved_fields': 0,
        }
        self._unresolved: List[dict] = []
    
    def analyze_all(self, blueprints_dir: Path):
        """Analyze all blueprints and their transitions."""
        transitions_dir = blueprints_dir / 'transitions'

        if not transitions_dir.exists():
            logger.warning(f"No transitions directory at {transitions_dir}")
            return

        # Walk blueprint files once and collect:
        #   blueprint_names: {bp_id: bp_name}
        #   transition_calls: {transition_id: [function_calls]}  -- enriched data
        blueprint_names: Dict[str, str] = {}
        transition_calls: Dict[str, List[dict]] = {}
        for bp_file in blueprints_dir.glob("*.json"):
            if bp_file.name == 'blueprints_index.json':
                continue
            try:
                with open(bp_file, encoding='utf-8') as f:
                    bp_data = json.load(f)

                # Structure: {metadata: {Name, Id}, details: {TransitionsMeta: [...]}}
                metadata = bp_data.get('metadata', {})
                bp_id = str(metadata.get('Id', ''))
                bp_name = metadata.get('Name', '')

                if not bp_id or not bp_name:
                    # Fallback: try Processes array format
                    processes = bp_data.get('Processes', [])
                    for p in (processes if isinstance(processes, list) else [processes]):
                        pid = str(p.get('Id', ''))
                        pname = p.get('Name', '')
                        if pid:
                            blueprint_names[pid] = pname or bp_file.stem
                else:
                    blueprint_names[bp_id] = bp_name

                # Also try extracting from filename: Name_ID.json
                if not bp_id:
                    parts = bp_file.stem.rsplit('_', 1)
                    if len(parts) == 2 and parts[1].isdigit():
                        blueprint_names[parts[1]] = parts[0]

                # Index per-transition function_calls (added by the extractor's
                # process_blueprint_transitions enrichment). Keyed by transition_id.
                details = bp_data.get('details') or {}
                for tmeta in details.get('TransitionsMeta', []) or []:
                    tid = str(tmeta.get('TransitionId') or '')
                    calls = tmeta.get('function_calls') or []
                    if tid and calls:
                        transition_calls[tid] = calls

            except Exception as e:
                logger.debug(f"Couldn't parse blueprint file {bp_file.name}: {e}")

        # Process each transition file
        for trans_file in sorted(transitions_dir.glob("*.json")):
            try:
                with open(trans_file, encoding='utf-8') as f:
                    trans_data = json.load(f)

                bp_id_from_name, _ = parse_transition_filename(trans_file.stem)
                bp_id = bp_id_from_name or ''
                bp_name = blueprint_names.get(bp_id, bp_id or trans_file.stem)
                trans_name = trans_data.get('Name', trans_file.stem)
                module_raw = trans_data.get('Module', '')
                module = MODULE_MAP.get(module_raw, module_raw)

                source_label = f"{bp_name} > {trans_name}"

                trans_id = str(trans_data.get('Id') or '')
                calls = transition_calls.get(trans_id, [])

                self._analyze_transition(
                    trans_data, module, source_label, trans_file.stem, calls
                )
                self.stats['transitions_processed'] += 1

            except Exception as e:
                logger.error(f"Error processing {trans_file.name}: {e}")

        self.stats['blueprints_processed'] = len(blueprint_names)

        logger.info(f"Blueprint analysis complete: "
                     f"{self.stats['transitions_processed']} transitions, "
                     f"{self.stats['field_updates_found']} field updates, "
                     f"{self.stats['entry_fields_found']} entry fields, "
                     f"{self.stats.get('function_arg_reads_found', 0)} function-arg reads, "
                     f"{self.stats.get('task_field_reads_found', 0)} task reads, "
                     f"{self.stats.get('convert_writes_found', 0)} convert writes / "
                     f"{self.stats.get('convert_reads_found', 0)} convert reads, "
                     f"{self.stats['unresolved_fields']} unresolved")
    
    def _analyze_transition(self, trans: dict, module: str,
                            source_label: str, source_id: str,
                            function_calls: Optional[List[dict]] = None):
        """Analyze a single transition for field usage.

        function_calls is the enriched Actions.Deluge binding metadata from the
        blueprint file's TransitionsMeta[i].function_calls. May be empty/None.
        """

        # Build local column_name -> field mapping from FieldsMeta
        local_field_map = self._build_fieldsmeta_map(trans, module)

        # 1. DURING tab - Fields array (user manual entry)
        self._process_during_fields(trans, module, source_label, source_id, local_field_map)

        # 2. AFTER tab - Actions.Fieldupdate (automatic field updates)
        self._process_field_updates(trans, module, source_label, source_id, local_field_map)

        # 3. Criteria - fields used in transition conditions
        self._process_criteria(trans, module, source_label, source_id, local_field_map)

        # 4. Function argument bindings - fields passed INTO bound Deluge functions
        if function_calls:
            self._process_function_arguments(
                function_calls, module, source_label, source_id
            )

        # 5. Task actions - merge fields in Task.Name / description -> READ
        actions = trans.get('Actions') or {}
        tasks = actions.get('Task') or []
        if tasks:
            self._process_task_actions(tasks, module, source_label, source_id)

        # 6. Convert actions - field_mappings produce WRITE on target +
        #    READ if the source is a merge_field
        converts = actions.get('Convert') or []
        if converts:
            self._process_convert_actions(converts, module, source_label, source_id)
    
    def _build_fieldsmeta_map(self, trans: dict, module: str) -> Dict[str, str]:
        """
        Build field_id -> api_name mapping from FieldsMeta.
        
        FieldsMeta gives us column_name (Name) and field_id (Id).
        We cross-reference with Rosetta Stone to get api_name.
        """
        field_map = {}  # field_id -> api_name
        
        fields_meta = trans.get('FieldsMeta', {})
        for meta_key, meta_fields in fields_meta.items():
            if not isinstance(meta_fields, list):
                continue
            for fm in meta_fields:
                fid = str(fm.get('Id', ''))
                col_name = fm.get('Name', '')
                label = fm.get('Label', '')
                
                if not fid:
                    continue
                
                # Try to resolve via Rosetta Stone
                resolved = None
                if fid:
                    resolved = self.rosetta.resolve_by_id(fid)
                if not resolved and col_name:
                    resolved = self.rosetta.resolve(module, column_name=col_name)
                if not resolved and label:
                    resolved = self.rosetta.resolve(module, field_label=label)
                
                if resolved:
                    field_map[fid] = resolved.api_name
                else:
                    # Store column_name as fallback
                    field_map[fid] = col_name or label or fid
        
        return field_map
    
    def _process_during_fields(self, trans: dict, module: str,
                                source_label: str, source_id: str,
                                field_map: Dict[str, str]):
        """Process DURING tab fields (manual entry by user).
        
        DURING fields have structure:
          {"Type": "Field", "Id": "3193870000605817009", "Module": "Potentials",
           "IsNonMandatory": False, ...}
        No Label key - must resolve via field_map or Rosetta Stone by ID.
        """
        fields = trans.get('Fields', [])
        for f in fields:
            # Skip non-field entries (Type="Info" are just instruction text)
            if f.get('Type') != 'Field':
                continue
            
            fid = str(f.get('Id', ''))
            if not fid:
                continue
            
            # Resolve field name via local FieldsMeta map or Rosetta Stone
            api_name = field_map.get(fid)
            label = ''
            if not api_name:
                resolved = self.rosetta.resolve_by_id(fid)
                if resolved:
                    api_name = resolved.api_name
                    label = resolved.field_label
                else:
                    api_name = fid
                    self._log_unresolved(module, f"ID:{fid}", fid, source_label, "during_field")
            else:
                # Get the label from Rosetta for display
                resolved = self.rosetta.resolve(module, api_name=api_name)
                if resolved:
                    label = resolved.field_label
            
            is_mandatory = not f.get('IsNonMandatory', True)
            
            self.tracker.add_usage(FieldUsage(
                usage_type=UsageType.ENTRY,
                source_type=SourceType.BLUEPRINT,
                source_name=source_label,
                source_id=source_id,
                module=module,
                field_api_name=api_name,
                details={
                    'mandatory': is_mandatory,
                    'field_label': label,
                }
            ))
            self.stats['entry_fields_found'] += 1
    
    def _process_field_updates(self, trans: dict, module: str,
                                source_label: str, source_id: str,
                                field_map: Dict[str, str]):
        """Process AFTER tab field updates (automatic)."""
        actions = trans.get('Actions', {})
        field_updates = actions.get('Fieldupdate', [])
        
        for fu in field_updates:
            fid = str(fu.get('fieldId', ''))
            label = fu.get('fieldLabel', '')
            value = fu.get('fieldValue', '')
            actual_value = fu.get('actualValue', '')
            update_name = fu.get('Name', '')
            
            api_name = field_map.get(fid)
            if not api_name:
                resolved = self.rosetta.resolve(module, field_label=label)
                if resolved:
                    api_name = resolved.api_name
                else:
                    # Try by ID globally
                    resolved = self.rosetta.resolve_by_id(fid)
                    if resolved:
                        api_name = resolved.api_name
                    else:
                        api_name = label
                        self._log_unresolved(module, label, fid, source_label, "field_update")
            
            self.tracker.add_usage(FieldUsage(
                usage_type=UsageType.WRITE,
                source_type=SourceType.BLUEPRINT,
                source_name=source_label,
                source_id=source_id,
                module=module,
                field_api_name=api_name,
                details={
                    'value': value,
                    'actual_value': actual_value,
                    'update_name': update_name,
                    'field_label': label,
                }
            ))
            self.stats['field_updates_found'] += 1
    
    def _process_criteria(self, trans: dict, module: str,
                          source_label: str, source_id: str,
                          field_map: Dict[str, str]):
        """Process transition criteria (field evaluations)."""
        criteria_str = trans.get('CriteriaString', '')
        if not criteria_str or not criteria_str.strip():
            return
        
        # CriteriaString is a text-based condition, not structured.
        # We record it as a general read on the transition.
        # The actual field references would need parsing.
        # For now, log it as context.
        self.tracker.add_usage(FieldUsage(
            usage_type=UsageType.EVALUATE,
            source_type=SourceType.BLUEPRINT,
            source_name=source_label,
            source_id=source_id,
            module=module,
            field_api_name="_transition_criteria_",
            details={
                'criteria_string': criteria_str,
                'note': 'Unparsed transition criteria'
            }
        ))
    
    def _process_function_arguments(self, function_calls: List[dict],
                                    transition_module: str,
                                    source_label: str, source_id: str):
        """Record fields passed into bound Deluge functions as READ usage.

        Each function_call entry carries `arguments: [{name, type, value}]`.
        For entity-typed arguments whose value is a merge field like
        ``${!Deals.id}`` or ``${!Deals.Account_Name.Phone}``, the first segment
        is the source module (API name) and the second is the field. Lookup
        traversals (3+ segments) are recorded as a READ on the first segment;
        the full path is preserved in details.
        """
        for call in function_calls:
            func_name = call.get('function_api_name') or call.get('function_name') or ''
            args = call.get('arguments') or []
            for arg in args:
                arg_name = arg.get('name', '')
                arg_type = arg.get('type', '')
                value = arg.get('value', '') or ''
                if arg_type and arg_type.lower() != 'entity':
                    continue  # literals don't reference a field
                m = RE_MERGE_FIELD.search(value)
                if not m:
                    continue
                parts = m.group(1).split('.')
                if len(parts) < 2:
                    continue
                merge_module = parts[0]
                merge_field = parts[1]
                lookup_path = '.'.join(parts[1:]) if len(parts) > 2 else None

                # Try to resolve via rosetta to canonicalize the api_name; if
                # the field can't be resolved (cross-module lookup, system
                # token, etc.) fall back to the raw token.
                resolved = self.rosetta.resolve(merge_module, api_name=merge_field)
                api_name = resolved.api_name if resolved else merge_field
                label = resolved.field_label if resolved else ''

                self.tracker.add_usage(FieldUsage(
                    usage_type=UsageType.READ,
                    source_type=SourceType.BLUEPRINT,
                    source_name=source_label,
                    source_id=source_id,
                    module=merge_module,
                    field_api_name=api_name,
                    details={
                        'function_name': func_name,
                        'arg_name': arg_name,
                        'merge_field': value,
                        'lookup_path': lookup_path,
                        'transition_module': transition_module,
                        'field_label': label,
                    }
                ))
                self.stats['function_arg_reads_found'] += 1

    def _resolve_field_token(self, module: str, token: str
                             ) -> Tuple[str, str, Optional[str]]:
        """Resolve a merge-field token ("Last Name" / "Last_Name" / "Account_Name.Phone").

        Returns (api_name, field_label, lookup_path). Falls back to the raw
        token when rosetta can't resolve.
        """
        parts = [p.strip() for p in token.split('.', 1)]
        head = parts[0]
        lookup_path = parts[1] if len(parts) == 2 else None
        # Try api_name first, then label (Zoho merge tokens accept either form)
        resolved = self.rosetta.resolve(module, api_name=head)
        if not resolved:
            resolved = self.rosetta.resolve(module, field_label=head)
        if resolved:
            return resolved.api_name, resolved.field_label, lookup_path
        return head, '', lookup_path

    def _process_task_actions(self, tasks: List[dict], transition_module: str,
                              source_label: str, source_id: str):
        """Scan Task.Name / description / dueDate for ${Module.Field} READs.

        Workflow-style merge tokens (no "!" prefix) — different syntax from the
        Deluge bindings handled in _process_function_arguments.
        """
        for task in tasks:
            task_name = task.get('Name') or ''
            task_id = str(task.get('Id') or '')
            for source_text, where in (
                (task_name, 'Task.Name'),
                (task.get('description') or '', 'Task.description'),
            ):
                if not source_text:
                    continue
                for m in RE_WF_MERGE_FIELD.finditer(source_text):
                    merge_module = m.group(1)
                    if merge_module in WF_SYSTEM_TOKENS:
                        continue
                    raw_field = m.group(2).strip()
                    api_name, label, lookup_path = self._resolve_field_token(
                        merge_module, raw_field
                    )
                    self.tracker.add_usage(FieldUsage(
                        usage_type=UsageType.READ,
                        source_type=SourceType.BLUEPRINT,
                        source_name=source_label,
                        source_id=source_id,
                        module=merge_module,
                        field_api_name=api_name,
                        details={
                            'task_name': task_name,
                            'task_id': task_id,
                            'merge_field': m.group(0),
                            'where': where,
                            'lookup_path': lookup_path,
                            'transition_module': transition_module,
                            'field_label': label,
                        }
                    ))
                    self.stats['task_field_reads_found'] += 1

    def _process_convert_actions(self, converts: List[dict],
                                 transition_module: str,
                                 source_label: str, source_id: str):
        """Walk Actions.Convert[].field_mappings -- target = WRITE, source = READ.

        Each mapping has:
          field.api_name / field.id -- target field on the convert-target module
          type -- merge_field | execution_time | static | (others)
          value -- depends on type; merge_field carries ${!Module.Field}
        """
        for cv in converts:
            convert_name = cv.get('name') or ''
            convert_id = str(cv.get('id') or '')
            for mapping in cv.get('field_mappings') or []:
                target = mapping.get('field') or {}
                target_api = target.get('api_name') or ''
                target_id = str(target.get('id') or '')
                # Resolve target module via rosetta by field id; if we can't,
                # fall back to Deals (the typical convert target when
                # create_deal is true).
                target_module = transition_module
                if target_id:
                    r = self.rosetta.resolve_by_id(target_id)
                    if r:
                        target_module = r.module
                        target_api = r.api_name or target_api
                    elif cv.get('create_deal'):
                        target_module = 'Deals'

                mtype = mapping.get('type') or ''
                value = mapping.get('value')
                value_repr = value if isinstance(value, str) else json.dumps(value)

                # WRITE on the target
                self.tracker.add_usage(FieldUsage(
                    usage_type=UsageType.WRITE,
                    source_type=SourceType.BLUEPRINT,
                    source_name=source_label,
                    source_id=source_id,
                    module=target_module,
                    field_api_name=target_api,
                    details={
                        'convert_action': convert_name,
                        'convert_id': convert_id,
                        'mapping_type': mtype,
                        'value': value_repr,
                        'transition_module': transition_module,
                    }
                ))
                self.stats['convert_writes_found'] += 1

                # If the source is a merge field, also record a READ
                if mtype == 'merge_field' and isinstance(value, str):
                    mm = RE_MERGE_FIELD.search(value)
                    if mm:
                        parts = mm.group(1).split('.')
                        if len(parts) >= 2:
                            src_module = parts[0]
                            src_field = parts[1]
                            lookup_path = '.'.join(parts[1:]) if len(parts) > 2 else None
                            r = self.rosetta.resolve(src_module, api_name=src_field)
                            api_name = r.api_name if r else src_field
                            label = r.field_label if r else ''
                            self.tracker.add_usage(FieldUsage(
                                usage_type=UsageType.READ,
                                source_type=SourceType.BLUEPRINT,
                                source_name=source_label,
                                source_id=source_id,
                                module=src_module,
                                field_api_name=api_name,
                                details={
                                    'convert_action': convert_name,
                                    'convert_id': convert_id,
                                    'merge_field': value,
                                    'target_module': target_module,
                                    'target_field': target_api,
                                    'lookup_path': lookup_path,
                                    'field_label': label,
                                }
                            ))
                            self.stats['convert_reads_found'] += 1

    def _log_unresolved(self, module: str, label: str, field_id: str,
                        source: str, context: str):
        self.stats['unresolved_fields'] += 1
        self._unresolved.append({
            'module': module,
            'label': label,
            'field_id': field_id,
            'source': source,
            'context': context,
        })
    
    def get_function_references(self, blueprints_dir: Path) -> List[dict]:
        """
        Extract Deluge function references from blueprints.
        
        Returns list of {function_name, function_id, blueprint, transition}
        """
        refs = []
        transitions_dir = blueprints_dir / 'transitions'
        
        if not transitions_dir.exists():
            return refs
        
        for trans_file in sorted(transitions_dir.glob("*.json")):
            try:
                with open(trans_file, encoding='utf-8') as f:
                    trans = json.load(f)
                
                actions = trans.get('Actions', {})
                deluge_refs = actions.get('Deluge', [])
                
                for d in deluge_refs:
                    refs.append({
                        'function_name': d.get('Name', ''),
                        'function_id': str(d.get('Id', '')),
                        'transition': trans.get('Name', ''),
                        'transition_file': trans_file.name,
                        'module': trans.get('Module', ''),
                    })
            except Exception:
                pass
        
        return refs
