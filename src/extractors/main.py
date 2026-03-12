"""
Main Extraction Script
Orchestrates all data extraction from Zoho CRM

Updated to use plain-text credential loading (no more YAML cookie issues).
"""
import argparse
import sys
from pathlib import Path
from typing import List, Dict, Any
import logging

from ..api.zoho_client import ZohoAPIClient, load_credentials
from ..utils.logging_config import setup_logging
from ..utils.file_helpers import (
    load_yaml, 
    get_client_raw_dir,
    list_clients
)

from .functions import FunctionsExtractor
from .workflows import WorkflowsExtractor
from .blueprints import BlueprintsExtractor
from .modules import ModulesExtractor
from .recruit.functions import RecruitFunctionsExtractor
from .recruit.modules import RecruitModulesExtractor
from .recruit.workflows import RecruitWorkflowsExtractor
from .recruit.blueprints import RecruitBlueprintsExtractor
from .flow.functions import FlowFunctionsExtractor
from .flow.flows import FlowFlowsExtractor
from .analytics.workspaces import AnalyticsWorkspacesExtractor

logger = logging.getLogger(__name__)


# Registry of available extractors
EXTRACTORS = {
    'functions': FunctionsExtractor,
    'workflows': WorkflowsExtractor,
    'blueprints': BlueprintsExtractor,
    'modules': ModulesExtractor,
    'recruit_functions': RecruitFunctionsExtractor,
    'recruit_modules': RecruitModulesExtractor,
    'recruit_workflows': RecruitWorkflowsExtractor,
    'recruit_blueprints': RecruitBlueprintsExtractor,
    'flow_functions': FlowFunctionsExtractor,
    'flow_flows': FlowFlowsExtractor,
    'analytics_workspaces': AnalyticsWorkspacesExtractor,
}

# Which Zoho product each extractor targets (for connection testing)
EXTRACTOR_PRODUCT = {
    'functions': 'crm',
    'workflows': 'crm',
    'blueprints': 'crm',
    'modules': 'crm',
    'recruit_functions': 'recruit',
    'recruit_modules': 'recruit',
    'recruit_workflows': 'recruit',
    'recruit_blueprints': 'recruit',
    'flow_functions': 'flow',
    'flow_flows': 'flow',
    'analytics_workspaces': 'analytics',
}

# Connection test URLs per product
# CRM URL uses {crm_domain} placeholder — replaced at runtime with client.crm_domain
PRODUCT_TEST_URLS = {
    'crm': 'https://{crm_domain}/crm/v2/settings/functions?type=org&start=1&limit=1',
    'recruit': 'https://recruit.zoho.com/recruit/v2/settings/functions?type=org&start=1&limit=1',
    'flow': 'https://flow.zoho.com/rest/flow-deluge-functions/',
    'analytics': 'https://analytics.zoho.com/reportsapi/HOMEPAGEINFO',
}

# Extractor-specific test URLs (override product defaults)
# Used when an extractor needs different authentication than the standard API
EXTRACTOR_TEST_URLS = {
    'recruit_modules': None,  # Skip test - uses HTML endpoints with different auth
    'recruit_workflows': None,  # Skip test - uses HTML endpoints with different auth
    'recruit_blueprints': None,  # Skip test - uses HTML endpoints with different auth
}


def load_client_config(client_name: str, config_dir: Path = None) -> Dict[str, Any]:
    """
    Load client configuration.
    
    Credentials come from plain text files: config/{client_name}/*.txt
    Other settings come from YAML: config/{client_name}.yaml (if exists)
    """
    if config_dir is None:
        config_dir = Path('config')
    
    # Load credentials from text files (preferred) or YAML (fallback)
    creds = load_credentials(client_name, config_dir)
    
    # Load additional config from YAML if it exists (rate limits, output settings, etc.)
    yaml_file = config_dir / f'{client_name}.yaml'
    if yaml_file.exists():
        config = load_yaml(yaml_file)
    else:
        config = {}
    
    # Inject credentials into config (overrides YAML values)
    config['zoho_credentials'] = creds
    
    return config


def create_api_client(config: Dict[str, Any]) -> ZohoAPIClient:
    """
    Create Zoho API client from configuration.
    
    Now properly passes static_token and uses cleaned credentials.
    """
    creds = config['zoho_credentials']
    extraction_settings = config.get('extraction', {})
    
    client = ZohoAPIClient(
        cookie=creds['cookie'],
        csrf_token=creds['csrf_token'],
        org_id=creds['org_id'],
        static_token=creds.get('static_token'),
        all_headers=creds.get('all_headers'),
        crm_domain=creds.get('crm_domain'),
        max_retries=extraction_settings.get('max_retries', 3),
        retry_delay=extraction_settings.get('retry_delay', 1.0),
    )
    
    return client


