"""
Connection-based alert checks.

Flags:
  - CRM connections with connectorType == "oauth2" (deprecated)
  - CRM connections with isConnected == false
  - Flow connections with status == 2 (disconnected)
  - Flow connections with service.is_deprecated == true
  - Flow connections with service.is_app_expired == true
"""
import json
import logging
from pathlib import Path
from typing import List

from .collector import Alert, Severity

logger = logging.getLogger(__name__)


def check_connections(raw_root: Path) -> List[Alert]:
    """Run all connection-related alert checks.

    Args:
        raw_root: Path to data/<client>/raw/ (parent of crm/, flow/, etc.)

    Returns:
        List of Alert objects.
    """
    alerts = []
    alerts.extend(_check_crm_connections(raw_root / 'crm' / 'connections' / 'all_connections.json'))

    # Flow data may live at either path — prefer nested, fall back to flat
    flow_nested = raw_root / 'flow' / 'connections' / 'connections.json'
    flow_flat = raw_root / 'flow' / 'connections.json'
    if flow_nested.exists():
        alerts.extend(_check_flow_connections(flow_nested))
    elif flow_flat.exists():
        alerts.extend(_check_flow_connections(flow_flat))
    return alerts


def _check_crm_connections(path: Path) -> List[Alert]:
    """Check CRM connections for oauth2 and disconnected state."""
    if not path.exists():
        return []

    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except Exception as e:
        logger.warning(f"Could not parse {path}: {e}")
        return []

    # Nested structure: crm_connectors.connection_list.connections
    conns = (data.get('crm_connectors', {})
             .get('connection_list', {})
             .get('connections', []))

    alerts = []
    for conn in conns:
        name = conn.get('displayName') or conn.get('name') or 'unnamed'
        conn_id = conn.get('id', '')
        connector = conn.get('connector', {})
        service = connector.get('displayName') or connector.get('name') or ''
        # connectorType lives under nested connector object, with a top-level fallback
        connector_type = connector.get('connectorType') or conn.get('connectorType') or ''

        if connector_type == 'oauth2':
            alerts.append(Alert(
                source='CRM',
                category='Deprecated Connector',
                name=name,
                details=f"Connector type 'oauth2' is deprecated"
                        + (f" (service: {service})" if service else ""),
                severity=Severity.WARNING,
                source_id=conn_id,
            ))

        if conn.get('isConnected') is False:
            alerts.append(Alert(
                source='CRM',
                category='Disconnected',
                name=name,
                details=f"Connection is not currently connected"
                        + (f" (service: {service})" if service else ""),
                severity=Severity.WARNING,
                source_id=conn_id,
            ))

    return alerts


def _check_flow_connections(path: Path) -> List[Alert]:
    """Check Flow connections for disconnected, deprecated, or expired state."""
    if not path.exists():
        return []

    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except Exception as e:
        logger.warning(f"Could not parse {path}: {e}")
        return []

    conns = data.get('connections', [])
    if not conns:
        return []

    alerts = []
    for conn in conns:
        name = conn.get('display_name') or conn.get('link_name') or 'unnamed'
        conn_id = conn.get('connection_id', '')
        service = conn.get('service', {})
        service_name = service.get('display_name') or service.get('link_name') or ''

        # status 1 = connected/active, 2 = disconnected, other = unknown
        status = conn.get('status')
        if status == 2:
            alerts.append(Alert(
                source='Flow',
                category='Disconnected',
                name=name,
                details=f"Connection status is disconnected (status=2)"
                        + (f" (service: {service_name})" if service_name else ""),
                severity=Severity.WARNING,
                source_id=conn_id,
            ))

        if service.get('is_deprecated') is True:
            alerts.append(Alert(
                source='Flow',
                category='Deprecated Connector',
                name=name,
                details=f"Underlying service is marked deprecated"
                        + (f" (service: {service_name})" if service_name else ""),
                severity=Severity.WARNING,
                source_id=conn_id,
            ))

        if service.get('is_app_expired') is True:
            alerts.append(Alert(
                source='Flow',
                category='Expired Connector',
                name=name,
                details=f"Underlying service is marked expired"
                        + (f" (service: {service_name})" if service_name else ""),
                severity=Severity.CRITICAL,
                source_id=conn_id,
            ))

    return alerts
