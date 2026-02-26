#!/usr/bin/env python3
"""
Zoho Flow Webhook Cross-Reference Builder

Scans all raw extraction data for a given client and finds every
Zoho Flow webhook URL, then reports where each webhook is called from.

Usage:
    python webhook_xref.py <client>
    python webhook_xref.py blades
    python webhook_xref.py mrtarget

Output:
    output/<client>/<client>_webhook_xref.csv

The CSV columns are:
    - webhook_url:   Full Flow webhook URL
    - zapikey:       The zapikey parameter (unique per Flow webhook trigger)
    - flow_name:     Name of the Flow (if discoverable, otherwise "Unknown")
    - source_name:   Name of the function/blueprint/workflow calling the webhook
    - source_type:   Blueprint | Function | Workflow
    - zoho_app:      CRM | Recruit | Flow
    - file_path:     Relative path to the source file

Note: Flow names are resolved by scanning the flow JSON files in
      data/<client>-flow/raw/flows/ which contain both the display_name
      and the webhookUrl in the trigger_config. Any webhook that can't
      be matched (e.g. deleted flows, flows in other accounts) will
      show "Unknown" in the flow_name column.
"""

import csv
import json
import re
import sys
from pathlib import Path
from typing import List, Dict, Optional


# =====================================================
# Webhook URL pattern
# =====================================================
# Matches URLs like:
#   https://flow.zoho.com/669159982/flow/webhook/incoming?zapikey=1001.xxx.yyy&isdebug=false
#   https://flow.zoho.com/669159982/flow/webhook/incoming?zapikey=1001.xxx.yyy
# Also handles URLs that may be split across lines or have extra whitespace,
# and URLs wrapped in quotes in Deluge code.
WEBHOOK_PATTERN = re.compile(
    r'https?://flow\.zoho\.com/\d+/flow/webhook/incoming\?zapikey=[^\s"\'&]+(?:&[^\s"\']*)?',
    re.IGNORECASE
)

# Extract just the zapikey value
ZAPIKEY_PATTERN = re.compile(r'zapikey=([^\s"\'&]+)')


def extract_zapikey(url: str) -> str:
    """Extract the zapikey parameter from a webhook URL."""
    match = ZAPIKEY_PATTERN.search(url)
    return match.group(1) if match else ""


def clean_webhook_url(url: str) -> str:
    """Normalize a webhook URL - strip trailing quotes, semicolons, etc."""
    url = url.rstrip('";\')')
    # Remove isdebug parameter for deduplication purposes (keep in full URL)
    return url


# =====================================================
# Source scanners
# =====================================================

def scan_deluge_functions(directory: Path, zoho_app: str, source_type: str = "Function") -> List[Dict]:
    """
    Scan Deluge script files (.txt) for webhook URLs.
    Works for CRM functions, Recruit functions, and Flow functions.
    """
    results = []
    if not directory.exists():
        return results

    for filepath in sorted(directory.glob('*.txt')):
        content = filepath.read_text(encoding='utf-8', errors='replace')

        # Extract function name from the metadata header
        func_name = _extract_metadata_field(content, 'Function')
        if not func_name:
            # Fallback: use filename minus the ID suffix
            func_name = filepath.stem.rsplit('_', 1)[0].replace('_', ' ')

        # Find all webhook URLs in the script
        webhooks = WEBHOOK_PATTERN.findall(content)
        for url in webhooks:
            url = clean_webhook_url(url)
            results.append({
                'webhook_url': url,
                'zapikey': extract_zapikey(url),
                'flow_name': 'Unknown',
                'status': 'Unknown',
                'source_name': func_name,
                'source_type': source_type,
                'zoho_app': zoho_app,
                'file_path': str(filepath),
            })

    return results


