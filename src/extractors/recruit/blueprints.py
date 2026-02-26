"""
Zoho Recruit Blueprints Extractor
Extracts all blueprints, their details, and transition configurations from Zoho Recruit.

Unlike CRM blueprints (which use /crm/v2/... REST endpoints), Recruit blueprints use
servlet-style endpoints that return JSON:

  List:       GET /recruit/org{org_id}/ProcessFlow.do?action=showAllProcesses&allowMultiClick=true
  Detail:     GET /recruit/org{org_id}/ProcessFlow.do?action=getProcessDetails&module={module}&processId={id}
  Transition: GET /recruit/org{org_id}/FlowTransition.do?action=getTransitionDetails&Module={module}&TransitionId={id}&LayoutId={layout_id}

Credentials: Uses Recruit session cookies + x-recruit-org header.
  Capture cURL from Recruit DevTools (recruit.zoho.com), save as separate client:
    python save_curl.py blades-recruit

Rate limiting: Recruit uses the same rate limiting as CRM (~76 requests per 5-minute window).
  Configure cooldown in your client YAML:
    rate_limiting:
      base_delay: 4.0
      cooldown:
        enabled: true
        after_requests: 40
        duration: 120

Usage:
  # Extract all blueprints (list + details only)
  python -m src.extractors.main --client blades-recruit --extract recruit_blueprints

  # Extract with transition details
  python -m src.extractors.main --client blades-recruit --extract recruit_blueprints --with-transitions

  # Active blueprints only
  python -m src.extractors.main --client blades-recruit --extract recruit_blueprints --with-transitions --status active

  # Inactive only
  python -m src.extractors.main --client blades-recruit --extract recruit_blueprints --status inactive
"""
from pathlib import Path
from typing import Dict, Any, List, Optional
import logging
import time
import json

from ..base import BaseExtractor
from ...api.zoho_client import ZohoAPIClient

logger = logging.getLogger(__name__)


