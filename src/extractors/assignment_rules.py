"""
Assignment Rules Extractor
Extracts assignment rules and their entry details from Zoho CRM
"""
from pathlib import Path
from typing import Dict, Any, List, Optional
import logging
import time

from .base import BaseExtractor
from ..api.zoho_client import ZohoAPIClient

logger = logging.getLogger(__name__)


class AssignmentRulesExtractor(BaseExtractor):
    """Extract assignment rules from Zoho CRM"""

    def __init__(self, client: ZohoAPIClient, output_dir: Path, client_name: str):
        super().__init__(client, output_dir, client_name)
        self.rules_dir = output_dir / 'assignment_rules'
        self.rules_dir.mkdir(exist_ok=True)

    def get_extractor_name(self) -> str:
        return "assignment_rules"

    def get_all_assignment_rules(self) -> List[Dict[str, Any]]:
        """Get list of all assignment rules (no pagination)."""
        logger.info("Fetching all assignment rules...")

        url = f"https://{self.client.crm_domain}/crm/v2.2/settings/automation/assignment_rules"

        try:
            response = self.client.session.get(url)

            if response.status_code == 200:
                data = response.json()
                rules = data.get('assignment_rules', [])
                logger.info(f"Found {len(rules)} assignment rules")
                return rules
            else:
                logger.error(f"Error getting assignment rules: {response.status_code}")
                logger.error(f"Response body: {response.text[:500]}")
                return []

        except Exception as e:
            logger.error(f"Exception getting assignment rules: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return []

    def get_rule_entries(self, rule_id: str, module_api_name: str) -> Optional[Dict[str, Any]]:
        """
        Get entry details for an assignment rule.

        Args:
            rule_id: Assignment rule ID
            module_api_name: Module api_name (e.g. 'Leads', 'Accounts')

        Returns:
            Raw entries response dict or None
        """
        url = f"https://{self.client.crm_domain}/crm/v7/settings/automation/assignment_rules/{rule_id}/entries"
        params = {'module': module_api_name}

        try:
            response = self.client.session.get(url, params=params)

            if response.status_code == 200:
                return response.json()
            else:
                logger.warning(f"Error getting entries for rule {rule_id}: {response.status_code}")
                return None

        except Exception as e:
            logger.warning(f"Exception getting entries for rule {rule_id}: {e}")
            return None

    def extract(self) -> Dict[str, Any]:
        """Extract all assignment rules and their entry details"""

        rules = self.get_all_assignment_rules()
        self.stats['total'] = len(rules)

        if not rules:
            logger.warning("No assignment rules found!")
            return {
                'status': 'no_data',
                'stats': self.stats
            }

        failed_items = []
        all_rules_data = []

        # Save master list (raw)
        self.save_json({'assignment_rules': rules}, 'assignment_rules/all_assignment_rules.json')
        logger.info("Saved master assignment rules list")
        logger.info("")

        for i, rule in enumerate(rules, 1):
            rule_id = rule.get('id')
            rule_name = rule.get('name', f'rule_{rule_id}')
            module_api_name = rule.get('module', {}).get('api_name', 'Unknown')

            logger.info(f"[{i}/{len(rules)}] Processing: {rule_name} ({module_api_name})")

            try:
                # Fetch entries for this rule
                logger.info(f"  Fetching entries...")
                entries = self.get_rule_entries(rule_id, module_api_name)

                detail_filename = f"assignment_rule_{rule_id}.json"
                if entries:
                    self.save_json(entries, f"assignment_rules/{detail_filename}")
                    logger.info(f"  [OK] Saved entries")
                else:
                    # Fall back to saving the list entry
                    self.save_json(rule, f"assignment_rules/{detail_filename}")
                    logger.warning(f"  [WARN] Could not fetch entries, saved list entry")

                all_rules_data.append({
                    'id': rule_id,
                    'name': rule_name,
                    'api_name': rule.get('api_name'),
                    'module': module_api_name,
                    'default_assignee': rule.get('default_assignee', {}).get('name'),
                    'filename': detail_filename,
                })

                self.stats['successful'] += 1
                logger.info("")

                # Rate limiting
                if i < len(rules):
                    time.sleep(0.25)

            except Exception as e:
                reason = str(e)
                logger.error(f"  [FAIL] {reason}")
                failed_items.append({
                    'name': rule_name,
                    'id': rule_id,
                    'reason': reason
                })
                self.stats['failed'] += 1
                logger.info("")

        # Save index
        index_data = {
            'assignment_rules': all_rules_data,
            'summary': {
                'total_rules': len(rules),
                'successful': self.stats['successful'],
                'failed': self.stats['failed'],
            }
        }
        self.save_json(index_data, 'assignment_rules/assignment_rules_index.json')

        # Save failed log
        if failed_items:
            self.save_failed_log(failed_items)

        # Summary
        logger.info("=" * 60)
        logger.info("EXTRACTION SUMMARY")
        logger.info("=" * 60)
        logger.info(f"Total assignment rules: {len(rules)}")
        logger.info(f"Successfully extracted: {self.stats['successful']}")
        logger.info(f"Failed: {self.stats['failed']}")
        logger.info("")

        return {
            'status': 'success',
            'stats': self.stats,
            'assignment_rules': all_rules_data,
            'failed': failed_items,
        }
