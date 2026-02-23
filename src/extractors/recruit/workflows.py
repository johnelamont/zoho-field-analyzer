"""
Zoho Recruit Workflows Extractor
Extracts workflow rules from Zoho Recruit via HTML parsing.

Two-step pipeline:
  Step 1: GET WorkFlowRule.do?step=showAllRules (returns HTML)
          Parse HTML to extract all workflow rule IDs and summary metadata
  Step 2: GET WorkFlowRule.do?step=editRule&ruleId={id} (returns HTML)
          Parse HTML to extract full rule details (triggers, conditions, actions)

Credentials: Recruit uses recruit.zoho.com cookies (separate from CRM).
  Capture cURL from Recruit DevTools (WorkFlowRule.do), save as:
    python save_curl.py blades-recruit
"""
from pathlib import Path
from typing import Dict, Any, List, Optional
import logging
import time
import re
import json
from html import unescape

from ..base import BaseExtractor
from ...api.zoho_client import ZohoAPIClient

logger = logging.getLogger(__name__)

# Trigger type mapping (from Zoho's internal codes)
TRIGGER_MAP = {
    '1': 'Create',
    '2': 'Edit',
    '3': 'Field Update',
    '4': 'Delete',
    '0': 'Create or Edit',
    '21': 'On candidate applying for a job',
    '22': 'Change status of job opening',
}


