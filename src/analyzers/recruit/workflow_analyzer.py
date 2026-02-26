"""
Recruit Workflow Analyzer

Extracts field usage from Recruit workflow rules:
  - trigger.trigger_fields[] -> EVALUATE usage (fields that trigger the workflow)
  - conditions[].criteria[] -> EVALUATE usage (field tested in conditions)
  - instant_actions.field_updates[] -> WRITE usage (field value set)
  - scheduled_actions[].actions.field_updates[] -> WRITE usage (delayed field updates)
  - functions references -> tracked for cross-referencing

Recruit workflows differ from CRM workflows:
  - module_api is a string (not an object with api_name)
  - criteria[] is a flat array (not nested group structure)
  - api_name is dot-prefixed: "Leads.Field_Name" -> needs module prefix stripped
  - instant_actions is a dict: {field_updates: [], functions: [], alerts: [], webhooks: []}
"""
import json
import logging
from pathlib import Path
from typing import List, Dict, Any

from ..rosetta import RosettaStone
from ..usage import FieldUsage, UsageType, SourceType, UsageTracker

logger = logging.getLogger(__name__)


class RecruitWorkflowAnalyzer:
    """Analyze Recruit workflow rules for field usage."""

    def __init__(self, rosetta: RosettaStone, tracker: UsageTracker):
        self.rosetta = rosetta
        self.tracker = tracker
        self.stats = {
            'workflows_processed': 0,
            'criteria_evaluations': 0,
            'trigger_fields': 0,
            'field_writes': 0,
            'function_refs': 0,
        }

    def analyze_all(self, workflows_dir: Path):
        """Analyze all recruit workflow files."""
        for wf_file in sorted(workflows_dir.glob("*.json")):
            if wf_file.name in ('recruit_workflows_index.json', 'FAILED_EXTRACTIONS.txt'):
                continue

            try:
                with open(wf_file, encoding='utf-8') as f:
                    wf_data = json.load(f)

                self._analyze_workflow(wf_data, wf_file)
                self.stats['workflows_processed'] += 1

            except Exception as e:
                logger.error(f"Error processing recruit workflow {wf_file.name}: {e}")

        logger.info(
            f"Recruit workflow analysis complete: "
            f"{self.stats['workflows_processed']} workflows, "
            f"{self.stats['criteria_evaluations']} criteria evaluations, "
            f"{self.stats['trigger_fields']} trigger fields, "
            f"{self.stats['field_writes']} field writes, "
            f"{self.stats['function_refs']} function refs"
        )

    def _analyze_workflow(self, wf: dict, wf_file: Path):
        """Analyze a single recruit workflow."""
        wf_name = wf.get('rule_name', wf_file.stem)
        wf_id = str(wf.get('rule_id', ''))
        module = wf.get('module_api', '')

        if not module:
            logger.debug(f"No module for recruit workflow {wf_name}, skipping")
            return

        source_label = f"Recruit WF: {wf_name}"

        # 1. Trigger fields - fields that fire the workflow
        trigger = wf.get('trigger', {})
        for tf in trigger.get('trigger_fields', []):
            field_label = tf.get('field_label', '')
            field_id = str(tf.get('field_id', ''))

            api_name = self._resolve_field(module, field_label, field_id)
            if api_name:
                self.tracker.add_usage(FieldUsage(
                    usage_type=UsageType.EVALUATE,
                    source_type=SourceType.WORKFLOW,
                    source_name=source_label,
                    source_id=wf_id,
                    module=module,
                    field_api_name=api_name,
                    source_product="recruit",
                    details={
                        'trigger_type': trigger.get('type_label', ''),
                        'field_label': field_label,
                        'note': 'Workflow trigger field',
                    }
                ))
                self.stats['trigger_fields'] += 1

        # 2. Process each condition block
        for condition in wf.get('conditions', []):
            cond_num = condition.get('condition_number', 0)
            cond_source = f"{source_label} (cond {cond_num})"

            # Criteria - array that may contain dicts, "and"/"or" strings, or nested lists
            criteria = condition.get('criteria') or []
            self._process_criteria_list(criteria, module, cond_source, wf_id)

        # 3. Instant actions (top-level in recruit workflows)
        instant = wf.get('instant_actions', {})
        if isinstance(instant, dict):
            self._process_actions(instant, module, source_label, wf_id)

        # 4. Scheduled actions
        for sched in wf.get('scheduled_actions', []):
            actions = sched.get('actions', {})
            timing = sched.get('timing', {})
            timing_label = timing.get('label', '')
            sched_source = f"{source_label} (after {timing_label})" if timing_label else source_label
            if isinstance(actions, dict):
                self._process_actions(actions, module, sched_source, wf_id)

    def _process_criteria_list(self, criteria: list, module: str,
                               source_label: str, source_id: str):
        """Recursively process criteria array, handling nested lists and string operators."""
        for item in criteria:
            if isinstance(item, dict):
                self._process_criterion(item, module, source_label, source_id)
            elif isinstance(item, list):
                self._process_criteria_list(item, module, source_label, source_id)
            # Skip string operators like "and", "or"

    def _process_criterion(self, criterion: dict, module: str,
                           source_label: str, source_id: str):
        """Process a single criteria entry (flat structure)."""
        raw_api_name = criterion.get('api_name', '')
        field_label = criterion.get('field_label', '')
        comparator = criterion.get('comparator', '')
        value = criterion.get('value', '')

        # Strip module prefix: "Leads.Field_Name" -> "Field_Name"
        api_name = raw_api_name
        if '.' in raw_api_name:
            api_name = raw_api_name.split('.', 1)[1]

        if not api_name:
            return

        self.tracker.add_usage(FieldUsage(
            usage_type=UsageType.EVALUATE,
            source_type=SourceType.WORKFLOW,
            source_name=source_label,
            source_id=source_id,
            module=module,
            field_api_name=api_name,
            source_product="recruit",
            details={
                'comparator': comparator,
                'value': value,
                'field_label': field_label,
            }
        ))
        self.stats['criteria_evaluations'] += 1

    def _process_actions(self, actions: dict, module: str,
                         source_label: str, source_id: str):
        """Process an actions dict: {field_updates: [], functions: [], ...}."""
        # Field updates -> WRITE
        for fu in actions.get('field_updates', []):
            self._process_field_update(fu, module, source_label, source_id)

        # Function references -> count for stats
        for func in actions.get('functions', []):
            self.stats['function_refs'] += 1

    def _process_field_update(self, fu: dict, module: str,
                              source_label: str, source_id: str):
        """Process a field update action."""
        field_name = fu.get('name', fu.get('field_name', ''))
        field_id = str(fu.get('id', fu.get('field_id', '')))
        value = fu.get('value', '')

        api_name = self._resolve_field(module, field_name, field_id)
        if not api_name:
            return

        self.tracker.add_usage(FieldUsage(
            usage_type=UsageType.WRITE,
            source_type=SourceType.WORKFLOW,
            source_name=source_label,
            source_id=source_id,
            module=module,
            field_api_name=api_name,
            source_product="recruit",
            details={
                'value': value,
                'field_label': field_name,
            }
        ))
        self.stats['field_writes'] += 1

    def _resolve_field(self, module: str, field_label: str,
                       field_id: str) -> str:
        """Resolve a field to its api_name using Rosetta Stone."""
        if field_id:
            resolved = self.rosetta.resolve_by_id(field_id)
            if resolved:
                return resolved.api_name

        if field_label:
            resolved = self.rosetta.resolve(module, field_label=field_label)
            if resolved:
                return resolved.api_name

        # Fallback: use field_label as-is
        return field_label or ''

    def get_function_references(self, workflows_dir: Path) -> List[dict]:
        """Extract function names referenced by recruit workflows."""
        refs = []

        for wf_file in sorted(workflows_dir.glob("*.json")):
            if wf_file.name in ('recruit_workflows_index.json', 'FAILED_EXTRACTIONS.txt'):
                continue

            try:
                with open(wf_file, encoding='utf-8') as f:
                    wf_data = json.load(f)

                wf_name = wf_data.get('rule_name', '')
                module = wf_data.get('module_api', '')

                # Instant actions
                instant = wf_data.get('instant_actions', {})
                if isinstance(instant, dict):
                    for func in instant.get('functions', []):
                        refs.append({
                            'function_name': func.get('name', ''),
                            'function_id': str(func.get('id', '')),
                            'workflow': wf_name,
                            'module': module,
                        })

                # Scheduled actions
                for sched in wf_data.get('scheduled_actions', []):
                    actions = sched.get('actions', {})
                    if isinstance(actions, dict):
                        for func in actions.get('functions', []):
                            refs.append({
                                'function_name': func.get('name', ''),
                                'function_id': str(func.get('id', '')),
                                'workflow': wf_name,
                                'module': module,
                            })

            except Exception:
                pass

        return refs
