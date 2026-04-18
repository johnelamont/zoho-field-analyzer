"""
CRM Connections Extractor
Extracts Deluge connections (connectors) configured in Zoho CRM.

Endpoint: GET https://crm.zoho.com/crm/v2/settings/connectors
Returns: Single JSON document with all connection definitions.
"""
from pathlib import Path
from typing import Dict, Any
import logging

from .base import BaseExtractor
from ..api.zoho_client import ZohoAPIClient

logger = logging.getLogger(__name__)


class ConnectionsExtractor(BaseExtractor):
    """Extract connections (connectors) from Zoho CRM."""

    def __init__(self, client: ZohoAPIClient, output_dir: Path, client_name: str):
        super().__init__(client, output_dir, client_name)
        self.connections_dir = output_dir / 'connections'
        self.connections_dir.mkdir(exist_ok=True)

    def get_extractor_name(self) -> str:
        return "connections"

    def extract(self) -> Dict[str, Any]:
        """Extract CRM connections as a single JSON file."""
        logger.info("Fetching CRM connections...")

        url = f"https://{self.client.crm_domain}/crm/v2/settings/connectors"

        try:
            response = self.client.session.get(url)

            if response.status_code != 200:
                logger.error(f"Error getting connections: {response.status_code}")
                logger.error(f"Response body: {response.text[:500]}")
                return {'status': 'error', 'stats': self.stats}

            data = response.json()
            self.save_json(data, 'connections/all_connections.json')
            self.stats['total'] = 1
            self.stats['successful'] = 1

            return {'status': 'success', 'stats': self.stats}

        except Exception as e:
            logger.error(f"Exception extracting connections: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return {'status': 'error', 'stats': self.stats}