class RecruitWorkflowsExtractor(BaseExtractor):
    """Extract workflow rules from Zoho Recruit"""

    def __init__(self, client: ZohoAPIClient, output_dir: Path, client_name: str,
                 org_id: Optional[str] = None,
                 rate_limit_config: Optional[Dict[str, Any]] = None):
        super().__init__(client, output_dir, client_name)
        self.workflows_dir = output_dir / 'recruit_workflows'
        self.workflows_dir.mkdir(exist_ok=True)

        if org_id:
            self.org_id = org_id
        else:
            self.org_id = getattr(client, 'org_id', None)
            if not self.org_id:
                logger.warning("No org_id provided - will try to extract from responses")

        self.base_url = f'https://recruit.zoho.com/recruit/org{self.org_id}' if self.org_id else None

        # Rate limiting
        self.rate_limit_config = rate_limit_config or {}
        self.base_delay = self.rate_limit_config.get('base_delay', 1.0)
        cooldown_cfg = self.rate_limit_config.get('cooldown', {})
        self.cooldown_enabled = cooldown_cfg.get('enabled', False)
        self.cooldown_after = cooldown_cfg.get('after_requests', 50)
        self.cooldown_duration = cooldown_cfg.get('duration', 60)
        self.request_count = 0

    def get_extractor_name(self) -> str:
        return "recruit_workflows"

    # =========================================================================
    # Rate limiting
    # =========================================================================

    def _pace(self):
        """Apply rate limiting between requests."""
        self.request_count += 1
        if self.cooldown_enabled and self.request_count % self.cooldown_after == 0:
            logger.info(f"  Cooldown: pausing {self.cooldown_duration}s after {self.request_count} requests...")
            time.sleep(self.cooldown_duration)
        elif self.base_delay > 0:
            time.sleep(self.base_delay)

    # =========================================================================
    # HTTP methods
    # =========================================================================

    def fetch_workflow_list(self) -> Optional[str]:
        """Fetch the workflow rules list page HTML."""
        if not self.base_url:
            logger.error("Cannot fetch workflow list - no org_id configured")
            return None

        url = f"{self.base_url}/WorkFlowRule.do"
        params = {'step': 'showAllRules'}
        referer = f"{self.base_url}/ShowSetup.do?tab=automate&subTab=workflow"
        headers = {'referer': referer}

        try:
            response = self.client.session.get(url, params=params, headers=headers)
            if response.status_code != 200:
                logger.error(f"Failed to fetch workflow list: {response.status_code}")
                return None
            return response.text
        except Exception as e:
            logger.error(f"Exception fetching workflow list: {e}")
            return None

    def fetch_workflow_detail(self, rule_id: str) -> Optional[str]:
        """Fetch the detail HTML for a single workflow rule."""
        if not self.base_url:
            return None

        url = f"{self.base_url}/WorkFlowRule.do"
        params = {'step': 'editRule', 'ruleId': rule_id}
        referer = f"{self.base_url}/ShowSetup.do?tab=automate&subTab=workflow&step=showRule&ruleId={rule_id}"
        headers = {'referer': referer}

        try:
            response = self.client.session.get(url, params=params, headers=headers)
            if response.status_code != 200:
                logger.warning(f"    Failed to fetch rule {rule_id}: {response.status_code}")
                return None

            text = response.text
            # Detect Zoho error pages
            if 'ruleName_span' not in text and len(text) < 500:
                logger.warning(f"    Error page returned for rule {rule_id} ({len(text)} bytes)")
                return None

            return text
        except Exception as e:
            logger.warning(f"    Exception fetching rule {rule_id}: {e}")
            return None

    # =========================================================================
    # HTML parsers (inlined from standalone scripts)
    # =========================================================================

    def parse_workflow_list(self, html_content: str) -> Dict[str, Any]:
        """
        Parse the workflow rules list page.

        Returns:
            {
                'module_map': { 'Potentials': 'Job Openings', ... },
                'workflows': [ { ... }, ... ]
            }
        """
        result = {
            'module_map': {},
            'workflows': [],
        }

        # Module mapping from the dropdown
        skip_values = ('All', 'Active', 'InActive', 'Create', 'Edit', 'Delete',
                       'Field update', 'Create or Edit', 'Change status')
        for m in re.finditer(
            r"<option\s+value='([^']+)'>([^<]+)</option>",
            html_content
        ):
            api_name = m.group(1)
            display_name = m.group(2).strip()
            if api_name not in skip_values:
                result['module_map'][api_name] = display_name

        # Workflow rows
        for block_match in re.finditer(
            r'<div\s+data-module="([^"]+)"\s+data-status="([^"]+)"[^>]*class="wf_ui_slide[^"]*"[^>]*id="home_\d+">(.*?)</tr>\s*</table>\s*</div>\s*</div>',
            html_content, re.DOTALL
        ):
            module_api = block_match.group(1)
            status = block_match.group(2)
            block = block_match.group(3)

            wf = {
                'module_api': module_api,
                'module_display': result['module_map'].get(module_api, module_api),
                'status': status,
                'rule_id': None,
                'rule_name': None,
                'trigger_type': None,
                'created_by': None,
                'created_on': None,
                'last_modified_by': None,
                'last_modified_on': None,
                'action_counts': {},
            }

            # Rule ID
            id_match = re.search(r'id="(\d+)Row"', block)
            if id_match:
                wf['rule_id'] = id_match.group(1)

            # Rule name from tooltip JSON
            name_match = re.search(r'workflow\.showCreatedBy\([^{]*(\{[^}]+\})', block)
            if name_match:
                try:
                    meta = json.loads(unescape(name_match.group(1)))
                    wf['rule_name'] = meta.get('ruleName')
                    wf['created_by'] = meta.get('createdBy')
                    wf['created_on'] = meta.get('createdOn')
                except json.JSONDecodeError:
                    pass

            # Fallback rule name
            if not wf['rule_name']:
                name_fallback = re.search(r'class="wf_reodr[^"]*"[^>]*>([^<]+)', block)
                if name_fallback:
                    wf['rule_name'] = name_fallback.group(1).strip()

            # Trigger type
            trigger_match = re.search(r'<td width="10%"[^>]*>\s*<div[^>]*title="([^"]+)"', block)
            if trigger_match:
                wf['trigger_type'] = trigger_match.group(1)

            # Action counts
            action_match = re.search(r'workflow\.showActionCount\([^{]*(\{[^}]+\})', block)
            if action_match:
                try:
                    wf['action_counts'] = json.loads(unescape(action_match.group(1)))
                except json.JSONDecodeError:
                    pass

            # Last modified
            mod_match = re.search(
                r'class="lastModifiedTimeDiv[^"]*"[^>]*onmouseover="crmui\.toolTip_show\(this,\'center\',\'([^\']+)\'\)',
                block
            )
            if mod_match:
                wf['last_modified_by'] = mod_match.group(1)

            mod_date = re.search(r'class="color_9 modtime[^"]*">([^<]+)</span>', block)
            if mod_date:
                wf['last_modified_on'] = mod_date.group(1).strip()

            result['workflows'].append(wf)

        return result

    def parse_workflow_detail(self, html_content: str) -> Dict[str, Any]:
        """
        Parse a workflow rule detail HTML page into structured data.

        Extracts: rule metadata, trigger config, conditions, instant actions,
        scheduled actions.
        """
        result = {
            'rule_name': None,
            'rule_id': None,
            'module_display': None,
            'module_api': None,
            'status': 'active',
            'description': None,
            'trigger': {
                'type': None,
                'type_label': None,
                'trigger_fields': [],
            },
            'conditions': [],
            'instant_actions': {
                'alerts': [],
                'field_updates': [],
                'functions': [],
                'webhooks': [],
            },
            'scheduled_actions': [],
        }

        # Rule name
        m = re.search(r'id="ruleName_span"[^>]*>([^<]+)</span>', html_content)
        if m:
            result['rule_name'] = m.group(1).strip()

        # Rule ID
        m = re.search(r'id="ruleId"\s+name="ruleId"\s+value="(\d+)"', html_content)
        if m:
            result['rule_id'] = m.group(1)

        # Module display name
        m = re.search(r'id="moduleName">&#64;&nbsp;([^<]+)</div>', html_content)
        if m:
            result['module_display'] = unescape(m.group(1).strip())

        # Module API name
        m = re.search(r'id="wfModule"\s+name="wfModule"\s+value="([^"]+)"', html_content)
        if m:
            result['module_api'] = m.group(1)

        # Status
        m = re.search(r'id="activeStatus"[^>]*class="hide onOffcb (active|inactive)"(\s+checked)?', html_content)
        if m:
            result['status'] = m.group(1)

        # Description
        m = re.search(r'id="ruleDesc_span"[^>]*>([^<]+)</div>', html_content)
        if m:
            desc = m.group(1).strip()
            if desc:
                result['description'] = desc

        # Trigger type
        m = re.search(r'<input[^>]*name="newRecordOnly"[^>]*CHECKED[^>]*value="(\d+)"', html_content)
        if not m:
            m = re.search(r'<input[^>]*CHECKED[^>]*name="newRecordOnly"[^>]*value="(\d+)"', html_content)
        if m:
            trigger_val = m.group(1)
            result['trigger']['type'] = trigger_val
            result['trigger']['type_label'] = TRIGGER_MAP.get(trigger_val, f'Unknown ({trigger_val})')

        # Trigger fields (for Field Update trigger)
        if result['trigger']['type'] == '3':
            for fm in re.finditer(
                r'id="WFTriggerFieldId\d+"[^>]*>.*?<option\s+selected\s+value="(\d+)"\s+data-val="([^"]+)"',
                html_content, re.DOTALL
            ):
                result['trigger']['trigger_fields'].append({
                    'field_id': fm.group(1),
                    'field_label': unescape(fm.group(2)),
                })

        # Conditions
        for cond_match in re.finditer(
            r'id="wfCriteriaAction_(\d+)"[^>]*ruleId=\'([^\']+)\'',
            html_content
        ):
            cond_num = cond_match.group(1)
            cond_rule_id = cond_match.group(2)

            condition = {
                'condition_number': int(cond_num),
                'rule_id': cond_rule_id,
                'criteria_type': 'all_records',
                'criteria': None,
                'cross_criteria': None,
                'execution': 'first_time',
            }

            # All records vs filtered
            if re.search(rf'id="allRecords_{cond_num}"\s+checked', html_content):
                condition['criteria_type'] = 'all_records'
            else:
                condition['criteria_type'] = 'filtered'

            # Primary criteria
            cm = re.search(rf'id="critEditorDIV_{cond_num}"\s+data-criteria="([^"]*)"', html_content)
            if cm:
                criteria_json = self._extract_criteria_json(cm.group(1))
                if criteria_json and 'criteriaJSON' in criteria_json:
                    condition['criteria'] = criteria_json['criteriaJSON']
                    condition['criteria_type'] = 'filtered'

            # Cross-module criteria
            cm2 = re.search(rf'id="critEditorDIV2_{cond_num}"\s+data-criteria="([^"]*)"', html_content)
            if cm2:
                cross_json = self._extract_criteria_json(cm2.group(1))
                if cross_json and 'crosscriteriaJSON' in cross_json:
                    condition['cross_criteria'] = cross_json['crosscriteriaJSON']

            # Execution frequency
            if re.search(rf'id="execCritMatch1_{cond_num}"\s+value="no"\s+checked', html_content):
                condition['execution'] = 'every_time'

            result['conditions'].append(condition)

        # Instant actions: functions
        for fm in re.finditer(
            r'id="delugeValue_(\d+)"\s+temp="false"\s*>([^<]+)</span>',
            html_content
        ):
            result['instant_actions']['functions'].append({
                'id': fm.group(1),
                'name': fm.group(2).strip(),
            })

        # Instant actions: field updates
        for fm in re.finditer(
            r'id="updateValue_(\d+)"\s+temp="false"\s*>([^<]+)</span>',
            html_content
        ):
            result['instant_actions']['field_updates'].append({
                'id': fm.group(1),
                'name': fm.group(2).strip(),
            })

        # Instant actions: alerts (NOT prefixed with N_)
        for fm in re.finditer(
            r'id="alertValue_(?!\d+_)(\d+)"\s+temp="false"\s*>(.*?)</span>\s*</a>',
            html_content, re.DOTALL
        ):
            text = re.sub(r'<[^>]+>', '', fm.group(2)).strip()
            if text:
                result['instant_actions']['alerts'].append({
                    'id': fm.group(1),
                    'name': text,
                })

        # Instant actions: webhooks
        for fm in re.finditer(
            r'id="hookValue_(\d+)"\s+temp="false"\s*>([^<]+)</span>',
            html_content
        ):
            result['instant_actions']['webhooks'].append({
                'id': fm.group(1),
                'name': fm.group(2).strip(),
            })

        # Scheduled actions
        for tm in re.finditer(
            r'id="wf_dy_\d+_(\d+)"\s+data-val="(\d+)"',
            html_content
        ):
            trigger_num = tm.group(1)
            time_val = tm.group(2)
            if not time_val:
                continue

            unit_match = re.search(
                rf'id="wf_DH_\d+_{trigger_num}"\s+data-val="([^"]+)"',
                html_content
            )
            time_unit = unit_match.group(1) if unit_match else 'unknown'

            scheduled = {
                'trigger_number': int(trigger_num),
                'timing': {
                    'value': int(time_val),
                    'unit': time_unit,
                    'label': f"{time_val} {time_unit}",
                },
                'actions': {
                    'alerts': [],
                    'field_updates': [],
                    'functions': [],
                    'webhooks': [],
                }
            }

            # Scheduled functions
            for fm in re.finditer(
                rf'id="delugeValue_{trigger_num}_(\d+)"\s+temp="false"\s*>([^<]+)</span>',
                html_content
            ):
                scheduled['actions']['functions'].append({
                    'id': fm.group(1),
                    'name': fm.group(2).strip(),
                })

            # Scheduled field updates
            for fm in re.finditer(
                rf'id="updateValue_{trigger_num}_(\d+)"\s+temp="false"\s*>([^<]+)</span>',
                html_content
            ):
                scheduled['actions']['field_updates'].append({
                    'id': fm.group(1),
                    'name': fm.group(2).strip(),
                })

            # Scheduled alerts
            for fm in re.finditer(
                rf'id="alertValue_{trigger_num}_(\d+)"\s+temp="false"\s*>(.*?)</span>\s*</a>',
                html_content, re.DOTALL
            ):
                text = re.sub(r'<[^>]+>', '', fm.group(2)).strip()
                if text:
                    scheduled['actions']['alerts'].append({
                        'id': fm.group(1),
                        'name': text,
                    })

            # Scheduled webhooks
            for fm in re.finditer(
                rf'id="hookValue_{trigger_num}_(\d+)"\s+temp="false"\s*>([^<]+)</span>',
                html_content
            ):
                scheduled['actions']['webhooks'].append({
                    'id': fm.group(1),
                    'name': fm.group(2).strip(),
                })

            result['scheduled_actions'].append(scheduled)

        return result

    def _extract_criteria_json(self, raw: str) -> Optional[dict]:
        """Extract and parse JSON from HTML-encoded data-criteria attribute."""
        if not raw or raw.strip() == '':
            return None
        decoded = unescape(raw)
        try:
            return json.loads(decoded)
        except json.JSONDecodeError:
            return None

    # =========================================================================
    # Main extraction pipeline
    # =========================================================================

    def extract(self) -> Dict[str, Any]:
        """
        Full extraction pipeline:
        1. Fetch and parse the workflow list page
        2. For each rule, fetch and parse the detail page
        3. Save each rule as JSON
        """
        # Step 1: Get workflow list
        logger.info("Fetching workflow list...")
        list_html = self.fetch_workflow_list()
        if not list_html:
            logger.error("Failed to fetch workflow list")
            return {'workflows': [], 'module_map': {}}

        list_data = self.parse_workflow_list(list_html)
        workflows = list_data['workflows']
        module_map = list_data['module_map']

        logger.info(f"  Found {len(workflows)} workflow rules across {len(module_map)} modules")

        if not workflows:
            logger.warning("No workflows found")
            self.save_json([], 'recruit_workflows_index.json')
            return {'workflows': [], 'module_map': module_map}

        # Step 2: Fetch and parse each rule detail
        all_details = []
        total = len(workflows)

        for i, wf in enumerate(workflows, 1):
            rule_id = wf.get('rule_id')
            rule_name = wf.get('rule_name') or f'unknown_{rule_id}'

            if not rule_id:
                logger.warning(f"[{i}/{total}] Skipping workflow with no rule_id: {rule_name}")
                continue

            logger.info(f"[{i}/{total}] Fetching: {rule_name} (ID: {rule_id})")

            detail_html = self.fetch_workflow_detail(rule_id)
            if not detail_html:
                logger.warning(f"  [SKIP] Could not fetch rule {rule_id}")
                self.stats['failed'] += 1
                self._pace()
                continue

            detail = self.parse_workflow_detail(detail_html)

            # Merge list-level metadata not in the detail page
            detail['list_metadata'] = {
                'trigger_type_label': wf.get('trigger_type'),
                'action_counts': wf.get('action_counts', {}),
                'created_by': wf.get('created_by'),
                'created_on': wf.get('created_on'),
                'last_modified_by': wf.get('last_modified_by'),
                'last_modified_on': wf.get('last_modified_on'),
            }

            # Save individual rule JSON
            safe_name = re.sub(r'[^\w\-]', '_', rule_name)[:80]
            filename = f"{safe_name}_{rule_id}.json"
            filepath = self.workflows_dir / filename
            with open(filepath, 'w', encoding='utf-8') as f:
                json.dump(detail, f, indent=2, ensure_ascii=False)
            logger.info(f"  [OK] Saved {filename}")

            all_details.append(detail)
            self.stats['successful'] += 1
            self._pace()

        self.stats['total'] = total

        # Step 3: Save index
        index = {
            'module_map': module_map,
            'total_rules': total,
            'successfully_parsed': len(all_details),
            'failed': self.stats['failed'],
            'workflows': [
                {
                    'rule_id': d.get('rule_id'),
                    'rule_name': d.get('rule_name'),
                    'module_api': d.get('module_api'),
                    'module_display': d.get('module_display'),
                    'status': d.get('status'),
                    'trigger': d.get('trigger', {}),
                }
                for d in all_details
            ],
        }
        self.save_json(index, 'recruit_workflows_index.json')

        return index
