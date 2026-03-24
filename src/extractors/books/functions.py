"""
Books Functions Extractor
Extracts custom functions and their detail from Zoho Books
"""
from pathlib import Path
from typing import Dict, Any, List, Optional
import logging
import time

from ..base import BaseExtractor
from ...api.zoho_client import ZohoAPIClient

logger = logging.getLogger(__name__)


class BooksFunctionsExtractor(BaseExtractor):
    """Extract custom functions from Zoho Books"""

    def __init__(self, client: ZohoAPIClient, output_dir: Path, client_name: str,
                 org_id: str):
        super().__init__(client, output_dir, client_name)
        self.functions_dir = output_dir / 'functions'
        self.functions_dir.mkdir(exist_ok=True)
        self.org_id = org_id

    def get_extractor_name(self) -> str:
        return "books_functions"

    def get_all_functions(self) -> List[Dict[str, Any]]:
        """
        Get list of all custom functions using page-number pagination.
        Breaks when page_context.has_more_page is false.
        """
        logger.info("Fetching all Books custom functions...")

        url = "https://books.zoho.com/api/v3/integrations/customfunctions"
        all_functions = []
        page = 1
        per_page = 50

        while True:
            params = {
                'page': page,
                'per_page': per_page,
                'filter_by': 'Entity.All',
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

                    functions = data.get('customfunctions', [])

                    if not functions:
                        logger.info("No more functions found")
                        break

                    all_functions.extend(functions)
                    logger.info(f"  Found {len(functions)} functions (total: {len(all_functions)})")

                    page_context = data.get('page_context', {})
                    if not page_context.get('has_more_page', False):
                        logger.info("No more pages indicated by API")
                        break

                    page += 1
                    time.sleep(0.5)
                else:
                    logger.error(f"Error getting functions page {page}: {response.status_code}")
                    logger.error(f"Response body: {response.text[:500]}")
                    break

            except Exception as e:
                logger.error(f"Exception getting functions page {page}: {e}")
                import traceback
                logger.error(traceback.format_exc())
                break

        logger.info(f"Found {len(all_functions)} total custom functions")
        return all_functions

    def get_function_detail(self, customfunction_id: str, entity: str) -> Optional[Dict[str, Any]]:
        """
        Get detailed function configuration via the editpage endpoint.

        Args:
            customfunction_id: Custom function ID
            entity: Entity type (e.g. 'invoice', 'item')

        Returns:
            Raw detail response dict or None
        """
        url = "https://books.zoho.com/api/v3/integrations/customfunctions/editpage"
        params = {
            'customfunction_id': customfunction_id,
            'entity': entity,
            'organization_id': self.org_id,
        }

        try:
            response = self.client.session.get(url, params=params)

            if response.status_code == 200:
                data = response.json()
                if data.get('code') != 0:
                    logger.warning(f"API error for function {customfunction_id}: {data.get('message')}")
                    return None
                return data
            else:
                logger.warning(f"Error getting function detail {customfunction_id}: {response.status_code}")
                return None

        except Exception as e:
            logger.warning(f"Exception getting function detail {customfunction_id}: {e}")
            return None

    def extract(self) -> Dict[str, Any]:
        """Extract all Books custom functions and their details"""

        functions = self.get_all_functions()
        self.stats['total'] = len(functions)

        if not functions:
            logger.warning("No custom functions found!")
            return {
                'status': 'no_data',
                'stats': self.stats
            }

        failed_items = []
        all_functions_data = []

        # Save master list (raw)
        self.save_json({'customfunctions': functions}, 'functions/all_functions.json')
        logger.info("Saved master functions list")
        logger.info("")

        for i, func in enumerate(functions, 1):
            func_id = func.get('customfunction_id')
            func_name = func.get('function_name', f'function_{func_id}')
            entity = func.get('entity', '')
            entity_formatted = func.get('entity_formatted', entity)
            is_active = func.get('is_active', False)

            logger.info(f"[{i}/{len(functions)}] Processing: {func_name} ({entity_formatted}) - {'Active' if is_active else 'Inactive'}")

            try:
                # Fetch detail
                logger.info(f"  Fetching detail...")
                detail = self.get_function_detail(func_id, entity)

                detail_filename = f"{self.sanitize_filename(func_name)}_{func_id}.json"
                if detail:
                    self.save_json(detail, f"functions/{detail_filename}")
                    logger.info(f"  [OK] Saved detail")
                else:
                    self.save_json(func, f"functions/{detail_filename}")
                    logger.warning(f"  [WARN] Could not fetch detail, saved list entry")

                all_functions_data.append({
                    'customfunction_id': func_id,
                    'function_name': func_name,
                    'entity': entity,
                    'entity_formatted': entity_formatted,
                    'is_active': is_active,
                    'language': func.get('language'),
                    'filename': detail_filename,
                })

                self.stats['successful'] += 1
                logger.info("")

                # Rate limiting
                if i < len(functions):
                    time.sleep(0.5)

            except Exception as e:
                reason = str(e)
                logger.error(f"  [FAIL] {reason}")
                failed_items.append({
                    'name': func_name,
                    'id': func_id,
                    'reason': reason
                })
                self.stats['failed'] += 1
                logger.info("")

        # Save index
        index_data = {
            'functions': all_functions_data,
            'summary': {
                'total_functions': len(functions),
                'successful': self.stats['successful'],
                'failed': self.stats['failed'],
            }
        }
        self.save_json(index_data, 'functions/functions_index.json')

        # Save failed log
        if failed_items:
            self.save_failed_log(failed_items)

        # Summary
        logger.info("=" * 60)
        logger.info("EXTRACTION SUMMARY")
        logger.info("=" * 60)
        logger.info(f"Total custom functions: {len(functions)}")
        logger.info(f"Successfully extracted: {self.stats['successful']}")
        logger.info(f"Failed: {self.stats['failed']}")
        logger.info("")

        return {
            'status': 'success',
            'stats': self.stats,
            'functions': all_functions_data,
            'failed': failed_items,
        }
