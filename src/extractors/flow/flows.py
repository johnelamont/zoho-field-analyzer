"""
Zoho Flow Flows Extractor
Extracts all flows (workflow automations) from Zoho Flow

API pattern:
  List:   GET https://flow.zoho.com/rest/flows/
          Returns: { "flows": [...] } (no pagination, all at once)
  Detail: GET https://flow.zoho.com/users/workflows?linkName={link_name}
          Returns: Flow configuration JSON (can be very large)
          Uses link_name from the list response

Note: Flow responses can be extremely large (multi-MB JSON), so we use
paced extraction with delays between requests to avoid overwhelming
the server and to handle potential rate limits.

Credentials: Flow uses flow.zoho.com cookies (separate from CRM and Recruit).
  Capture cURL from Flow DevTools, save as a separate client:
    python save_curl.py blades-flow
"""
from pathlib import Path
from typing import Dict, Any, List, Optional
import logging
import time

from ..base import BaseExtractor
from ...api.zoho_client import ZohoAPIClient

logger = logging.getLogger(__name__)

LIST_URL = 'https://flow.zoho.com/rest/flows/'
DETAIL_URL = 'https://flow.zoho.com/users/workflows'
CONNECTIONS_URL = 'https://flow.zoho.com/rest/connections/'


class FlowFlowsExtractor(BaseExtractor):
    """Extract flows (workflow automations) from Zoho Flow"""

    def __init__(self, client: ZohoAPIClient, output_dir: Path, client_name: str,
                 flow_id: Optional[str] = None,
                 rate_limit_config: Optional[Dict[str, Any]] = None):
        """
        Initialize flows extractor

        Args:
            client: Zoho API client
            output_dir: Output directory
            client_name: Client name
            flow_id: Optional specific flow ID to extract
            rate_limit_config: Rate limiting configuration from YAML
        """
        super().__init__(client, output_dir, client_name)
        self.flows_dir = output_dir / 'flows'
        self.flows_dir.mkdir(exist_ok=True)
        self.flow_id = flow_id

        # Rate limiting configuration (similar to blueprints)
        self.rate_limit_config = rate_limit_config or {}
        self.base_delay = self.rate_limit_config.get('base_delay', 2.0)
        cooldown_config = self.rate_limit_config.get('cooldown', {})
        self.cooldown_enabled = cooldown_config.get('enabled', True)
        self.cooldown_after = cooldown_config.get('after_requests', 50)
        self.cooldown_duration = cooldown_config.get('duration', 120)  # 2 minutes default

    def get_extractor_name(self) -> str:
        return "flows"

    def get_all_flows(self) -> List[Dict[str, Any]]:
        """
        Get list of all flows.

        Endpoint: GET /rest/flows/
        Returns all flows at once (no pagination).
        Response: { "flows": [...] }
        """
        logger.info("Fetching all flows...")

        url = LIST_URL

        try:
            response = self.client.session.get(url)

            if response.status_code != 200:
                logger.error(f"  Error: {response.status_code}")
                if response.text and '<html' in response.text[:200].lower():
                    logger.error("  Got HTML response -- credentials likely expired")
                    logger.error("  Flow needs its own credentials (separate from CRM/Recruit)")
                    logger.error(f"  Response preview: {response.text[:300]}")
                else:
                    logger.error(f"  Response: {response.text[:500]}")
                return []

            data = response.json()
            flows = data.get('flows', [])

            logger.info(f"Found {len(flows)} flows")
            return flows

        except Exception as e:
            logger.error(f"  Exception fetching flows: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return []

    def get_flow_details(self, link_name: str) -> Optional[Dict[str, Any]]:
        """
        Get detailed flow configuration.

        Endpoint: GET /users/workflows?linkName={link_name}
        Returns: Full flow configuration (can be very large)

        Args:
            link_name: Flow link name (from list response)

        Returns:
            Flow details or None
        """
        url = DETAIL_URL
        params = {'linkName': link_name}

        try:
            response = self.client.session.get(url, params=params)

            if response.status_code != 200:
                logger.warning(f"  Error getting flow details: {response.status_code}")

                # Check for rate limiting
                if response.text and '<html' in response.text[:200].lower():
                    logger.warning(f"  Rate limited! Got HTML instead of JSON")
                    return None

                logger.warning(f"  Response preview: {response.text[:300]}")
                return None

            data = response.json()

            # Log size of response for monitoring
            response_size = len(response.text)
            size_mb = response_size / (1024 * 1024)
            if size_mb > 1.0:
                logger.info(f"  Large response: {size_mb:.2f} MB")

            return data

        except Exception as e:
            logger.error(f"  Exception getting flow {link_name}: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return None

    def get_connections(self) -> Optional[List[Dict[str, Any]]]:
        """
        Get list of all Flow connections (connectors).

        Endpoint: GET /rest/connections/
        Returns: JSON list of connections
        """
        logger.info("Fetching Flow connections...")

        try:
            response = self.client.session.get(CONNECTIONS_URL)

            if response.status_code != 200:
                logger.error(f"  Error fetching connections: {response.status_code}")
                if response.text and '<html' in response.text[:200].lower():
                    logger.error("  Got HTML response -- credentials likely expired")
                else:
                    logger.error(f"  Response: {response.text[:500]}")
                return None

            data = response.json()
            logger.info(f"Fetched connections successfully")
            return data

        except Exception as e:
            logger.error(f"  Exception fetching connections: {e}")
            return None

    def extract_single_flow(self, flow_id: str) -> Dict[str, Any]:
        """
        Extract a single specific flow

        Args:
            flow_id: Flow link_name to extract

        Returns:
            Extraction results
        """
        logger.info(f"Extracting single flow: {flow_id}")

        self.stats['total'] = 1

        # For single flow extraction, flow_id is actually the link_name
        details = self.get_flow_details(flow_id)

        if details:
            flow_name = details.get('flow_name', flow_id)
            status = details.get('status', 'unknown')

            # Save flow details
            filename = f"{self.sanitize_filename(flow_name)} - {flow_id}.json"
            self.save_json(details, f"flows/{filename}")

            self.stats['successful'] = 1
            logger.info(f"[OK] Saved flow {flow_id}")

            return {
                'status': 'success',
                'stats': self.stats,
                'flow': {
                    'link_name': flow_id,
                    'name': flow_name,
                    'status': status,
                    'filename': filename,
                    'details': details
                }
            }
        else:
            self.stats['failed'] = 1
            logger.error(f"[FAIL] Failed to get flow {flow_id}")

            return {
                'status': 'failed',
                'stats': self.stats,
                'error': 'Could not retrieve flow details'
            }

    def extract(self) -> Dict[str, Any]:
        """
        Extract all flows or a single flow

        Returns:
            Extraction results
        """
        # If specific flow ID provided, extract just that one
        if self.flow_id:
            return self.extract_single_flow(self.flow_id)

        # Otherwise, extract all flows
        flows = self.get_all_flows()
        self.stats['total'] = len(flows)

        if not flows:
            logger.warning("No flows found!")
            # Still extract connections even if no flows
            connections = self.get_connections()
            if connections is not None:
                self.save_json(connections, 'connections.json')
                logger.info("Saved connections.json")
            return {
                'status': 'no_data',
                'stats': self.stats
            }

        failed_items = []
        all_flows_data = []
        successful_requests = 0

        # Log rate limiting settings
        if self.cooldown_enabled:
            logger.info(f"Rate limiting: {self.base_delay}s delay, cooldown every {self.cooldown_after} requests ({self.cooldown_duration}s)")
        else:
            logger.info(f"Rate limiting: {self.base_delay}s delay (cooldown disabled)")

        for i, flow in enumerate(flows, 1):
            link_name = flow.get('link_name')
            flow_id = flow.get('user_workflow_id')
            display_name = flow.get('display_name', link_name)
            flow_name = display_name
            status = flow.get('status', 'unknown')
            folder = flow.get('folder_name', 'No Folder')

            if not link_name:
                logger.warning(f"[{i}/{len(flows)}] Skipping flow - no link_name: {flow_name}")
                self.stats['failed'] += 1
                failed_items.append({
                    'name': flow_name,
                    'id': flow_id,
                    'folder': folder,
                    'reason': 'No link_name in response'
                })
                continue

            logger.info(f"[{i}/{len(flows)}] Extracting: {flow_name} ({folder}) - {status}")

            try:
                # Get detailed flow configuration using link_name
                details = self.get_flow_details(link_name)

                if details:
                    # Combine metadata with details
                    full_data = {
                        'metadata': flow,
                        'details': details
                    }

                    # Save flow data: display_name - link_name - user_workflow_id
                    filename = f"{self.sanitize_filename(display_name)} - {link_name} - {flow_id}.json"
                    self.save_json(full_data, f"flows/{filename}")

                    all_flows_data.append({
                        'id': flow_id,
                        'link_name': link_name,
                        'name': flow_name,
                        'status': status,
                        'folder': folder,
                        'filename': filename
                    })

                    self.stats['successful'] += 1
                    successful_requests += 1
                    logger.info(f"  [OK] Saved")
                else:
                    reason = "No details in response"
                    logger.warning(f"  [FAIL] {reason}")
                    failed_items.append({
                        'name': flow_name,
                        'id': flow_id,
                        'folder': folder,
                        'reason': reason
                    })
                    self.stats['failed'] += 1

            except Exception as e:
                reason = str(e)
                logger.error(f"  [FAIL] {reason}")
                failed_items.append({
                    'name': flow_name,
                    'id': flow_id,
                    'folder': folder,
                    'reason': reason
                })
                self.stats['failed'] += 1

            # Check if we need to take a cooldown break
            if (self.cooldown_enabled and
                i > 0 and
                i % self.cooldown_after == 0 and
                i < len(flows)):  # Don't cooldown on last request
                logger.info("")
                logger.info(f"  ========================================")
                logger.info(f"  COOLDOWN: Completed {i} flows")
                logger.info(f"  Pausing for {self.cooldown_duration} seconds ({self.cooldown_duration/60:.1f} minutes)")
                logger.info(f"  This allows rate limits to reset...")
                logger.info(f"  ========================================")
                logger.info("")
                time.sleep(self.cooldown_duration)
                logger.info(f"  Cooldown complete - resuming extraction...")
                logger.info("")
            # Regular delay between requests (unless last item)
            elif i < len(flows):
                logger.info(f"  Waiting {self.base_delay:.1f}s before next request...")
                time.sleep(self.base_delay)

        # Extract connections list
        connections = self.get_connections()
        if connections is not None:
            self.save_json(connections, 'connections.json')
            logger.info("Saved connections.json")

        # Save master index
        self.save_json(all_flows_data, 'flows_index.json')

        # Save failed log
        if failed_items:
            self.save_failed_log(failed_items)

        return {
            'status': 'success',
            'stats': self.stats,
            'flows': all_flows_data,
            'failed': failed_items
        }


def main():
    """Standalone execution for testing"""
    import sys
    print("This extractor should be run through the main extraction script")
    print("Usage: python -m src.extractors.main --client CLIENT_NAME --extract flow_flows")
    sys.exit(1)


if __name__ == '__main__':
    main()
