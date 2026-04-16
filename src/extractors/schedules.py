"""
Schedules Extractor
Extracts scheduled automation entries and their details from Zoho CRM
"""
from pathlib import Path
from typing import Dict, Any, List, Optional
import logging
import time

from .base import BaseExtractor
from ..api.zoho_client import ZohoAPIClient

logger = logging.getLogger(__name__)


class SchedulesExtractor(BaseExtractor):
    """Extract scheduled automations from Zoho CRM"""

    def __init__(self, client: ZohoAPIClient, output_dir: Path, client_name: str):
        super().__init__(client, output_dir, client_name)
        self.schedules_dir = output_dir / 'Schedules'
        self.schedules_dir.mkdir(exist_ok=True)

    def get_extractor_name(self) -> str:
        return "schedules"

    def get_all_schedules(self) -> List[Dict[str, Any]]:
        """
        Get list of all schedules using page-number pagination.
        Breaks on empty array to handle Zoho ignoring pagination params.
        """
        logger.info("Fetching all schedules...")

        url = f"https://{self.client.crm_domain}/crm/v9/settings/automation/schedules"
        all_schedules = []
        page = 1
        per_page = 50

        while True:
            params = {'page': page, 'per_page': per_page}

            try:
                logger.info(f"Fetching page {page}...")
                response = self.client.session.get(url, params=params)

                if response.status_code == 200:
                    data = response.json()
                    schedules = data.get('schedules', [])

                    if not schedules:
                        logger.info("No more schedules found")
                        break

                    all_schedules.extend(schedules)
                    logger.info(f"  Found {len(schedules)} schedules (total: {len(all_schedules)})")

                    # Check more_records flag from info block
                    info = data.get('info', {})
                    if not info.get('more_records', False):
                        logger.info("No more records indicated by API")
                        break

                    page += 1
                    time.sleep(0.25)
                else:
                    logger.error(f"Error getting schedules page {page}: {response.status_code}")
                    logger.error(f"Response body: {response.text[:500]}")
                    break

            except Exception as e:
                logger.error(f"Exception getting schedules page {page}: {e}")
                import traceback
                logger.error(traceback.format_exc())
                break

        logger.info(f"Found {len(all_schedules)} total schedules")
        return all_schedules

    def get_schedule_details(self, schedule_id: str) -> Optional[Dict[str, Any]]:
        """
        Get detailed schedule configuration.

        Args:
            schedule_id: Schedule ID

        Returns:
            Raw detail response dict or None
        """
        url = f"https://{self.client.crm_domain}/crm/v9/settings/automation/schedules/{schedule_id}"

        try:
            response = self.client.session.get(url)

            if response.status_code == 200:
                return response.json()
            else:
                logger.warning(f"Error getting schedule details {schedule_id}: {response.status_code}")
                return None

        except Exception as e:
            logger.warning(f"Exception getting schedule details {schedule_id}: {e}")
            return None

    def extract(self) -> Dict[str, Any]:
        """Extract all schedules and their details"""

        # Get all schedules
        schedules = self.get_all_schedules()
        self.stats['total'] = len(schedules)

        if not schedules:
            logger.warning("No schedules found!")
            return {
                'status': 'no_data',
                'stats': self.stats
            }

        failed_items = []
        all_schedules_data = []

        # Save master schedules list (raw)
        self.save_json({'schedules': schedules}, 'Schedules/all_schedules.json')
        logger.info("Saved master schedules list")
        logger.info("")

        for i, schedule in enumerate(schedules, 1):
            schedule_id = schedule.get('id')
            schedule_name = schedule.get('name', f'schedule_{schedule_id}')
            schedule_status = schedule.get('status', 'unknown')
            function_name = schedule.get('function', {}).get('name', 'Unknown')

            logger.info(f"[{i}/{len(schedules)}] Processing: {schedule_name} ({function_name}) - {schedule_status}")

            try:
                # Fetch detail for this schedule
                logger.info(f"  Fetching details...")
                details = self.get_schedule_details(schedule_id)

                detail_filename = f"{self.sanitize_filename(schedule_name)} - {schedule_id}.json"
                if details:
                    self.save_json(details, f"Schedules/{detail_filename}")
                    logger.info(f"  [OK] Saved detail")
                else:
                    # Fall back to saving the list entry
                    self.save_json(schedule, f"Schedules/{detail_filename}")
                    logger.warning(f"  [WARN] Could not fetch detail, saved list entry")

                all_schedules_data.append({
                    'id': schedule_id,
                    'name': schedule_name,
                    'status': schedule_status,
                    'function_name': function_name,
                    'function_id': schedule.get('function', {}).get('id'),
                    'frequency': schedule.get('frequency', {}),
                    'filename': detail_filename,
                })

                self.stats['successful'] += 1
                logger.info("")

                # Rate limiting
                if i < len(schedules):
                    time.sleep(0.25)

            except Exception as e:
                reason = str(e)
                logger.error(f"  [FAIL] {reason}")
                failed_items.append({
                    'name': schedule_name,
                    'id': schedule_id,
                    'reason': reason
                })
                self.stats['failed'] += 1
                logger.info("")

        # Save index
        index_data = {
            'schedules': all_schedules_data,
            'summary': {
                'total_schedules': len(schedules),
                'successful': self.stats['successful'],
                'failed': self.stats['failed'],
            }
        }
        self.save_json(index_data, 'Schedules/schedules_index.json')

        # Save failed log
        if failed_items:
            self.save_failed_log(failed_items)

        # Summary
        logger.info("=" * 60)
        logger.info("EXTRACTION SUMMARY")
        logger.info("=" * 60)
        logger.info(f"Total schedules: {len(schedules)}")
        logger.info(f"Successfully extracted: {self.stats['successful']}")
        logger.info(f"Failed: {self.stats['failed']}")
        logger.info("")

        return {
            'status': 'success',
            'stats': self.stats,
            'schedules': all_schedules_data,
            'failed': failed_items,
        }