def run_extraction(client_name: str, extractor_names: List[str],
                   config_dir: Path = None, base_data_dir: Path = None,
                   blueprint_id: str = None, blueprint_module: str = None,
                   with_transitions: bool = False, with_field_updates: bool = False,
                   status_filter: str = None) -> Dict[str, Any]:
    """
    Run data extraction for specified extractors
    """
    # Load configuration
    config = load_client_config(client_name, config_dir)
    
    # Setup logging
    if 'output' in config and 'log_dir' in config['output']:
        log_dir = Path(config['output']['log_dir'])
    else:
        log_dir = Path('logs')
    
    log_level = config.get('output', {}).get('log_level', 'INFO')
    setup_logging(log_dir=log_dir, log_level=log_level)
    
    logger.info("=" * 60)
    logger.info("ZOHO FIELD ANALYZER -- DATA EXTRACTION")
    logger.info("=" * 60)
    logger.info(f"Client: {client_name}")
    logger.info(f"Extractors: {', '.join(extractor_names)}")
    if with_transitions:
        logger.info(f"With transitions: Yes")
    if with_field_updates:
        logger.info(f"With field updates: Yes")
    if status_filter:
        logger.info(f"Status filter: {status_filter}")
    logger.info("")
    
    # Create API client
    client = create_api_client(config)

    # Quick connection test before starting extraction
    # Check if any extractor has a specific test URL override
    test_url = None
    skip_test = False

    for extractor_name in extractor_names:
        if extractor_name in EXTRACTOR_TEST_URLS:
            extractor_test = EXTRACTOR_TEST_URLS[extractor_name]
            if extractor_test is None:
                # This extractor explicitly skips connection test
                skip_test = True
                logger.info(f"Skipping connection test for {extractor_name} (uses different auth)")
                break
            else:
                test_url = extractor_test
                break

    # If no extractor-specific URL, use product default
    if not skip_test and test_url is None:
        products = set(EXTRACTOR_PRODUCT.get(e, 'crm') for e in extractor_names)
        test_product = list(products)[0]  # If mixed, test the first one
        test_url = PRODUCT_TEST_URLS.get(test_product, '').format(
            crm_domain=client.crm_domain
        )

        product_domains = {
            'crm': client.crm_domain,
            'recruit': 'recruit.zoho.com',
            'flow': 'flow.zoho.com',
            'analytics': 'analytics.zoho.com',
        }
        display_domain = product_domains.get(test_product, client.crm_domain)
        logger.info("Testing credentials against %s (%s)...", test_product, display_domain)
        if not client.test_connection(test_url=test_url):
            logger.error("Credential test failed! Refresh with: python save_curl.py %s", client_name)
            return {'error': 'credentials_failed'}
        logger.info("")
    
    # Get output directory
    output_dir = get_client_raw_dir(client_name, base_data_dir)
    logger.info(f"Output directory: {output_dir}")
    logger.info("")
    
    # Run extractors
    results = {}
    
    for extractor_name in extractor_names:
        if extractor_name not in EXTRACTORS:
            logger.warning(f"Unknown extractor: {extractor_name}")
            continue
        
        logger.info(f"Running {extractor_name} extractor...")
        
        try:
            extractor_class = EXTRACTORS[extractor_name]
            
            if extractor_name == 'blueprints':
                org_id = config['zoho_credentials']['org_id']
                rate_limit_config = config.get('rate_limiting', {})
                extractor = extractor_class(
                    client, output_dir, client_name,
                    org_id=org_id,
                    blueprint_id=blueprint_id,
                    module=blueprint_module,
                    with_transitions=with_transitions,
                    rate_limit_config=rate_limit_config
                )
            elif extractor_name == 'workflows':
                extractor = extractor_class(
                    client, output_dir, client_name,
                    with_field_updates=with_field_updates
                )
            elif extractor_name == 'recruit_blueprints':
                extractor = extractor_class(
                    client, output_dir, client_name,
                    with_transitions=with_transitions,
                    status_filter=status_filter
                )
            elif extractor_name in ('recruit_modules', 'recruit_workflows'):
                org_id = config['zoho_credentials'].get('org_id')
                rate_limit_config = config.get('rate_limiting', {})
                extractor = extractor_class(
                    client, output_dir, client_name,
                    org_id=org_id,
                    rate_limit_config=rate_limit_config
                )
            elif extractor_name == 'flow_flows':
                rate_limit_config = config.get('rate_limiting', {})
                extractor = extractor_class(
                    client, output_dir, client_name,
                    rate_limit_config=rate_limit_config
                )
            elif extractor_name == 'analytics_workspaces':
                rate_limit_config = config.get('rate_limiting', {})
                extractor = extractor_class(
                    client, output_dir, client_name,
                    rate_limit_config=rate_limit_config
                )
            else:
                extractor = extractor_class(client, output_dir, client_name)
            
            result = extractor.run()
            results[extractor_name] = result
            
            logger.info(f"Completed {extractor_name} extraction\n")
            
        except Exception as e:
            logger.error(f"Failed to run {extractor_name} extractor: {e}", exc_info=True)
            results[extractor_name] = {
                'status': 'error',
                'error': str(e)
            }
    
    logger.info("=" * 60)
    logger.info("EXTRACTION COMPLETE")
    logger.info("=" * 60)
    
    return results


