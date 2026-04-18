"""
Zoho Field Analyzer - Analysis CLI

Usage:
  python analyze.py --client blades --app crm
  python analyze.py --client blades --app recruit
  python analyze.py --client blades --app all
"""
import argparse
import sys
import logging
from pathlib import Path

from src.analyzers.main import run_analysis, run_recruit_analysis
from src.analyzers.creator_ds_parser import parse_ds_file
from src.analyzers.creator_html_builder import build_creator_html
from src.analyzers.alerts.runner import run_alerts

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


def _find_raw_dir(data_root: Path, client: str, app: str) -> Path | None:
    """
    Find raw data directory for an app, trying new layout then legacy.

    New:    data/<client>/raw/<app>/
    Legacy: data/<client>/raw/              (crm)
            data/<client>-<app>/raw/        (recruit, flow)
    """
    # New layout
    new_path = data_root / client / 'raw' / app
    if new_path.exists():
        return new_path

    if app == 'crm':
        # Legacy CRM: data/<client>/raw/ (contains modules/, blueprints/, etc.)
        legacy = data_root / client / 'raw'
        if legacy.exists() and (legacy / 'modules').exists():
            return legacy
    else:
        # Legacy non-CRM: data/<client>-<app>/raw/
        legacy = data_root / f"{client}-{app}" / 'raw'
        if legacy.exists():
            return legacy

    return None


def _find_output_dir(data_root: Path, client: str, app: str = None) -> Path:
    """
    Get output directory.

    New:    data/<client>/output/           (crm)
            data/<client>/output/recruit/   (recruit)
    """
    base = data_root / client / 'output'
    if app and app != 'crm':
        return base / app
    return base


def main():
    parser = argparse.ArgumentParser(
        description='Zoho Field Analyzer - Generate field analysis & HTML reports',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python analyze.py --client blades --app crm
  python analyze.py --client blades --app recruit
  python analyze.py --client blades --app creator
  python analyze.py --client blades --app all
        """,
    )
    parser.add_argument('--client', required=True, help='Client name (e.g. blades)')
    parser.add_argument('--app', required=True, choices=['crm', 'recruit', 'creator', 'all'],
                        help='App to analyze (crm, recruit, creator, or all)')
    parser.add_argument('--data-dir', type=Path, default=Path('data'),
                        help='Base data directory (default: data/)')

    args = parser.parse_args()

    apps_to_run = ['crm', 'recruit', 'creator'] if args.app == 'all' else [args.app]

    for app in apps_to_run:
        # Creator uses a different flow
        if app == 'creator':
            creator_dir = args.data_dir / args.client / 'raw' / 'creator'
            if not creator_dir.exists():
                if args.app == 'all':
                    logger.info("No creator data found, skipping")
                    continue
                logger.error(f"No creator data found at {creator_dir}")
                sys.exit(1)

            ds_files = sorted(creator_dir.glob('*.ds'))
            if not ds_files:
                if args.app == 'all':
                    logger.info("No .ds files found, skipping creator")
                    continue
                logger.error(f"No .ds files found in {creator_dir}")
                sys.exit(1)

            output_dir = _find_output_dir(args.data_dir, args.client)
            for ds_file in ds_files:
                logger.info(f"Analyzing Creator app: {ds_file.name}")
                parsed_app = parse_ds_file(ds_file)
                html_name = f"{args.client}_creator_{parsed_app.name.replace(' ', '_')}.html"
                build_creator_html(parsed_app, output_dir / html_name)
            continue

        raw_dir = _find_raw_dir(args.data_dir, args.client, app)

        if not raw_dir:
            if args.app == 'all':
                logger.info(f"No {app} data found for {args.client}, skipping")
                continue
            logger.error(f"No {app} data found for {args.client}")
            logger.error(f"Looked for: data/{args.client}/raw/{app}/ and legacy paths")
            sys.exit(1)

        output_dir = _find_output_dir(args.data_dir, args.client, app)
        client_name = args.client.replace('-', ' ').title()
        if app == 'recruit':
            client_name = f"{client_name} Recruit"

        logger.info(f"Raw data: {raw_dir}")
        logger.info(f"Output:   {output_dir}")
        logger.info("")

        if app == 'crm':
            run_analysis(raw_dir, output_dir, client_name=client_name)

            # Run consolidated alerts report after CRM analysis
            # (uses data from raw/crm/ and raw/flow/)
            raw_root = raw_dir.parent  # data/<client>/raw/
            try:
                run_alerts(raw_root, output_dir, client_name=client_name)
            except Exception as e:
                logger.warning(f"Alert report failed: {e}")

        elif app == 'recruit':
            run_recruit_analysis(raw_dir, output_dir, client_name=client_name)


if __name__ == '__main__':
    main()
