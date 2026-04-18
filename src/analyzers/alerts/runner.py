"""
Alert Runner

Orchestrates all alert checks and produces the consolidated HTML report.
Add new alert sources by importing their check functions and calling them
inside `run_alerts()`.
"""
import logging
from pathlib import Path

from .collector import AlertCollector
from .html_builder import build_alerts_html
from .connections_alerts import check_connections
from .disabled_fields_alerts import check_disabled_fields

logger = logging.getLogger(__name__)


def run_alerts(raw_root: Path, output_dir: Path, client_name: str = "Client") -> Path:
    """Run all alert checks and generate the consolidated HTML report.

    Args:
        raw_root: Path to data/<client>/raw/ (parent of crm/, flow/, etc.)
        output_dir: Path to data/<client>/output/
        client_name: Display name for the report banner.

    Returns:
        Path to the generated HTML file.
    """
    logger.info(f"Running alert checks on {raw_root}")
    collector = AlertCollector()

    # --- Alert sources ---
    collector.add_many(check_connections(raw_root))
    collector.add_many(check_disabled_fields(output_dir))
    # (future alert sources register here)

    logger.info(f"Found {collector.count()} alert(s): "
                f"{collector.count_by_severity()}")

    # Generate HTML
    filename = f"{client_name.lower().replace(' ', '_')}_alerts.html"
    output_path = output_dir / filename
    return build_alerts_html(collector, output_path, client_name=client_name)
