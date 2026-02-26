"""
Zoho Recruit Modules Extractor
Extracts module field configurations from Zoho Recruit

This extractor uses HTML parsing to discover endpoints, then extracts JSON data:
  Step 1: GET CustomModule.do?action=moduleList (returns HTML)
          Parse HTML to extract modules with layout support
  Step 2: GET PageLayout.do?module={module}&... (returns HTML)
          Parse HTML to extract layout IDs for each module
  Step 3: GET CustomModule.do?action=getExistedSectionAndFieldDetails&...
          Returns JSON with full field/section configuration

Credentials: Recruit uses recruit.zoho.com cookies (separate from CRM).
  Capture cURL from Recruit DevTools, save as a separate client:
    python save_curl.py blades-recruit
"""
from pathlib import Path
from typing import Dict, Any, List, Optional
import logging
import time
import re
import json
from html import unescape
from urllib.parse import quote_plus

from ..base import BaseExtractor
from ...api.zoho_client import ZohoAPIClient

logger = logging.getLogger(__name__)


class RecruitModulesExtractor(BaseExtractor):
    """Extract module field configurations from Zoho Recruit"""

    def __init__(self, client: ZohoAPIClient, output_dir: Path, client_name: str,
                 org_id: Optional[str] = None,
                 rate_limit_config: Optional[Dict[str, Any]] = None):
        """
        Initialize modules extractor

        Args:
            client: Zoho API client
            output_dir: Output directory
            client_name: Client name
            org_id: Zoho organization ID (will try to extract from credentials if not provided)
            rate_limit_config: Rate limiting configuration from YAML
        """
        super().__init__(client, output_dir, client_name)
        self.modules_dir = output_dir / 'recruit_modules'
        self.modules_dir.mkdir(exist_ok=True)

        # Get org_id from credentials if not provided
        if org_id:
            self.org_id = org_id
        else:
            # Try to get from client credentials
            self.org_id = getattr(client, 'org_id', None)
            if not self.org_id:
                logger.warning("No org_id provided - will try to extract from responses")

        self.base_url = f'https://recruit.zoho.com/recruit/org{self.org_id}' if self.org_id else None

        # Rate limiting configuration
        self.rate_limit_config = rate_limit_config or {}
        self.base_delay = self.rate_limit_config.get('base_delay', 1.0)

    def get_extractor_name(self) -> str:
        return "recruit_modules"

    def parse_module_list_html(self, html: str) -> List[Dict[str, str]]:
        """
        Parse the module list HTML and extract ALL modules.

        Two-pass approach:
          Pass 1: Parse <lyte-tr> row attributes to get every module.
                  Each row has id="tr_{APIName}", pLbl="{DisplayLabel}",
                  and tabId="{tabId}" — regardless of layout support.
          Pass 2: Parse data-params to identify which modules are
                  layout-enabled (have customizable fields/layouts).

        Returns:
            List of dicts with 'module', 'displayLabel', 'tabId',
            and 'hasLayouts' keys, preserving UI display order.
        """
        # Pass 1: Get ALL modules from <lyte-tr> rows (preserves UI order)
        # Pattern: id="tr_{APIName}" ... pLbl="{DisplayLabel}" ... tabId="{tabId}"
        row_pattern = re.compile(
            r'id="tr_(\w+)"[^>]*?'
            r'pLbl="([^"]+)"[^>]*?'
            r'tabId="([^"]+)"'
        )
        modules = {}  # keyed by API name to dedupe
        module_order = []  # preserve UI order
        for match in row_pattern.finditer(html):
            api_name = match.group(1).strip()
            display_label = match.group(2).strip()
            tab_id = match.group(3).strip()
            if api_name not in modules:
                modules[api_name] = {
                    "module": api_name,
                    "displayLabel": display_label,
                    "tabId": tab_id,
                    "hasLayouts": False  # default, updated in pass 2
                }
                module_order.append(api_name)

        # Pass 2: Mark layout-enabled modules via data-params
        all_params = re.findall(r'data-params\s*=\s*"([^"]+)"', html)
        all_params += re.findall(r"data-params\s*=\s*'([^']+)'", html)

        layout_enabled = set()
        for raw in all_params:
            decoded = unescape(raw.strip())
            try:
                params = json.loads(decoded)
                if "module" in params:
                    layout_enabled.add(params["module"].strip())
            except (json.JSONDecodeError, KeyError, TypeError):
                continue

        for api_name in layout_enabled:
            if api_name in modules:
                modules[api_name]["hasLayouts"] = True

        result = [modules[api_name] for api_name in module_order]

        layout_count = sum(1 for m in result if m["hasLayouts"])
        logger.info(f"  Parsed {len(result)} total modules ({layout_count} layout-enabled) from HTML")
        return result

    def get_all_modules(self) -> List[Dict[str, str]]:
        """
        Get list of all layout-enabled modules by parsing HTML.

        Endpoint: GET CustomModule.do?action=moduleList
        Returns HTML page, which we parse to extract module list
        """
        logger.info("Fetching module list...")

        if not self.base_url:
            logger.error("Cannot fetch modules - no org_id configured")
            return []

        url = f"{self.base_url}/CustomModule.do"
        params = {'action': 'moduleList'}

        try:
            response = self.client.session.get(url, params=params)

            if response.status_code != 200:
                logger.error(f"  Error: {response.status_code}")
                logger.error(f"  Response preview: {response.text[:300]}")
                return []

            # Check if we got JSON instead of HTML (shouldn't happen but check)
            if response.text and response.text.strip().startswith('{'):
                logger.error("  Got JSON instead of HTML - unexpected response format")
                return []

            modules = self.parse_module_list_html(response.text)
            logger.info(f"Found {len(modules)} modules")
            return modules

        except Exception as e:
            logger.error(f"  Exception fetching modules: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return []

    def parse_layout_html(self, html: str) -> List[Dict[str, str]]:
        """
        Parse PageLayout.do response to extract layout IDs and names.

        Looks for:
          - CrmPageLayout.layoutIdNameMap = {"id":"name", ...};
          - layoutTabId hidden input value

        Returns:
            List of dicts with 'tabId', 'layoutId', 'layoutName'
        """
        layouts = []

        # Extract tabId
        tab_match = re.search(r"id='layoutTabId'\s*value='(\d+)'", html)
        tab_id = tab_match.group(1) if tab_match else None

        if not tab_id:
            logger.warning("    Could not find layoutTabId in response")

        # Extract layoutIdNameMap
        map_match = re.search(r'layoutIdNameMap\s*=\s*(\{[^}]+\})', html)
        if map_match:
            try:
                layout_map = json.loads(map_match.group(1))
                for layout_id, layout_name in layout_map.items():
                    layouts.append({
                        "tabId": tab_id,
                        "layoutId": layout_id,
                        "layoutName": layout_name
                    })
            except json.JSONDecodeError as e:
                logger.warning(f"    Could not parse layoutIdNameMap JSON: {e}")

        return layouts

    def get_module_layouts(self, module: str, display_label: str) -> List[Dict[str, str]]:
        """
        Get all layouts for a specific module by parsing HTML.

        Endpoint: GET PageLayout.do?module={module}&displayLabel={label}&...
        Returns HTML page with layout information

        Args:
            module: Module name (e.g., 'Candidates', 'JobOpenings')
            display_label: Display label for the module

        Returns:
            List of layouts with tabId, layoutId, layoutName
        """
        if not self.base_url:
            logger.error("Cannot fetch layouts - no org_id configured")
            return []

        url = f"{self.base_url}/PageLayout.do"
        params = {
            'innerTab': 'layouts',
            'operation': 'edit',
            'module': module,
            'displayLabel': display_label,
            'action': 'showLayoutList'
        }

        # Build dynamic Referer header to match the module being requested
        # Zoho checks that the Referer matches the target module
        referer = f"{self.base_url}/ShowSetup.do?tab=customize&subTab=modules&innerTab=layouts&module={display_label}"
        headers = {'referer': referer}

        try:
            response = self.client.session.get(url, params=params, headers=headers)

            if response.status_code != 200:
                logger.warning(f"    Error getting layouts: {response.status_code}")
                return []

            layouts = self.parse_layout_html(response.text)
            logger.info(f"    Found {len(layouts)} layouts")
            return layouts

        except Exception as e:
            logger.warning(f"    Exception getting layouts: {e}")
            return []

    def get_layout_field_details(self, tab_id: str, layout_id: str) -> Optional[Dict[str, Any]]:
        """
        Get detailed field/section configuration for a specific layout.

        Endpoint: GET CustomModule.do?action=getExistedSectionAndFieldDetails&...
        Returns JSON with full field and section details

        Args:
            tab_id: Tab ID from layout response
            layout_id: Layout ID

        Returns:
            Field details JSON or None
        """
        if not self.base_url:
            logger.error("Cannot fetch field details - no org_id configured")
            return None

        url = f"{self.base_url}/CustomModule.do"
        params = {
            'action': 'getExistedSectionAndFieldDetails',
            'operation': 'edit',
            'tabId': tab_id,
            'layoutId': layout_id,
            'layoutOperation': 'edit'
        }

        try:
            response = self.client.session.get(url, params=params)

            if response.status_code != 200:
                logger.warning(f"      Error getting field details: {response.status_code}")
                return None

            # This should return JSON
            try:
                data = response.json()
                return data
            except json.JSONDecodeError:
                logger.warning(f"      Response is not JSON")
                logger.warning(f"      Response preview: {response.text[:300]}")
                return None

        except Exception as e:
            logger.warning(f"      Exception getting field details: {e}")
            return None

    def extract(self) -> Dict[str, Any]:
        """
        Extract all module field configurations

        Returns:
            Extraction results with stats and data
        """
        # Get all modules
        modules = self.get_all_modules()
        self.stats['total'] = len(modules)

        if not modules:
            logger.warning("No modules found!")
            return {
                'status': 'no_data',
                'stats': self.stats
            }

        failed_items = []
        all_modules_data = []

        for i, module_info in enumerate(modules, 1):
            module = module_info['module']
            display_label = module_info['displayLabel']
            has_layouts = module_info.get('hasLayouts', True)
            tab_id_from_list = module_info.get('tabId')

            logger.info(f"[{i}/{len(modules)}] Processing module: {module} ({display_label})"
                        f"{'' if has_layouts else ' [system module - no layouts]'}")

            # Non-layout modules (system modules like Analytics, Documents, etc.)
            # Still include in index for complete Rosetta Stone mapping
            if not has_layouts:
                all_modules_data.append({
                    'module': module,
                    'displayLabel': display_label,
                    'tabId': tab_id_from_list,
                    'hasLayouts': False,
                    'layoutCount': 0,
                    'layouts': []
                })
                self.stats['successful'] += 1
                logger.info(f"  [OK] System module indexed (no layout extraction needed)")
                continue

            try:
                # Get layouts for this module
                layouts = self.get_module_layouts(module, display_label)

                if not layouts:
                    logger.warning(f"  [SKIP] No layouts found for {module}")
                    continue

                # Process each layout
                module_layouts = []
                for j, layout in enumerate(layouts, 1):
                    layout_id = layout['layoutId']
                    layout_name = layout['layoutName']
                    tab_id = layout['tabId']

                    logger.info(f"  [{j}/{len(layouts)}] Layout: {layout_name} (ID: {layout_id})")

                    # Get field details for this layout
                    field_details = self.get_layout_field_details(tab_id, layout_id)

                    if field_details:
                        # Save individual layout file (use display label for recognizable filenames)
                        filename = f"{self.sanitize_filename(display_label)}_{self.sanitize_filename(layout_name)}_{layout_id}.json"
                        self.save_json(field_details, f"recruit_modules/{filename}")

                        module_layouts.append({
                            'layoutId': layout_id,
                            'layoutName': layout_name,
                            'tabId': tab_id,
                            'filename': filename
                        })

                        logger.info(f"      [OK] Saved")
                    else:
                        logger.warning(f"      [FAIL] Could not get field details")

                    # Rate limiting
                    if j < len(layouts):
                        time.sleep(self.base_delay)

                # Save module summary
                all_modules_data.append({
                    'module': module,
                    'displayLabel': display_label,
                    'tabId': tab_id_from_list,
                    'hasLayouts': True,
                    'layoutCount': len(module_layouts),
                    'layouts': module_layouts
                })

                if len(module_layouts) > 0:
                    self.stats['successful'] += 1
                    logger.info(f"  [OK] Processed {len(module_layouts)} layouts")
                else:
                    self.stats['failed'] += 1
                    failed_items.append({
                        'module': module,
                        'displayLabel': display_label,
                        'reason': 'No layouts with field details'
                    })

            except Exception as e:
                reason = str(e)
                logger.error(f"  [FAIL] {reason}")
                failed_items.append({
                    'module': module,
                    'displayLabel': display_label,
                    'reason': reason
                })
                self.stats['failed'] += 1

            # Rate limiting between modules
            if i < len(modules):
                time.sleep(self.base_delay)

        # Save master index
        self.save_json(all_modules_data, 'recruit_modules_index.json')

        # Save failed log
        if failed_items:
            self.save_failed_log(failed_items)

        return {
            'status': 'success',
            'stats': self.stats,
            'modules': all_modules_data,
            'failed': failed_items
        }


def main():
    """Standalone execution for testing"""
    import sys
    print("This extractor should be run through the main extraction script")
    print("Usage: python -m src.extractors.main --client CLIENT_NAME --extract recruit_modules")
    sys.exit(1)


if __name__ == '__main__':
    main()
