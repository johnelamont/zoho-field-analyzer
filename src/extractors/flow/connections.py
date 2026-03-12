"""
Zoho Flow Connections Extractor
Extracts all connections (connectors) from Zoho Flow

Endpoint: GET https://flow.zoho.com/rest/connections/
Returns JSON list of all connections configured in the Flow account.

Credentials: Flow uses flow.zoho.com cookies (separate from CRM and Recruit).
"""
from pathlib import Path
from typing import Dict, Any
import logging

from ..base import BaseExtractor
from ...api.zoho_client import ZohoAPIClient

logger = logging.getLogger(__name__)

CONNECTIONS_URL = 'https://flow.zoho.com/rest/connections/'


class FlowConnectionsExtractor(BaseExtractor):
    """Extract connections from Zoho Flow"""

    def __init__(self, client: ZohoAPIClient, output_dir: Path, client_name: str):
        super().__init__(client, output_dir, client_name)
        self.connections_dir = output_dir / 'connections'
        self.connections_dir.mkdir(exist_ok=True)

    def get_extractor_name(self) -> str:
        return "connections"

    def extract(self) -> Dict[str, Any]:
        """Extract all Flow connections."""
        logger.info("Fetching Flow connections...")

        try:
            response = self.client.session.get(CONNECTIONS_URL)

            if response.status_code != 200:
                logger.error(f"Error fetching connections: {response.status_code}")
                if response.text and '<html' in response.text[:200].lower():
                    logger.error("Got HTML response -- credentials likely expired")
                else:
                    logger.error(f"Response: {response.text[:500]}")
                return {'status': 'error', 'stats': self.stats}

            if not response.text or not response.text.strip():
                logger.error("Empty response body (credentials may be expired)")
                return {'status': 'error', 'stats': self.stats}

            data = response.json()

            # Save raw response
            self.save_json(data, 'connections/connections.json')

            # Count connections
            connections = data if isinstance(data, list) else data.get('connections', [data])
            self.stats['total'] = len(connections)
            self.stats['successful'] = len(connections)

            logger.info(f"Saved {len(connections)} connections")

            return {
                'status': 'success',
                'stats': self.stats,
            }

        except Exception as e:
            logger.error(f"Exception fetching connections: {e}")
            return {'status': 'error', 'stats': self.stats}