def main():
    """Command-line interface"""
    parser = argparse.ArgumentParser(
        description='Extract data from Zoho CRM',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # First: refresh credentials
  python save_curl.py blades               # CRM credentials
  python save_curl.py blades-recruit        # Recruit credentials (separate!)
  python save_curl.py blades-flow           # Flow credentials (separate!)

  # Extract CRM data
  python -m src.extractors.main --client blades --extract functions workflows
  python -m src.extractors.main --client blades --extract-all
  
  # Extract Recruit data (needs Recruit credentials)
  python -m src.extractors.main --client blades-recruit --extract recruit_functions
  python -m src.extractors.main --client blades-recruit --extract recruit_modules
  python -m src.extractors.main --client blades-recruit --extract recruit_blueprints --with-transitions

  # Extract Flow data (needs Flow credentials)
  python -m src.extractors.main --client blades-flow --extract flow_functions
  python -m src.extractors.main --client blades-flow --extract flow_flows

  # List available clients
  python -m src.extractors.main --list-clients
        """
    )
    
    parser.add_argument('--client', help='Client name')
    parser.add_argument('--extract', nargs='+', choices=list(EXTRACTORS.keys()),
                       help='Data types to extract')
    parser.add_argument('--extract-all', action='store_true',
                       help='Extract all data types')
    parser.add_argument('--list-clients', action='store_true',
                       help='List available clients')
    parser.add_argument('--config-dir', type=Path, default=Path('config'))
    parser.add_argument('--data-dir', type=Path, default=Path('data'))
    parser.add_argument('--blueprint-id', help='Specific blueprint ID')
    parser.add_argument('--blueprint-module', help='Module for --blueprint-id')
    parser.add_argument('--with-transitions', action='store_true')
    parser.add_argument('--with-field-updates', action='store_true')
    parser.add_argument('--status', help='Filter blueprints by status (active, inactive, draft)')
    
    args = parser.parse_args()
    
    if args.list_clients:
        config_dir = args.config_dir
        
        # Check for text-file credential directories
        if config_dir.exists():
            print("Clients with credentials:")
            for d in sorted(config_dir.iterdir()):
                if d.is_dir() and (d / 'cookie.txt').exists():
                    print(f"  OK: {d.name} (text files)")
            
            # Also show YAML-only clients
            for f in sorted(config_dir.glob('*.yaml')):
                if f.stem != 'client_template':
                    creds_dir = config_dir / f.stem
                    if not (creds_dir / 'cookie.txt').exists():
                        print(f"  WARN:  {f.stem} (YAML only -- run: python save_curl.py {f.stem})")
        
        data_dir = args.data_dir
        if data_dir.exists():
            clients = list_clients(data_dir)
            if clients:
                print("\nClients with extracted data:")
                for client in clients:
                    print(f"  > {client}")
        
        sys.exit(0)
    
    if not args.client:
        parser.error("--client is required (or use --list-clients)")
    
    if not args.extract and not args.extract_all:
        parser.error("Must specify --extract or --extract-all")
    
    if args.blueprint_id and not args.blueprint_module:
        parser.error("--blueprint-module required with --blueprint-id")
    
    extractors = list(EXTRACTORS.keys()) if args.extract_all else args.extract
    
    try:
        results = run_extraction(
            client_name=args.client,
            extractor_names=extractors,
            config_dir=args.config_dir,
            base_data_dir=args.data_dir,
            blueprint_id=args.blueprint_id,
            blueprint_module=args.blueprint_module,
            with_transitions=args.with_transitions,
            with_field_updates=args.with_field_updates,
            status_filter=args.status
        )
        
        print("\nExtraction Summary:")
        print("=" * 60)
        
        if 'error' in results and isinstance(results.get('error'), str):
            print(f"\n  FAIL: {results['error']}")
        else:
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
        
    except KeyboardInterrupt:
        print("\n\nCancelled.")
        sys.exit(1)
    except FileNotFoundError as e:
        print(f"\nFAIL: {e}")
        sys.exit(1)
    except Exception as e:
        logger.error(f"Extraction failed: {e}", exc_info=True)
        sys.exit(1)


if __name__ == '__main__':
    print("NOTE: This entry point is deprecated. Use extract.py instead:")
    print("  python extract.py --client blades --app crm --meta all")
    print("  python extract.py --client blades --app flow --meta connections")
    print()
    main()