def scan_blueprints(raw_dir: Path) -> List[Dict]:
    """
    Scan blueprint JSON files for webhook URLs.
    
    Checks both:
    - Blueprint summary files (raw/blueprints/*.json)
    - Blueprint transition detail files (raw/blueprints/transitions/*.json)
    
    Webhook calls in blueprints typically appear in:
    - Actions.Webhook entries
    - Deluge function calls within transitions
    """
    results = []
    blueprints_dir = raw_dir / 'blueprints'
    if not blueprints_dir.exists():
        return results

    # Scan all JSON files in blueprints/ and blueprints/transitions/
    json_files = list(blueprints_dir.glob('*.json'))
    transitions_dir = blueprints_dir / 'transitions'
    if transitions_dir.exists():
        json_files.extend(transitions_dir.glob('*.json'))

    for filepath in sorted(json_files):
        try:
            content = filepath.read_text(encoding='utf-8', errors='replace')
        except Exception:
            continue

        # Try to get a meaningful blueprint/transition name
        bp_name = _get_blueprint_name(filepath, content)

        # Search the raw text for webhook URLs (catches URLs in any JSON field)
        webhooks = WEBHOOK_PATTERN.findall(content)
        for url in webhooks:
            url = clean_webhook_url(url)
            results.append({
                'webhook_url': url,
                'zapikey': extract_zapikey(url),
                'flow_name': 'Unknown',
                'status': 'Unknown',
                'source_name': bp_name,
                'source_type': 'Blueprint',
                'zoho_app': 'CRM',
                'file_path': str(filepath),
            })

    return results


def scan_workflows(raw_dir: Path) -> List[Dict]:
    """
    Scan workflow JSON files for webhook URLs.
    
    Checks:
    - Workflow summary files (raw/workflows/*.json)
    - Field update detail files (raw/workflows/field_updates/*.json)
    
    Webhook calls in workflows appear as webhook actions or in
    custom function code embedded in workflow definitions.
    """
    results = []
    workflows_dir = raw_dir / 'workflows'
    if not workflows_dir.exists():
        return results

    # Scan all JSON files in workflows/ and workflows/field_updates/
    json_files = list(workflows_dir.glob('*.json'))
    field_updates_dir = workflows_dir / 'field_updates'
    if field_updates_dir.exists():
        json_files.extend(field_updates_dir.glob('*.json'))

    for filepath in sorted(json_files):
        try:
            content = filepath.read_text(encoding='utf-8', errors='replace')
        except Exception:
            continue

        # Try to get workflow name
        wf_name = _get_workflow_name(filepath, content)

        webhooks = WEBHOOK_PATTERN.findall(content)
        for url in webhooks:
            url = clean_webhook_url(url)
            results.append({
                'webhook_url': url,
                'zapikey': extract_zapikey(url),
                'flow_name': 'Unknown',
                'status': 'Unknown',
                'source_name': wf_name,
                'source_type': 'Workflow',
                'zoho_app': 'CRM',
                'file_path': str(filepath),
            })

    return results


def scan_recruit_workflows(raw_dir: Path) -> List[Dict]:
    """
    Scan Recruit workflow files if they exist.
    Recruit workflows may be in HTML format or JSON depending on extraction method.
    """
    results = []
    # Check for recruit-specific workflow directories
    workflows_dir = raw_dir / 'workflows'
    if not workflows_dir.exists():
        workflows_dir = raw_dir / 'recruit_workflows'
    if not workflows_dir.exists():
        return results

    for filepath in sorted(workflows_dir.iterdir()):
        if not filepath.is_file():
            continue
        try:
            content = filepath.read_text(encoding='utf-8', errors='replace')
        except Exception:
            continue

        wf_name = filepath.stem.rsplit('_', 1)[0].replace('_', ' ')

        webhooks = WEBHOOK_PATTERN.findall(content)
        for url in webhooks:
            url = clean_webhook_url(url)
            results.append({
                'webhook_url': url,
                'zapikey': extract_zapikey(url),
                'flow_name': 'Unknown',
                'status': 'Unknown',
                'source_name': wf_name,
                'source_type': 'Workflow',
                'zoho_app': 'Recruit',
                'file_path': str(filepath),
            })

    return results


# =====================================================
# Name extraction helpers
# =====================================================

def _extract_metadata_field(content: str, field_name: str) -> Optional[str]:
    """Extract a value from the // Function: xxx metadata header."""
    pattern = re.compile(rf'^// {field_name}:\s*(.+)$', re.MULTILINE)
    match = pattern.search(content[:2000])  # Only check header area
    return match.group(1).strip() if match else None


