"""
Recruit Blueprint Analyzer

Extracts field usage from Recruit blueprint data:
  - Field.Name (status field) -> ENTRY usage (user interacts with during transitions)
  - TransitionsMeta[] -> EVALUATE usage on status field (transition evaluates current status)
  - CriteriaString -> EVALUATE usage (blueprint-level entry criteria)

Recruit blueprints differ from CRM blueprints:
  - Flat top-level structure (no metadata/details wrapper)
  - TransitionsMeta embedded directly (no separate transition files)
  - Field updates and criteria live at the blueprint level, not per-transition
"""
import json
import logging
from pathlib import Path
from typing import Dict, List

from ..rosetta import RosettaStone
from ..usage import FieldUsage, UsageType, SourceType, UsageTracker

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


class RecruitBlueprintAnalyzer:
    """Analyze Recruit blueprint data for field usage."""

    def __init__(self, rosetta: RosettaStone, tracker: UsageTracker):
        self.rosetta = rosetta
        self.tracker = tracker
        self.stats = {
            'blueprints_processed': 0,
            'transitions_found': 0,
            'entry_fields_found': 0,
            'criteria_found': 0,
        }

    def analyze_all(self, blueprints_dir: Path):
        """Analyze all recruit blueprints in the detail/ subdirectory."""
        detail_dir = blueprints_dir / 'detail'

        if not detail_dir.exists():
            logger.warning(f"No detail directory at {detail_dir}")
            return

        for bp_file in sorted(detail_dir.glob("*.json")):
            try:
                with open(bp_file, encoding='utf-8') as f:
                    bp_data = json.load(f)

                self._analyze_blueprint(bp_data, bp_file)
                self.stats['blueprints_processed'] += 1

            except Exception as e:
                logger.error(f"Error processing recruit blueprint {bp_file.name}: {e}")

        logger.info(
            f"Recruit blueprint analysis complete: "
            f"{self.stats['blueprints_processed']} blueprints, "
            f"{self.stats['transitions_found']} transitions, "
            f"{self.stats['entry_fields_found']} entry fields, "
            f"{self.stats['criteria_found']} criteria"
        )

    def _analyze_blueprint(self, bp: dict, bp_file: Path):
        """Analyze a single recruit blueprint."""
        bp_name = bp.get('Name', bp_file.stem)
        bp_id = str(bp.get('Id', ''))
        module_raw = bp.get('Module', bp.get('Tab', {}).get('Name', ''))
        module = MODULE_MAP.get(module_raw, module_raw)

        if not module:
            logger.debug(f"No module for recruit blueprint {bp_name}, skipping")
            return

        # The status field this blueprint tracks
        field_info = bp.get('Field', {})
        status_field_name = field_info.get('Name', '')
        status_field_id = str(field_info.get('Id', ''))
        status_field_column = field_info.get('Column', '')

        # Resolve the status field to an api_name
        status_api_name = self._resolve_field(
            module, status_field_name, status_field_id, status_field_column
        )

        if status_api_name:
            # The status field is an ENTRY field - users set it during transitions
            self.tracker.add_usage(FieldUsage(
                usage_type=UsageType.ENTRY,
                source_type=SourceType.BLUEPRINT,
                source_name=f"Recruit BP: {bp_name}",
                source_id=bp_id,
                module=module,
                field_api_name=status_api_name,
                source_product="recruit",
                details={
                    'field_label': status_field_name,
                    'blueprint_status': bp.get('ProcessStatus', ''),
                    'note': 'Status field tracked by recruit blueprint',
                }
            ))
            self.stats['entry_fields_found'] += 1

        # Process transitions - each evaluates the current status value
        transitions = bp.get('TransitionsMeta', [])
        for trans in transitions:
            trans_name = trans.get('Name', '')
            trans_id = str(trans.get('TransitionId', ''))

            if status_api_name:
                self.tracker.add_usage(FieldUsage(
                    usage_type=UsageType.EVALUATE,
                    source_type=SourceType.BLUEPRINT,
                    source_name=f"Recruit BP: {bp_name} > {trans_name}",
                    source_id=trans_id or bp_id,
                    module=module,
                    field_api_name=status_api_name,
                    source_product="recruit",
                    details={
                        'transition': trans_name,
                        'source_state_id': str(trans.get('SourceId', '')),
                        'target_state_id': str(trans.get('TargetId', '')),
                    }
                ))

            self.stats['transitions_found'] += 1

        # Blueprint-level criteria
        criteria_str = bp.get('CriteriaString', '')
        if criteria_str and criteria_str.strip():
            self.tracker.add_usage(FieldUsage(
                usage_type=UsageType.EVALUATE,
                source_type=SourceType.BLUEPRINT,
                source_name=f"Recruit BP: {bp_name}",
                source_id=bp_id,
                module=module,
                field_api_name="_blueprint_criteria_",
                source_product="recruit",
                details={
                    'criteria_string': criteria_str,
                    'note': 'Recruit blueprint entry criteria',
                }
            ))
            self.stats['criteria_found'] += 1

    def _resolve_field(self, module: str, field_name: str,
                       field_id: str, column_name: str) -> str:
        """Resolve a field to its api_name using Rosetta Stone."""
        if field_id:
            resolved = self.rosetta.resolve_by_id(field_id)
            if resolved:
                return resolved.api_name

        if field_name:
            resolved = self.rosetta.resolve(module, field_label=field_name)
            if resolved:
                return resolved.api_name

        if column_name:
            resolved = self.rosetta.resolve(module, column_name=column_name)
            if resolved:
                return resolved.api_name

        # Fallback: use field_name or column_name as-is
        return field_name or column_name or ''
