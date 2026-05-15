"""
Zoho Field Analyzer - Extraction CLI

Usage:
  python extract.py --client blades --app crm --meta modules
  python extract.py --client blades --app crm --meta all
  python extract.py --client blades --app flow --meta connections
  python extract.py --client blades --app recruit --meta blueprints --with-transitions
"""
import argparse
import sys
import logging
from pathlib import Path

from src.api.zoho_client import ZohoAPIClient, load_credentials
from src.utils.logging_config import setup_logging

# Extractor imports
from src.extractors.functions import FunctionsExtractor
from src.extractors.workflows import WorkflowsExtractor
from src.extractors.blueprints import BlueprintsExtractor
from src.extractors.modules import ModulesExtractor
from src.extractors.cadences import CadencesExtractor
from src.extractors.schedules import SchedulesExtractor
from src.extractors.assignment_rules import AssignmentRulesExtractor
from src.extractors.connections import ConnectionsExtractor
from src.extractors.templates import TemplatesExtractor
from src.extractors.recruit.functions import RecruitFunctionsExtractor
from src.extractors.recruit.modules import RecruitModulesExtractor
from src.extractors.recruit.workflows import RecruitWorkflowsExtractor
from src.extractors.recruit.blueprints import RecruitBlueprintsExtractor
from src.extractors.flow.functions import FlowFunctionsExtractor
from src.extractors.flow.flows import FlowFlowsExtractor
from src.extractors.flow.connections import FlowConnectionsExtractor
from src.extractors.analytics.workspaces import AnalyticsWorkspacesExtractor
from src.extractors.books.workflows import BooksWorkflowsExtractor
from src.extractors.books.functions import BooksFunctionsExtractor

logger = logging.getLogger(__name__)

# Registry: app -> meta_type -> extractor_class
APP_REGISTRY = {
    'crm': {
        'modules': ModulesExtractor,
        'blueprints': BlueprintsExtractor,
        'workflows': WorkflowsExtractor,
        'functions': FunctionsExtractor,
        'cadences': CadencesExtractor,
        'schedules': SchedulesExtractor,
        'assignment_rules': AssignmentRulesExtractor,
        'connections': ConnectionsExtractor,
        'templates': TemplatesExtractor,
    },
    'recruit': {
        'modules': RecruitModulesExtractor,
        'blueprints': RecruitBlueprintsExtractor,
        'workflows': RecruitWorkflowsExtractor,
        'functions': RecruitFunctionsExtractor,
    },
    'flow': {
        'flows': FlowFlowsExtractor,
        'functions': FlowFunctionsExtractor,
        'connections': FlowConnectionsExtractor,
    },
    'analytics': {
        'workspaces': AnalyticsWorkspacesExtractor,
    },
    'books': {
        'workflows': BooksWorkflowsExtractor,
        'functions': BooksFunctionsExtractor,
    },
}

# Connection test URLs per app
TEST_URLS = {
    'crm': 'https://{crm_domain}/crm/v6/settings/modules?status=visible',
    'recruit': 'https://recruit.zoho.com/recruit/v2/settings/modules',
    'flow': 'https://flow.zoho.com/rest/flow-deluge-functions/',
    'analytics': 'https://analytics.zoho.com/reportsapi/HOMEPAGEINFO',
    'books': 'https://books.zoho.com/api/v3/settings/workflows?page=1&per_page=1&filter_by=Entity.All%2CStatus.All&organization_id={org_id}',
}

# Meta types that skip connection test (HTML endpoints with different auth)
SKIP_TEST_METAS = {
    ('recruit', 'modules'),
    ('recruit', 'workflows'),
    ('recruit', 'blueprints'),
}

PRODUCT_DOMAINS = {
    'crm': 'crm.zoho.com',
    'recruit': 'recruit.zoho.com',
    'flow': 'flow.zoho.com',
    'analytics': 'analytics.zoho.com',
    'books': 'books.zoho.com',
}


def build_extractor(extractor_class, client, output_dir, client_name, creds, args):
    """Instantiate extractor with the appropriate constructor args."""

    # Blueprints (CRM) — needs org_id, optional blueprint_id, transitions, rate limiting
    if extractor_class is BlueprintsExtractor:
        return extractor_class(
            client, output_dir, client_name,
            org_id=creds['org_id'],
            blueprint_id=args.blueprint_id,
            module=args.blueprint_module,
            with_transitions=args.with_transitions,
            rate_limit_config=creds.get('rate_limiting', {}),
        )

    # Workflows (CRM) — optional field updates
    if extractor_class is WorkflowsExtractor:
        return extractor_class(
            client, output_dir, client_name,
            with_field_updates=True,
        )

    # Recruit blueprints — transitions + status filter
    if extractor_class is RecruitBlueprintsExtractor:
        return extractor_class(
            client, output_dir, client_name,
            with_transitions=args.with_transitions,
            status_filter=args.status,
        )

    # Recruit modules / workflows — need org_id + rate limiting
    if extractor_class in (RecruitModulesExtractor, RecruitWorkflowsExtractor):
        return extractor_class(
            client, output_dir, client_name,
            org_id=creds['org_id'],
            rate_limit_config=creds.get('rate_limiting', {}),
        )

    # Flow flows — rate limiting
    if extractor_class is FlowFlowsExtractor:
        return extractor_class(
            client, output_dir, client_name,
            rate_limit_config=creds.get('rate_limiting', {}),
        )

    # Analytics workspaces — rate limiting
    if extractor_class is AnalyticsWorkspacesExtractor:
        return extractor_class(
            client, output_dir, client_name,
            rate_limit_config=creds.get('rate_limiting', {}),
        )

    # Books extractors — need org_id
    if extractor_class in (BooksWorkflowsExtractor, BooksFunctionsExtractor):
        return extractor_class(
            client, output_dir, client_name,
            org_id=creds['org_id'],
        )

    # CRM templates — rate limiting (HTML detail pages are heavy)
    if extractor_class is TemplatesExtractor:
        return extractor_class(
            client, output_dir, client_name,
            rate_limit_config=creds.get('rate_limiting', {}),
        )

    # Default: (client, output_dir, client_name)
    return extractor_class(client, output_dir, client_name)


