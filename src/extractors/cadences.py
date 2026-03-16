"""
Cadences Extractor
Extracts cadences and their associated custom view definitions from Zoho CRM
"""
from pathlib import Path
from typing import Dict, Any, List, Optional
import logging
import time

from .base import BaseExtractor
from ..api.zoho_client import ZohoAPIClient

logger = logging.getLogger(__name__)


class CadencesExtractor(BaseExtractor):
    """Extract cadences and related custom view layouts from Zoho CRM"""

    def __init__(self, client: ZohoAPIClient, output_dir: Path, client_name: str):
        super().__init__(client, output_dir, client_name)
        self.cadences_dir = output_dir / 'cadences_and_views'
        self.cadences_dir.mkdir(exist_ok=True)
        self.custom_views_dir = self.cadences_dir / 'custom_views'
        self.custom_views_dir.mkdir(exist_ok=True)

    def get_extractor_name(self) -> str:
        return "cadences"

    def get_all_cadences(self) -> List[Dict[str, Any]]:
        """
        Get list of all cadences using page-number pagination.
        Breaks on zero records to handle Zoho ignoring pagination params.
        """
        logger.info("Fetching all cadences...")

        url = f"https://{self.client.crm_domain}/crm/v9/settings/automation/cadences"
        all_cadences = []
        page = 1
        per_page = 50

        while True:
            params = {'page': page, 'per_page': per_page}

            try:
                logger.info(f"Fetching page {page}...")
                response = self.client.session.get(url, params=params)

                if response.status_code == 200:
                    data = response.json()
                    cadences = data.get('cadences', [])

                    if not cadences:
                        logger.info("No more cadences found")
                        break

                    all_cadences.extend(cadences)
                    logger.info(f"  Found {len(cadences)} cadences (total: {len(all_cadences)})")

                    # Check more_records flag from info block
                    info = data.get('info', {})
                    if not info.get('more_records', False):
                        logger.info("No more records indicated by API")
                        break

                    page += 1
                    time.sleep(0.25)
                else:
                    logger.error(f"Error getting cadences page {page}: {response.status_code}")
                    logger.error(f"Response body: {response.text[:500]}")
                    break

            except Exception as e:
                logger.error(f"Exception getting cadences page {page}: {e}")
                import traceback
                logger.error(traceback.format_exc())
                break

        logger.info(f"Found {len(all_cadences)} total cadences")
        return all_cadences

    def get_custom_view_details(self, view_id: str, module_api_name: str) -> Optional[Dict[str, Any]]:
        """
        Get detailed custom view definition for a cadence's associated view.

        Args:
            view_id: The custom_view id from the cadence
            module_api_name: The module api_name (e.g. 'Leads')

        Returns:
            Custom view detail dict or None
        """
        url = f"https://{self.client.crm_domain}/crm/v9/settings/custom_views/{view_id}"
        params = {
            'module': module_api_name,
            'include_inner_details': '$..criteria.field.field_label',
        }

        try:
            response = self.client.session.get(url, params=params)

            if response.status_code == 200:
                data = response.json()
                views = data.get('custom_views', [])
                if views:
                    return views[0]
                return None
            else:
                logger.warning(f"Error getting custom view {view_id}: {response.status_code}")
                return None

        except Exception as e:
            logger.warning(f"Exception getting custom view {view_id}: {e}")
            return None

    def extract(self) -> Dict[str, Any]:
        """Extract all cadences and their custom view details"""

        # Get all cadences
        cadences = self.get_all_cadences()
        self.stats['total'] = len(cadences)

        if not cadences:
            logger.warning("No cadences found!")
            return {
                'status': 'no_data',
                'stats': self.stats
            }

        failed_items = []
        all_cadences_data = []
        custom_views_fetched = 0

        # Save master cadences list (raw)
        self.save_json({'cadences': cadences}, 'cadences_and_views/all_cadences.json')
        logger.info("Saved master cadences list")
        logger.info("")

        for i, cadence in enumerate(cadences, 1):
            cadence_id = cadence.get('id')
            cadence_name = cadence.get('name', f'cadence_{cadence_id}')
            cadence_module = cadence.get('module', {}).get('api_name', 'Unknown')
            cadence_status = cadence.get('status', 'unknown')

            logger.info(f"[{i}/{len(cadences)}] Processing: {cadence_name} ({cadence_module}) - {cadence_status}")

            try:
                # Save the cadence itself
                cadence_filename = f"{self.sanitize_filename(cadence_name)}_{cadence_id}.json"
                self.save_json(cadence, f"cadences_and_views/{cadence_filename}")

                # Fetch associated custom view details
                custom_view = cadence.get('custom_view', {})
                view_id = custom_view.get('id') if custom_view else None
                view_filename = None

                if view_id:
                    logger.info(f"  Fetching custom view {view_id}...")
                    view_details = self.get_custom_view_details(view_id, cadence_module)

                    if view_details:
                        view_filename = f"custom_view_{view_id}.json"
                        self.save_json(view_details, f"cadences_and_views/custom_views/{view_filename}")
                        custom_views_fetched += 1
                        logger.info(f"  [OK] Saved custom view: {view_details.get('name', view_id)}")
                    else:
                        logger.warning(f"  [WARN] Could not fetch custom view {view_id}")
                else:
                    logger.info(f"  No custom view associated")

                all_cadences_data.append({
                    'id': cadence_id,
                    'name': cadence_name,
                    'module': cadence_module,
                    'status': cadence_status,
                    'custom_view_id': view_id,
                    'custom_view_file': view_filename,
                    'filename': cadence_filename,
                })

                self.stats['successful'] += 1
                logger.info(f"  [OK] Saved")
                logger.info("")

                # Rate limiting
                if i < len(cadences):
                    time.sleep(0.25)

            except Exception as e:
                reason = str(e)
                logger.error(f"  [FAIL] {reason}")
                failed_items.append({
                    'name': cadence_name,
                    'id': cadence_id,
                    'reason': reason
                })
                self.stats['failed'] += 1
                logger.info("")

        # Save index
        index_data = {
            'cadences': all_cadences_data,
            'summary': {
                'total_cadences': len(cadences),
                'successful': self.stats['successful'],
                'failed': self.stats['failed'],
                'custom_views_fetched': custom_views_fetched,
            }
        }
        self.save_json(index_data, 'cadences_and_views/cadences_index.json')

        # Save failed log
        if failed_items:
            self.save_failed_log(failed_items)

        # Summary
        logger.info("=" * 60)
        logger.info("EXTRACTION SUMMARY")
        logger.info("=" * 60)
        logger.info(f"Total cadences: {len(cadences)}")
        logger.info(f"Successfully extracted: {self.stats['successful']}")
        logger.info(f"Failed: {self.stats['failed']}")
        logger.info(f"Custom views fetched: {custom_views_fetched}")
        logger.info("")

        return {
            'status': 'success',
            'stats': self.stats,
            'cadences': all_cadences_data,
            'failed': failed_items,
            'custom_views_fetched': custom_views_fetched,
        }
