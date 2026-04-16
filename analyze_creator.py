"""
Zoho Creator Field Analysis CLI

Parses Creator .ds export files and generates a self-contained HTML
field analysis report for each application.

Usage:
  python analyze_creator.py --client lenaswigs
  python analyze_creator.py --client lenaswigs --file Customer_Portal.ds
"""
import argparse
import logging
from pathlib import Path

from src.analyzers.creator_ds_parser import parse_ds_file
from src.analyzers.creator_html_builder import build_creator_html

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


def main():
    parser = argparse.ArgumentParser(description='Analyze Zoho Creator .ds files')
    parser.add_argument('--client', required=True, help='Client name')
    parser.add_argument('--file', help='Specific .ds file to analyze (default: all)')
    parser.add_argument('--data-dir', type=Path, default=Path('data'),
                        help='Data directory root')

    args = parser.parse_args()

    creator_dir = args.data_dir / args.client / 'raw' / 'creator'
    output_dir = args.data_dir / args.client / 'output'

    if not creator_dir.exists():
        logger.error(f"Creator directory not found: {creator_dir}")
        logger.error(f"Expected .ds files in: {creator_dir}")
        return

    # Find .ds files
    if args.file:
        ds_files = [creator_dir / args.file]
        if not ds_files[0].exists():
            logger.error(f"File not found: {ds_files[0]}")
            return
    else:
        ds_files = sorted(creator_dir.glob('*.ds'))

    if not ds_files:
        logger.error(f"No .ds files found in {creator_dir}")
        return

    logger.info(f"Found {len(ds_files)} .ds file(s) to analyze")
    output_dir.mkdir(parents=True, exist_ok=True)

    for ds_file in ds_files:
        logger.info(f"")
        logger.info(f"{'=' * 60}")
        logger.info(f"Analyzing: {ds_file.name}")
        logger.info(f"{'=' * 60}")

        try:
            app = parse_ds_file(ds_file)

            # Generate HTML report
            html_filename = f"{args.client}_creator_{app.name.replace(' ', '_')}.html"
            html_path = output_dir / html_filename
            build_creator_html(app, html_path)

            # Print summary
            total_fields = sum(len(f.fields) for f in app.forms.values())
            referenced = sum(
                1 for f in app.forms.values()
                for fld in f.fields.values()
                if fld.read_by or fld.written_by or fld.evaluated_by
            )

            logger.info(f"")
            logger.info(f"Summary: {app.name}")
            logger.info(f"  Forms: {len(app.forms)}")
            logger.info(f"  Fields: {total_fields} ({referenced} referenced)")
            logger.info(f"  Reports: {len(app.reports)}")
            logger.info(f"  Workflows: {len(app.workflows)}")
            logger.info(f"  Functions: {len(app.functions)}")
            logger.info(f"  Output: {html_path}")

        except Exception as e:
            logger.error(f"Failed to analyze {ds_file.name}: {e}", exc_info=True)

    logger.info(f"\nDone.")


if __name__ == '__main__':
    main()