def main():
    parser = argparse.ArgumentParser(
        description='Extract data from Zoho',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python extract.py --client blades --app crm --meta modules
  python extract.py --client blades --app crm --meta all
  python extract.py --client blades --app recruit --meta blueprints --with-transitions
  python extract.py --client blades --app flow --meta flows connections
  python extract.py --client blades --app analytics --meta workspaces
        """,
    )
    parser.add_argument('--client', required=True, help='Client name (e.g. blades)')
    parser.add_argument('--app', required=True, choices=list(APP_REGISTRY.keys()),
                        help='Zoho application')
    parser.add_argument('--meta', nargs='+', required=True,
                        help='Meta types to extract (or "all")')
    parser.add_argument('--with-transitions', action=argparse.BooleanOptionalAction,
                        default=True,
                        help='Fetch per-transition details for blueprints '
                             '(default: True). Use --no-with-transitions to skip.')
    parser.add_argument('--with-field-updates', action='store_true',
                        help='Fetch field update details for workflows')
    parser.add_argument('--status', help='Filter blueprints by status (active, inactive, draft)')
    parser.add_argument('--blueprint-id', help='Extract a specific blueprint by ID')
    parser.add_argument('--blueprint-module', help='Module for --blueprint-id')
    parser.add_argument('--config-dir', type=Path, default=Path('config'))
    parser.add_argument('--data-dir', type=Path, default=Path('data'))

    args = parser.parse_args()

    # Resolve meta types
    app_metas = APP_REGISTRY[args.app]
    if args.meta == ['all']:
        meta_types = list(app_metas.keys())
    else:
        meta_types = args.meta
        for m in meta_types:
            if m not in app_metas:
                valid = ', '.join(app_metas.keys())
                parser.error(f"Unknown meta '{m}' for app '{args.app}'. Valid: {valid}")

    if args.blueprint_id and not args.blueprint_module:
        parser.error("--blueprint-module required with --blueprint-id")

    # Setup logging
    log_dir = Path('logs')
    setup_logging(log_dir=log_dir)

    logger.info("=" * 60)
    logger.info("ZOHO FIELD ANALYZER -- DATA EXTRACTION")
    logger.info("=" * 60)
    logger.info(f"Client: {args.client}")
    logger.info(f"App: {args.app}")
    logger.info(f"Meta: {', '.join(meta_types)}")
    logger.info("")

    # Load credentials
    try:
        creds = load_credentials(args.client, config_dir=args.config_dir, app=args.app)
    except FileNotFoundError as e:
        logger.error(str(e))
        sys.exit(1)

    # Create API client
    client = ZohoAPIClient(
        cookie=creds['cookie'],
        csrf_token=creds['csrf_token'],
        org_id=creds['org_id'],
        static_token=creds.get('static_token'),
        all_headers=creds.get('all_headers'),
        crm_domain=creds.get('crm_domain'),
    )

    # Connection test (skip for HTML-auth metas)
    skip_test = all((args.app, m) in SKIP_TEST_METAS for m in meta_types)
    if not skip_test:
        test_url = TEST_URLS.get(args.app, '').format(
            crm_domain=client.crm_domain, org_id=creds['org_id'])
        domain = PRODUCT_DOMAINS.get(args.app, client.crm_domain)
        if args.app == 'crm' and client.crm_domain != 'crm.zoho.com':
            domain = client.crm_domain
        logger.info(f"Testing credentials against {args.app} ({domain})...")
        if not client.test_connection(test_url=test_url):
            logger.error(f"Credential test failed! Run: python save_curl.py {args.client}")
            sys.exit(1)
        logger.info("")

    # Output directory: data/<client>/raw/<app>/
    output_dir = args.data_dir / args.client / 'raw' / args.app
    output_dir.mkdir(parents=True, exist_ok=True)
    logger.info(f"Output directory: {output_dir}")
    logger.info("")

    # Run extractors
    results = {}
    for meta in meta_types:
        extractor_class = app_metas[meta]
        logger.info(f"Running {meta} extractor...")

        try:
            extractor = build_extractor(
                extractor_class, client, output_dir, args.client, creds, args
            )
            result = extractor.run()
            results[meta] = result
            logger.info(f"Completed {meta} extraction\n")
        except Exception as e:
            logger.error(f"Failed {meta}: {e}", exc_info=True)
            results[meta] = {'status': 'error', 'error': str(e)}
            if args.meta == ['all']:
                logger.warning(f"Skipping {meta}, continuing with next...\n")
                continue
            sys.exit(1)

    # Summary
    print("\nExtraction Summary:")
    print("=" * 60)
    for name, result in results.items():
        if not isinstance(result, dict):
            continue
        status = result.get('status', 'unknown')
        stats = result.get('stats', {})
        print(f"\n{name.upper()}:")
        print(f"  Status: {status}")
        if 'total' in stats:
            print(f"  Total: {stats['total']}")
            print(f"  Successful: {stats['successful']}")
            print(f"  Failed: {stats['failed']}")
    print("\n" + "=" * 60)


if __name__ == '__main__':
    main()