def _get_blueprint_name(filepath: Path, content: str) -> str:
    """Try to extract a meaningful blueprint name from the file."""
    # For transition files, the filename often encodes:
    # {blueprint_id}_{transition_name}_{transition_id}.json
    name = filepath.stem
    parts = name.split('_', 1)
    if len(parts) > 1:
        # Remove trailing ID
        name_part = parts[1]
        # Remove the last segment if it looks like an ID (all digits)
        segments = name_part.rsplit('_', 1)
        if len(segments) > 1 and segments[1].isdigit():
            name_part = segments[0]
        return name_part.replace('_', ' ')

    # Try parsing JSON for a name field
    try:
        data = json.loads(content)
        if isinstance(data, dict):
            return data.get('name', data.get('Name', name))
    except (json.JSONDecodeError, KeyError):
        pass

    return name


def _get_workflow_name(filepath: Path, content: str) -> str:
    """Try to extract workflow name from file."""
    # Skip index/aggregate files
    if filepath.name in ('all_workflows.json', 'workflows_index.json'):
        # These contain multiple workflows - try to find which one has the webhook
        try:
            data = json.loads(content)
            # For all_workflows.json, return a generic name
            # The webhook URL match will help identify it
            return f"(in {filepath.name})"
        except (json.JSONDecodeError, KeyError):
            pass
        return filepath.name

    # Individual workflow files: name is usually in the filename
    name = filepath.stem
    # Remove trailing ID
    segments = name.rsplit('_', 1)
    if len(segments) > 1 and segments[1].isdigit():
        name = segments[0]

    # Also try JSON
    try:
        data = json.loads(content)
        if isinstance(data, dict):
            # workflow_rules array from summary
            rules = data.get('workflow_rules', [])
            if rules and isinstance(rules, list) and len(rules) > 0:
                return rules[0].get('name', name)
            return data.get('name', data.get('Name', name))
    except (json.JSONDecodeError, KeyError):
        pass

    return name.replace('_', ' ')


# =====================================================
# Flow name lookup (zapikey -> Flow display_name)
# =====================================================

def build_flow_name_lookup(flow_raw_dir: Path) -> Dict[str, Dict[str, str]]:
    """
    Build a mapping of zapikey -> {name, status} by scanning
    the flow JSON files in data/<client>-flow/raw/flows/.

    Each flow JSON contains:
      metadata.display_name           -> "ErrorLog"
      metadata.flow_status            -> 1 (On) or 0 (Off)
      metadata.is_disabled            -> true/false
      details.workflowConfig.working
        .modules[N].value
        .trigger_config.webhookUrl    -> "https://flow.zoho.com/.../incoming?zapikey=..."

    Only modules with zfTriggerType == "INCOMING_WEBHOOK" have webhookUrl.
    """
    lookup = {}
    flows_dir = flow_raw_dir / 'flows'
    if not flows_dir.exists():
        return lookup

    for filepath in sorted(flows_dir.glob('*.json')):
        try:
            data = json.loads(filepath.read_text(encoding='utf-8', errors='replace'))
        except (json.JSONDecodeError, OSError):
            continue

        metadata = data.get('metadata', {})
        display_name = metadata.get('display_name', '')
        if not display_name:
            continue

        # Determine status: flow_status=1 means active, is_disabled=true means off
        is_disabled = metadata.get('is_disabled', False)
        flow_status = metadata.get('flow_status', 0)
        status = 'Off' if is_disabled or flow_status != 1 else 'On'

        # Walk through all modules looking for webhook triggers
        working = data.get('details', {}).get('workflowConfig', {}).get('working', {})
        for module in working.get('modules', []):
            value = module.get('value', {})
            trigger_config = value.get('trigger_config', {})
            webhook_url = trigger_config.get('webhookUrl', '')

            if webhook_url:
                zapikey = extract_zapikey(webhook_url)
                if zapikey:
                    lookup[zapikey] = {'name': display_name, 'status': status}

    return lookup


# =====================================================
# Main orchestration
# =====================================================

def find_project_root() -> Path:
    """Find the project root by looking for data/ directory."""
    for d in [Path('.'), Path('..'), Path('../..')]:
        if (d / 'data').is_dir():
            return d.resolve()
    return Path('.').resolve()


