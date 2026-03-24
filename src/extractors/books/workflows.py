"""
Books Workflows Extractor
Extracts workflow rules and their detail from Zoho Books
"""
from pathlib import Path
from typing import Dict, Any, List, Optional
import logging
import time

from ..base import BaseExtractor
from ...api.zoho_client import ZohoAPIClient

logger = logging.getLogger(__name__)


class BooksWorkflowsExtractor(BaseExtractor):
    """Extract workflow rules from Zoho Books"""

    def __init__(self, client: ZohoAPIClient, output_dir: Path, client_name: str,
                 org_id: str):
        super().__init__(client, output_dir, client_name)
        self.workflows_dir = output_dir / 'workflows'
        self.workflows_dir.mkdir(exist_ok=True)
        self.org_id = org_id

    def get_extractor_name(self) -> str:
        return "books_workflows"

    def get_all_workflows(self) -> List[Dict[str, Any]]:
        """
        Get list of all workflows using page-number pagination.
        Breaks when page_context.has_more_page is false.
        """
        logger.info("Fetching all Books workflows...")

        url = "https://books.zoho.com/api/v3/settings/workflows"
        all_workflows = []
        page = 1
        per_page = 50

        while True:
            params = {
                'page': page,
                'per_page': per_page,
                'filter_by': 'Entity.All,Status.All',
                'sort_column': 'created_time',
                'sort_order': 'A',
                'usestate': 'false',
                'organization_id': self.org_id,
            }

            try:
                logger.info(f"Fetching page {page}...")
                response = self.client.session.get(url, params=params)

                if response.status_code == 200:
                    data = response.json()

                    if data.get('code') != 0:
                        logger.error(f"API error: {data.get('message', 'unknown')}")
                        break

                    workflows = data.get('workflows', [])

                    if not workflows:
                        logger.info("No more workflows found")
                        break

                    all_workflows.extend(workflows)
                    logger.info(f"  Found {len(workflows)} workflows (total: {len(all_workflows)})")

                    # Check pagination
                    page_context = data.get('page_context', {})
                    if not page_context.get('has_more_page', False):
                        logger.info("No more pages indicated by API")
                        break

                    page += 1
                    time.sleep(0.5)
                else:
                    logger.error(f"Error getting workflows page {page}: {response.status_code}")
                    logger.error(f"Response body: {response.text[:500]}")
                    break

            except Exception as e:
                logger.error(f"Exception getting workflows page {page}: {e}")
                import traceback
                logger.error(traceback.format_exc())
                break

        logger.info(f"Found {len(all_workflows)} total workflows")
        return all_workflows

    def get_workflow_detail(self, workflow_id: str) -> Optional[Dict[str, Any]]:
        """
        Get detailed workflow configuration via the editpage endpoint.

        Args:
            workflow_id: Workflow ID (used as rule_id param)

        Returns:
            Raw detail response dict or None
        """
        url = "https://books.zoho.com/api/v3/settings/workflows/editpage"
        params = {
            'rule_id': workflow_id,
            'organization_id': self.org_id,
        }

        try:
            response = self.client.session.get(url, params=params)

            if response.status_code == 200:
                data = response.json()
                if data.get('code') != 0:
                    logger.warning(f"API error for workflow {workflow_id}: {data.get('message')}")
                    return None
                return data
            else:
                logger.warning(f"Error getting workflow detail {workflow_id}: {response.status_code}")
                return None

        except Exception as e:
            logger.warning(f"Exception getting workflow detail {workflow_id}: {e}")
            return None

    def extract(self) -> Dict[str, Any]:
        """Extract all Books workflows and their details"""

        workflows = self.get_all_workflows()
        self.stats['total'] = len(workflows)

        if not workflows:
            logger.warning("No workflows found!")
            return {
                'status': 'no_data',
                'stats': self.stats
            }

        failed_items = []
        all_workflows_data = []

        # Save master list (raw)
        self.save_json({'workflows': workflows}, 'workflows/all_workflows.json')
        logger.info("Saved master workflows list")
        logger.info("")

        for i, workflow in enumerate(workflows, 1):
            workflow_id = workflow.get('workflow_id')
            workflow_name = workflow.get('workflow_name', f'workflow_{workflow_id}')
            entity = workflow.get('entity_formatted', workflow.get('entity', 'Unknown'))
            is_active = workflow.get('is_active', False)

            logger.info(f"[{i}/{len(workflows)}] Processing: {workflow_name} ({entity}) - {'Active' if is_active else 'Inactive'}")

            try:
                # Fetch detail
                logger.info(f"  Fetching detail...")
                detail = self.get_workflow_detail(workflow_id)

                detail_filename = f"{self.sanitize_filename(workflow_name)}_{workflow_id}.json"
                if detail:
                    self.save_json(detail, f"workflows/{detail_filename}")
                    logger.info(f"  [OK] Saved detail")
                else:
                    # Fall back to saving the list entry
                    self.save_json(workflow, f"workflows/{detail_filename}")
                    logger.warning(f"  [WARN] Could not fetch detail, saved list entry")

                all_workflows_data.append({
                    'workflow_id': workflow_id,
                    'workflow_name': workflow_name,
                    'entity': entity,
                    'rule_type': workflow.get('rule_type'),
                    'is_active': is_active,
                    'filename': detail_filename,
                })

                self.stats['successful'] += 1
                logger.info("")

                # Rate limiting
                if i < len(workflows):
                    time.sleep(0.5)

            except Exception as e:
                reason = str(e)
                logger.error(f"  [FAIL] {reason}")
                failed_items.append({
                    'name': workflow_name,
                    'id': workflow_id,
                    'reason': reason
                })
                self.stats['failed'] += 1
                logger.info("")

        # Save index
        index_data = {
            'workflows': all_workflows_data,
            'summary': {
                'total_workflows': len(workflows),
                'successful': self.stats['successful'],
                'failed': self.stats['failed'],
            }
        }
        self.save_json(index_data, 'workflows/workflows_index.json')

        # Save failed log
        if failed_items:
            self.save_failed_log(failed_items)

        # Summary
        logger.info("=" * 60)
        logger.info("EXTRACTION SUMMARY")
        logger.info("=" * 60)
        logger.info(f"Total workflows: {len(workflows)}")
        logger.info(f"Successfully extracted: {self.stats['successful']}")
        logger.info(f"Failed: {self.stats['failed']}")
        logger.info("")

        return {
            'status': 'success',
            'stats': self.stats,
            'workflows': all_workflows_data,
            'failed': failed_items,
        }