class RecruitBlueprintsExtractor(BaseExtractor):
    """Extract blueprints from Zoho Recruit"""

    def __init__(self, client: ZohoAPIClient, output_dir: Path, client_name: str,
                 with_transitions: bool = False,
                 status_filter: Optional[str] = None):
        """
        Initialize Recruit blueprints extractor.

        Args:
            client: Zoho API client (must have Recruit credentials)
            output_dir: Base output directory for raw data
            client_name: Client name (e.g. 'blades-recruit')
            with_transitions: If True, fetch full transition details for each blueprint
            status_filter: Filter blueprints by status: 'active', 'inactive', 'draft', or None for all
        """
        super().__init__(client, output_dir, client_name)

        self.blueprints_dir = output_dir / 'recruit_blueprints'
        self.blueprints_dir.mkdir(exist_ok=True)
        self.detail_dir = self.blueprints_dir / 'detail'
        self.detail_dir.mkdir(exist_ok=True)
        self.transitions_dir = self.blueprints_dir / 'transitions'
        self.transitions_dir.mkdir(exist_ok=True)

        self.with_transitions = with_transitions
        self.status_filter = status_filter.lower() if status_filter else None

        # Build base URL from org_id
        # Recruit blueprint endpoints use servlet-style URLs: /recruit/org{org_id}/...
        self.org_id = self._get_org_id()
        self.base_url = f"https://recruit.zoho.com/recruit/org{self.org_id}"

        # Rate limiting config from YAML
        self.base_delay = self._get_config('rate_limiting.base_delay', 4.0)
        self.cooldown_enabled = self._get_config('rate_limiting.cooldown.enabled', True)
        self.cooldown_after = self._get_config('rate_limiting.cooldown.after_requests', 40)
        self.cooldown_duration = self._get_config('rate_limiting.cooldown.duration', 120)

    def _get_org_id(self) -> str:
        """
        Get the org ID from the client's headers or config.

        Recruit uses x-recruit-org header. Falls back to org_id config.
        """
        # Try headers first (x-recruit-org from headers.json)
        org_id = self.client.session.headers.get('x-recruit-org', '')
        if org_id:
            return org_id

        # Fall back to org_id from config
        if hasattr(self.client, 'org_id') and self.client.org_id:
            return self.client.org_id

        # Try reading from config directory
        config_dir = Path(f'config/{self.client_name}')
        org_file = config_dir / 'org_id.txt'
        if org_file.exists():
            return org_file.read_text().strip()

        raise ValueError(
            f"Cannot determine org_id for {self.client_name}. "
            f"Ensure x-recruit-org is in headers.json or org_id.txt exists."
        )

    def _get_config(self, dotted_key: str, default: Any = None) -> Any:
        """
        Read a dotted config key from the client's YAML config.

        Args:
            dotted_key: Dot-separated key path (e.g. 'rate_limiting.base_delay')
            default: Default value if key not found
        """
        # Try to load from YAML config
        import yaml
        config_path = Path(f'config/{self.client_name}.yaml')
        if not config_path.exists():
            # Try without -recruit suffix (e.g. blades.yaml for blades-recruit)
            base_name = self.client_name.rsplit('-', 1)[0]
            config_path = Path(f'config/{base_name}.yaml')

        if not config_path.exists():
            return default

        try:
            with open(config_path, 'r') as f:
                config = yaml.safe_load(f) or {}

            # Navigate dotted path
            value = config
            for key in dotted_key.split('.'):
                if isinstance(value, dict):
                    value = value.get(key)
                else:
                    return default
                if value is None:
                    return default
            return value
        except Exception:
            return default

    def get_extractor_name(self) -> str:
        return "recruit_blueprints"

    def extract(self) -> Dict[str, Any]:
        """
        Main extraction entry point.

        Steps:
          1. Fetch blueprint list
          2. Filter by status if requested
          3. Save raw list response
          4. For each blueprint: fetch detail, save raw
          5. If --with-transitions: for each transition in each blueprint, fetch detail, save raw
          6. Build and save index

        Returns:
            Extraction results with statistics
        """
        # Step 1: Get blueprint list
        list_response = self._fetch_blueprint_list()
        if not list_response:
            logger.error("Failed to fetch blueprint list")
            return self.stats

        processes = list_response.get('Processes', [])
        logger.info(f"Found {len(processes)} total blueprints")

        # Save raw list response
        self.save_json(list_response, 'recruit_blueprints/blueprints_list.json')

        # Step 2: Filter by status
        if self.status_filter:
            original_count = len(processes)
            processes = [
                p for p in processes
                if p.get('ProcessStatus', '').lower() == self.status_filter
            ]
            logger.info(
                f"Filtered to {len(processes)}/{original_count} "
                f"blueprints with status '{self.status_filter}'"
            )

        if not processes:
            logger.warning("No blueprints to process after filtering")
            return self.stats

        # Step 3: Fetch details for each blueprint
        index_entries = []
        total_transitions_fetched = 0
        request_counter = 0  # For cooldown tracking across all blueprints

        for i, process in enumerate(processes, 1):
            bp_id = process['Id']
            bp_name = process['Name']
            module = process['Tab']['Name']
            layout_id = process['Layout']['Id']
            status = process.get('ProcessStatus', 'Unknown')

            logger.info(f"\n[{i}/{len(processes)}] {bp_name} "
                        f"(module={module}, status={status})")

            # Rate limiting between blueprint detail requests
            if i > 1:
                logger.info(f"  Waiting {self.base_delay:.1f}s...")
                time.sleep(self.base_delay)
                request_counter += 1
                request_counter = self._maybe_cooldown(request_counter)

            # Fetch blueprint detail
            detail = self._fetch_blueprint_detail(bp_id, module)
            if not detail:
                logger.warning(f"  Failed to get detail for {bp_name}")
                self.stats['failed'] += 1
                continue

            # Save raw detail
            detail_filename = f"{self.sanitize_filename(bp_name)}_{bp_id}.json"
            self.save_json(detail, f"recruit_blueprints/detail/{detail_filename}")
            self.stats['successful'] += 1

            # Build index entry
            transitions_meta = detail.get('TransitionsMeta', [])
            index_entry = {
                'id': bp_id,
                'name': bp_name,
                'module': module,
                'layout_id': layout_id,
                'layout_name': process['Layout'].get('Name', ''),
                'status': status,
                'field': process.get('Field', {}),
                'continuous': process.get('Continuous', False),
                'lock_record': process.get('LockRecord', False),
                'created_by': process.get('CreatedByDetails', {}),
                'modified_by': process.get('ModifiedByDetails', {}),
                'transition_count': len(transitions_meta),
                'transitions': [],
                'detail_file': f"recruit_blueprints/detail/{detail_filename}",
            }

            # Step 4: Fetch transitions if requested
            if self.with_transitions and transitions_meta:
                logger.info(f"  Processing {len(transitions_meta)} transitions...")

                for j, t_meta in enumerate(transitions_meta, 1):
                    t_id = t_meta['TransitionId']
                    t_name = t_meta.get('Name', f'Transition_{t_id}')

                    # Rate limiting
                    if j > 1 or i > 1:
                        logger.info(f"    Waiting {self.base_delay:.1f}s...")
                        time.sleep(self.base_delay)
                        request_counter += 1
                        request_counter = self._maybe_cooldown(request_counter)

                    logger.info(f"    [{j}/{len(transitions_meta)}] {t_name}...")

                    t_detail = self._fetch_transition_detail(
                        t_id, module, layout_id
                    )

                    t_filename = f"{self.sanitize_filename(t_name)}_{t_id}.json"

                    if t_detail:
                        self.save_json(t_detail, f"recruit_blueprints/transitions/{t_filename}")
                        total_transitions_fetched += 1

                        # Extract summary info for index
                        actions = t_detail.get('Actions', {})
                        t_index = {
                            'transition_id': t_id,
                            'name': t_name,
                            'source_id': t_meta.get('SourceId', ''),
                            'target_id': t_meta.get('TargetId', ''),
                            'is_global': t_meta.get('Global', False),
                            'standard_transition': t_meta.get('standardTransition', '0'),
                            'file': f"recruit_blueprints/transitions/{t_filename}",
                            'actions_summary': {
                                'field_updates': len(actions.get('FieldUpdates', [])),
                                'custom_functions': len(actions.get('CustomFunctions', [])),
                                'webhooks': len(actions.get('Webhooks', [])),
                                'alerts': len(actions.get('Alerts', [])),
                                'tasks': len(actions.get('Tasks', [])),
                            },
                            'fields': t_detail.get('Fields', []),
                            'criteria': t_detail.get('CriteriaString', ''),
                        }
                        index_entry['transitions'].append(t_index)
                        logger.info(
                            f"      [OK] "
                            f"{t_index['actions_summary']['field_updates']} field updates, "
                            f"{t_index['actions_summary']['custom_functions']} functions, "
                            f"{t_index['actions_summary']['webhooks']} webhooks"
                        )
                    else:
                        logger.warning(f"      [FAIL] Could not get transition details")
                        index_entry['transitions'].append({
                            'transition_id': t_id,
                            'name': t_name,
                            'source_id': t_meta.get('SourceId', ''),
                            'target_id': t_meta.get('TargetId', ''),
                            'file': None,
                            'error': 'Failed to fetch detail',
                        })

            index_entries.append(index_entry)

        # Step 5: Save index
        index = {
            'extraction_time': time.strftime('%Y-%m-%d %H:%M:%S'),
            'client': self.client_name,
            'status_filter': self.status_filter or 'all',
            'with_transitions': self.with_transitions,
            'total_blueprints': len(processes),
            'total_transitions_fetched': total_transitions_fetched,
            'blueprints': index_entries,
        }
        self.save_json(index, 'recruit_blueprints/recruit_blueprints_index.json')

        # Summary
        logger.info(f"\n{'='*60}")
        logger.info("RECRUIT BLUEPRINT EXTRACTION SUMMARY")
        logger.info(f"{'='*60}")
        logger.info(f"Blueprints processed: {len(index_entries)}")
        logger.info(f"Successfully saved:   {self.stats['successful']}")
        logger.info(f"Failed:               {self.stats['failed']}")
        if self.with_transitions:
            logger.info(f"Transitions fetched:  {total_transitions_fetched}")
        logger.info(f"Output directory:     {self.blueprints_dir}")
        logger.info(f"{'='*60}")

        return self.stats

    # -------------------------------------------------------------------------
    # API methods
    # -------------------------------------------------------------------------

    def _fetch_blueprint_list(self) -> Optional[Dict[str, Any]]:
        """
        Fetch the list of all blueprints.

        Endpoint: GET /recruit/org{org_id}/ProcessFlow.do
                      ?allowMultiClick=true&action=showAllProcesses

        Returns JSON with 'Processes' array. No pagination needed —
        returns all blueprints in one shot.
        """
        url = f"{self.base_url}/ProcessFlow.do"
        params = {
            'allowMultiClick': 'true',
            'action': 'showAllProcesses',
        }

        referer = f"{self.base_url}/ShowSetup.do?tab=automate&subTab=blueprint"
        headers = {'referer': referer}

        try:
            response = self.client.session.get(url, params=params, headers=headers)

            if response.status_code != 200:
                logger.error(f"Blueprint list request failed: {response.status_code}")
                self._log_response_debug(response)
                return None

            # Check for HTML response (expired credentials)
            content_type = response.headers.get('Content-Type', '')
            if 'html' in content_type.lower():
                logger.error("Got HTML response — Recruit credentials likely expired")
                logger.error("Recapture from recruit.zoho.com DevTools:")
                logger.error("  python save_curl.py blades-recruit")
                logger.error(f"Response preview: {response.text[:300]}")
                return None

            data = response.json()
            return data

        except json.JSONDecodeError as e:
            logger.error(f"JSON decode error: {e}")
            logger.error(f"Response text: {response.text[:500]}")
            return None
        except Exception as e:
            logger.error(f"Exception fetching blueprint list: {e}")
            return None

    def _fetch_blueprint_detail(self, process_id: str,
                                module: str) -> Optional[Dict[str, Any]]:
        """
        Fetch detail for a specific blueprint.

        Endpoint: GET /recruit/org{org_id}/ProcessFlow.do
                      ?action=getProcessDetails&module={module}&processId={id}

        Returns JSON with TransitionsMeta[], PicklistValues[], ChartData, etc.
        """
        url = f"{self.base_url}/ProcessFlow.do"
        params = {
            'action': 'getProcessDetails',
            'module': module,
            'processId': process_id,
        }

        referer = f"{self.base_url}/ShowSetup.do?tab=automate&subTab=blueprint"
        headers = {'referer': referer}

        try:
            response = self.client.session.get(url, params=params, headers=headers)

            if response.status_code != 200:
                logger.error(f"  Blueprint detail request failed: {response.status_code}")
                self._log_response_debug(response)
                return None

            content_type = response.headers.get('Content-Type', '')
            if 'html' in content_type.lower():
                logger.error("  Got HTML response — credentials may have expired mid-extraction")
                return None

            return response.json()

        except json.JSONDecodeError as e:
            logger.error(f"  JSON decode error on detail: {e}")
            logger.error(f"  Status: {response.status_code}, Content-Type: {response.headers.get('Content-Type', '?')}")
            logger.error(f"  URL: {response.url}")
            logger.error(f"  Response ({len(response.text)} chars): {response.text[:500]}")
            return None
        except Exception as e:
            logger.error(f"  Exception fetching blueprint detail: {e}")
            return None

    def _fetch_transition_detail(self, transition_id: str,
                                 module: str,
                                 layout_id: str) -> Optional[Dict[str, Any]]:
        """
        Fetch detail for a specific transition.

        Endpoint: GET /recruit/org{org_id}/FlowTransition.do
                      ?action=getTransitionDetails
                      &Module={module}
                      &TransitionId={id}
                      &LayoutId={layout_id}

        Returns JSON with Actions (FieldUpdates, CustomFunctions, Webhooks, Alerts),
        Fields, CriteriaString, FieldsMeta, MergeFieldsJson, etc.

        Note: This is the most data-rich endpoint (~389KB per transition).
        """
        url = f"{self.base_url}/FlowTransition.do"
        params = {
            'action': 'getTransitionDetails',
            'Module': module,       # Capital M — matches observed cURL
            'TransitionId': transition_id,
            'LayoutId': layout_id,
        }

        referer = f"{self.base_url}/ShowSetup.do?tab=automate&subTab=blueprint"
        headers = {'referer': referer}

        try:
            response = self.client.session.get(url, params=params, headers=headers)

            if response.status_code != 200:
                logger.error(f"      Transition request failed: {response.status_code}")
                self._log_response_debug(response)
                return None

            content_type = response.headers.get('Content-Type', '')
            if 'html' in content_type.lower():
                logger.error("      Got HTML — credentials may have expired")
                return None

            data = response.json()

            # Verify success
            if data.get('Status') == 'Success' or 'Name' in data:
                return data
            else:
                logger.warning(f"      Unexpected response status: {data.get('Status')}")
                return data  # Save it anyway — let the analyzer decide

        except json.JSONDecodeError as e:
            logger.error(f"      JSON decode error on transition: {e}")
            return None
        except Exception as e:
            logger.error(f"      Exception fetching transition: {e}")
            return None

    # -------------------------------------------------------------------------
    # Rate limiting
    # -------------------------------------------------------------------------

    def _maybe_cooldown(self, request_counter: int) -> int:
        """
        Check if we need a cooldown pause based on request count.

        Uses YAML-configurable cooldown settings. After N requests,
        pause for M seconds to let Zoho's rate limit window reset.

        Args:
            request_counter: Current request count

        Returns:
            Reset counter (0 if cooldown triggered, unchanged otherwise)
        """
        if not self.cooldown_enabled:
            return request_counter

        if request_counter >= self.cooldown_after:
            logger.info(
                f"\n  {'='*50}\n"
                f"  COOLDOWN: Completed {request_counter} requests\n"
                f"  Pausing for {self.cooldown_duration}s "
                f"({self.cooldown_duration / 60:.1f} minutes)\n"
                f"  Letting Zoho's rate limit window reset...\n"
                f"  {'='*50}"
            )
            time.sleep(self.cooldown_duration)
            logger.info("  Cooldown complete — resuming extraction...")
            return 0  # Reset counter

        return request_counter

    # -------------------------------------------------------------------------
    # Helpers
    # -------------------------------------------------------------------------

    def _log_response_debug(self, response) -> None:
        """Log debug info about a failed response."""
        logger.error(f"  Status: {response.status_code}")
        logger.error(f"  Content-Type: {response.headers.get('Content-Type', 'unknown')}")
        text = response.text[:500] if response.text else '(empty)'
        if '<html' in text.lower():
            logger.error("  Response is HTML — credentials likely expired")
            logger.error(f"  Recapture: python save_curl.py {self.client_name}")
        else:
            logger.error(f"  Response preview: {text}")