def get_data_dirs(root: Path, client: str) -> Dict[str, Path]:
    """
    Discover all data directories for a client.
    
    Following the project convention:
        data/<client>/raw/          -> CRM
        data/<client>-recruit/raw/  -> Recruit
        data/<client>-flow/raw/     -> Flow
    """
    data_root = root / 'data'
    dirs = {}

    # CRM (base client)
    crm_raw = data_root / client / 'raw'
    if crm_raw.exists():
        dirs['crm'] = crm_raw

    # Recruit
    recruit_raw = data_root / f'{client}-recruit' / 'raw'
    if recruit_raw.exists():
        dirs['recruit'] = recruit_raw

    # Flow
    flow_raw = data_root / f'{client}-flow' / 'raw'
    if flow_raw.exists():
        dirs['flow'] = flow_raw

    return dirs


def build_xref(client: str) -> List[Dict]:
    """Build the complete webhook cross-reference for a client."""
    root = find_project_root()
    dirs = get_data_dirs(root, client)

    if not dirs:
        print(f"ERROR: No data directories found for client '{client}'")
        print(f"  Looked in: {root / 'data'}")
        print(f"  Expected:  data/{client}/raw/")
        sys.exit(1)

    print(f"Scanning data for client: {client}")
    print(f"  Project root: {root}")
    print()

    # Build Flow name lookup from flow JSON files
    flow_lookup = {}
    if 'flow' in dirs:
        flow_lookup = build_flow_name_lookup(dirs['flow'])
        if flow_lookup:
            print(f"  Flow name lookup: {len(flow_lookup)} webhook-triggered flows found")
        else:
            print(f"  Flow name lookup: no flows/ directory or no webhook triggers found")
        print()

    all_results = []

    # --- CRM ---
    if 'crm' in dirs:
        crm_raw = dirs['crm']
        print(f"  CRM data: {crm_raw}")

        # CRM Functions
        funcs_dir = crm_raw / 'functions'
        results = scan_deluge_functions(funcs_dir, 'CRM', 'Function')
        print(f"    Functions:  {_count_files(funcs_dir)} files -> {len(results)} webhook refs")
        all_results.extend(results)

        # CRM Blueprints
        results = scan_blueprints(crm_raw)
        bp_count = _count_files(crm_raw / 'blueprints') + _count_files(crm_raw / 'blueprints' / 'transitions')
        print(f"    Blueprints: {bp_count} files -> {len(results)} webhook refs")
        all_results.extend(results)

        # CRM Workflows
        results = scan_workflows(crm_raw)
        wf_count = _count_files(crm_raw / 'workflows') + _count_files(crm_raw / 'workflows' / 'field_updates')
        print(f"    Workflows:  {wf_count} files -> {len(results)} webhook refs")
        all_results.extend(results)

    # --- Recruit ---
    if 'recruit' in dirs:
        recruit_raw = dirs['recruit']
        print(f"  Recruit data: {recruit_raw}")

        # Recruit Functions
        funcs_dir = recruit_raw / 'recruit_functions'
        results = scan_deluge_functions(funcs_dir, 'Recruit', 'Function')
        print(f"    Functions:  {_count_files(funcs_dir)} files -> {len(results)} webhook refs")
        all_results.extend(results)

        # Recruit Workflows (if extracted)
        results = scan_recruit_workflows(recruit_raw)
        if results:
            print(f"    Workflows:  -> {len(results)} webhook refs")
            all_results.extend(results)

    # --- Flow ---
    if 'flow' in dirs:
        flow_raw = dirs['flow']
        print(f"  Flow data: {flow_raw}")

        # Flow Functions (these might call other Flow webhooks!)
        funcs_dir = flow_raw / 'flow_functions'
        results = scan_deluge_functions(funcs_dir, 'Flow', 'Function')
        print(f"    Functions:  {_count_files(funcs_dir)} files -> {len(results)} webhook refs")
        all_results.extend(results)

    # --- Resolve Flow names and status ---
    if flow_lookup:
        resolved = 0
        for result in all_results:
            zapikey = result['zapikey']
            if zapikey in flow_lookup:
                result['flow_name'] = flow_lookup[zapikey]['name']
                result['status'] = flow_lookup[zapikey]['status']
                resolved += 1
        unresolved = sum(1 for r in all_results if r['flow_name'] == 'Unknown')
        print(f"\n  Flow names resolved: {resolved}/{len(all_results)} references")
        if unresolved:
            # Collect unique unresolved zapikeys
            unresolved_keys = set(
                r['zapikey'] for r in all_results if r['flow_name'] == 'Unknown'
            )
            print(f"  Unresolved webhooks: {len(unresolved_keys)} unique zapikeys")
            print(f"    (These may be disabled flows, deleted flows, or flows in other Zoho accounts)")

    return all_results


def _count_files(directory: Path) -> int:
    """Count files in a directory, return 0 if it doesn't exist."""
    if not directory.exists():
        return 0
    return sum(1 for f in directory.iterdir() if f.is_file())


def deduplicate_results(results: List[Dict]) -> List[Dict]:
    """
    Remove exact duplicates (same webhook + same source).
    Keep multiple entries for the same webhook called from different sources.
    """
    seen = set()
    deduped = []
    for r in results:
        key = (r['zapikey'], r['source_name'], r['source_type'], r['zoho_app'])
        if key not in seen:
            seen.add(key)
            deduped.append(r)
    return deduped


def write_csv(results: List[Dict], output_path: Path, clean: bool = False):
    """Write results to CSV. If clean=True, omit technical columns."""
    all_fieldnames = [
        'webhook_url',
        'zapikey',
        'flow_name',
        'source_name',
        'source_type',
        'zoho_app',
        'status',
        'file_path',
    ]

    # CamelCase display headers
    header_map = {
        'webhook_url': 'WebhookUrl',
        'zapikey': 'Zapikey',
        'flow_name': 'FlowName',
        'source_name': 'SourceName',
        'source_type': 'SourceType',
        'zoho_app': 'ZohoApp',
        'status': 'Status',
        'file_path': 'FilePath',
    }

    if clean:
        # FlowName, SourceName, SourceType, ZohoApp, Status, Webhook
        fieldnames = ['flow_name', 'source_name', 'source_type', 'zoho_app', 'status', 'webhook_url']
        header_map['webhook_url'] = 'Webhook'
    else:
        fieldnames = all_fieldnames

    output_path.parent.mkdir(parents=True, exist_ok=True)

    with open(output_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        # Write CamelCase headers
        writer.writerow([header_map[f] for f in fieldnames])
        # Sort by flow name, then by source
        for row in sorted(results, key=lambda r: (r['zapikey'], r['zoho_app'], r['source_type'], r['source_name'])):
            writer.writerow([row[f] for f in fieldnames])


def print_summary(results: List[Dict]):
    """Print a summary of findings."""
    if not results:
        print("\n  No Flow webhook URLs found in any source files.")
        return

    # Count unique webhooks
    unique_hooks = set(r['zapikey'] for r in results)
    by_app = {}
    by_type = {}
    for r in results:
        by_app[r['zoho_app']] = by_app.get(r['zoho_app'], 0) + 1
        by_type[r['source_type']] = by_type.get(r['source_type'], 0) + 1

    print(f"\n  Summary:")
    print(f"    Unique webhooks found:  {len(unique_hooks)}")
    print(f"    Total references:       {len(results)}")
    print(f"    By application:         {dict(sorted(by_app.items()))}")
    print(f"    By source type:         {dict(sorted(by_type.items()))}")

    # Show webhooks called from multiple places
    from collections import Counter
    hook_counts = Counter(r['zapikey'] for r in results)
    multi = {k: v for k, v in hook_counts.items() if v > 1}
    if multi:
        print(f"\n    Webhooks called from multiple sources:")
        for zapikey, count in sorted(multi.items(), key=lambda x: -x[1]):
            print(f"      zapikey ...{zapikey[-20:]}: {count} references")


# =====================================================
# Entry point
# =====================================================

def main():
    if len(sys.argv) < 2 or sys.argv[1] in ('-h', '--help'):
        print("Usage: python webhook_xref.py <client> [--clean] [--external]")
        print()
        print("Options:")
        print("  --clean      Omit technical columns (Zapikey, FilePath)")
        print("               Produces a cleaner CSV suitable for client delivery.")
        print("  --external   List webhook-triggered flows that have NO internal callers.")
        print("               These are likely triggered externally (websites, Gravity Forms, etc.).")
        print()
        print("Examples:")
        print("  python webhook_xref.py blades")
        print("  python webhook_xref.py blades --clean")
        print("  python webhook_xref.py blades --external")
        print("  python webhook_xref.py mrtarget")
        print()
        print("Scans all raw extraction data for Flow webhook URLs and")
        print("produces a CSV cross-reference of where each webhook is called.")
        sys.exit(1)

    client = sys.argv[1]
    clean = '--clean' in sys.argv
    external = '--external' in sys.argv

    if external:
        run_external(client)
    else:
        # Build cross-reference
        results = build_xref(client)

        # Deduplicate
        results = deduplicate_results(results)

        # Write output
        root = find_project_root()
        output_dir = root / 'output' / client
        suffix = '_clean' if clean else ''
        output_path = output_dir / f'{client}_webhook_xref{suffix}.csv'

        write_csv(results, output_path, clean=clean)

        print(f"\n  Output: {output_path}")
        if clean:
            print(f"  Mode:   clean (technical columns omitted)")
        print_summary(results)

        if results:
            unresolved = sum(1 for r in results if r['flow_name'] == 'Unknown')
            if unresolved:
                unresolved_keys = set(r['zapikey'] for r in results if r['flow_name'] == 'Unknown')
                print(f"\n  NOTE: {len(unresolved_keys)} webhook(s) could not be matched to a Flow name.")
                print(f"  These may be disabled/deleted flows, or flows in a different Zoho account.")
                print(f"  Check the Zoho Flow console to manually identify them.")


def run_external(client: str):
    """
    Find webhook-triggered flows that are NOT called from any internal source.
    These are likely triggered externally (websites, Gravity Forms, Zapier, etc.).
    """
    root = find_project_root()
    dirs = get_data_dirs(root, client)

    if 'flow' not in dirs:
        print(f"ERROR: No Flow data found for client '{client}'")
        print(f"  Expected: data/{client}-flow/raw/flows/")
        sys.exit(1)

    print(f"Finding externally-triggered flows for client: {client}")
    print(f"  Project root: {root}")
    print()

    # Get ALL webhook-triggered flows from flow JSON
    flow_lookup = build_flow_name_lookup(dirs['flow'])
    if not flow_lookup:
        print("  No webhook-triggered flows found in flows/ directory.")
        return

    print(f"  Webhook-triggered flows found: {len(flow_lookup)}")

    # Build the normal xref to find which zapikeys ARE referenced internally
    results = build_xref(client)
    referenced_keys = set(r['zapikey'] for r in results)

    # Find flows whose zapikey is NOT in any internal source
    external_flows = []
    for zapikey, info in sorted(flow_lookup.items(), key=lambda x: x[1]['name']):
        if zapikey not in referenced_keys:
            external_flows.append({
                'flow_name': info['name'],
                'status': info['status'],
                'zapikey': zapikey,
            })

    # Also build a quick lookup of webhook URLs from the flow JSONs
    flows_dir = dirs['flow'] / 'flows'
    zapikey_to_url = {}
    if flows_dir.exists():
        for filepath in flows_dir.glob('*.json'):
            try:
                data = json.loads(filepath.read_text(encoding='utf-8', errors='replace'))
            except (json.JSONDecodeError, OSError):
                continue
            working = data.get('details', {}).get('workflowConfig', {}).get('working', {})
            for module in working.get('modules', []):
                trigger_config = module.get('value', {}).get('trigger_config', {})
                url = trigger_config.get('webhookUrl', '')
                if url:
                    zk = extract_zapikey(url)
                    if zk:
                        zapikey_to_url[zk] = url

    # Write CSV
    output_dir = root / 'output' / client
    output_path = output_dir / f'{client}_webhook_external.csv'
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with open(output_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['FlowName', 'Status', 'Webhook'])
        for flow in external_flows:
            url = zapikey_to_url.get(flow['zapikey'], '')
            writer.writerow([flow['flow_name'], flow['status'], url])

    # Summary
    print(f"\n  Externally-triggered flows: {len(external_flows)}/{len(flow_lookup)}")
    print(f"  Internally-referenced:      {len(flow_lookup) - len(external_flows)}/{len(flow_lookup)}")
    print(f"\n  Output: {output_path}")

    if external_flows:
        print(f"\n  External flows:")
        for flow in external_flows:
            print(f"    {flow['status']:3s}  {flow['flow_name']}")
    else:
        print(f"\n  All webhook-triggered flows have internal callers.")


if __name__ == '__main__':
    main()
