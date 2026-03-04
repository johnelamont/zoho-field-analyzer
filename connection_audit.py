#!/usr/bin/env python3
"""
Zoho Connection Risk Audit

Identifies connections NOT owned by the system admin and traces their
full impact chain through Flows and external function calls.

The risk: When an employee is deactivated, their connections become
invalid. Any Flow using that connection breaks. If the Flow is
webhook-triggered, any CRM/Recruit function calling that webhook
also breaks — silently.

Impact chain traced:
  Connection (non-admin) → Flow using it → (if webhook-triggered)
    → CRM/Recruit/Flow functions calling that webhook

Usage:
    python connection_audit.py <client> "<Admin First Last>"
    python connection_audit.py blades "Andrew Blades"

Data requirements (already extracted):
    data/<client>-flow/raw/connections.json
    data/<client>-flow/raw/flows/*.json
    data/<client>-flow/raw/flow_functions/*.txt
    data/<client>/raw/functions/*.txt
    data/<client>-recruit/raw/recruit_functions/*.txt

Output:
    output/<client>/<client>_connection_audit.txt   (human-readable report)
    output/<client>/<client>_connection_audit.json  (machine-readable)
"""

import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
from datetime import datetime


# =====================================================
# Data loading
# =====================================================

def load_connections(flow_raw_dir: Path) -> List[Dict]:
    """Load connections from connections.json"""
    conn_file = flow_raw_dir / 'connections.json'
    if not conn_file.exists():
        print(f"ERROR: {conn_file} not found")
        sys.exit(1)

    data = json.loads(conn_file.read_text(encoding='utf-8'))
    return data.get('connections', [])


def load_flows(flow_raw_dir: Path) -> List[Dict]:
    """
    Load all flow JSON files and extract:
      - display_name
      - status (On/Off)
      - connections used (from module configs)
      - webhook trigger URL (if any)
      - deluge functions called (functionName from config)
    """
    flows_dir = flow_raw_dir / 'flows'
    if not flows_dir.exists():
        return []

    flows = []
    for filepath in sorted(flows_dir.glob('*.json')):
        try:
            data = json.loads(filepath.read_text(encoding='utf-8', errors='replace'))
        except (json.JSONDecodeError, OSError):
            continue

        metadata = data.get('metadata', {})
        display_name = metadata.get('display_name', filepath.stem)
        is_disabled = metadata.get('is_disabled', False)
        flow_status_val = metadata.get('flow_status', 0)
        status = 'Off' if is_disabled or flow_status_val != 1 else 'On'

        working = data.get('details', {}).get('workflowConfig', {}).get('working', {})
        modules = working.get('modules', [])

        # Collect connection link_names used by this flow
        connections_used = set()
        webhook_url = None
        functions_called = []

        for mod in modules:
            config = mod.get('config', {})
            value = mod.get('value', {})
            xtype = config.get('xtype', '')

            # Connection references
            conn = config.get('connection', '')
            if conn:
                connections_used.add(conn)
            # Some connections are in value.allFields.connection
            all_fields_conn = value.get('allFields', {}).get('connection', '')
            if all_fields_conn:
                connections_used.add(all_fields_conn)

            # Webhook trigger
            trigger_config = value.get('trigger_config', {})
            wh = trigger_config.get('webhookUrl', '')
            if wh:
                webhook_url = wh

            # Deluge function calls
            if 'Deluge' in xtype or 'Function' in xtype:
                func_name = config.get('functionName', '')
                func_link = config.get('functionLinkName', '')
                if func_name:
                    functions_called.append({
                        'name': func_name,
                        'link_name': func_link,
                        'id': config.get('functionId', '')
                    })

        flows.append({
            'display_name': display_name,
            'status': status,
            'connections_used': connections_used,
            'webhook_url': webhook_url,
            'functions_called': functions_called,
            'file': filepath.name
        })

    return flows


def extract_zapikey(url: str) -> Optional[str]:
    """Extract zapikey from a Flow webhook URL"""
    match = re.search(r'zapikey=([^&\s"\']+)', url)
    return match.group(1) if match else None


# =====================================================
# Script scanning for webhook references
# =====================================================

WEBHOOK_PATTERN = re.compile(
    r'https?://flow\.zoho\.com/[^"\'\\s]*webhook/incoming\?zapikey=[^"\'\\s&]+',
    re.IGNORECASE
)


def scan_scripts_for_webhooks(script_dir: Path, zapikeys: Set[str]) -> Dict[str, List[Dict]]:
    """
    Scan all .txt scripts in a directory for references to specific webhook zapikeys.

    Returns: {zapikey: [{source_name, source_type, file_path}, ...]}
    """
    results = {}
    if not script_dir.exists():
        return results

    for filepath in sorted(script_dir.glob('*.txt')):
        try:
            content = filepath.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue

        # Extract function name from header comment
        func_name = filepath.stem
        name_match = re.search(r'^// Function:\s*(.+)$', content, re.MULTILINE)
        if name_match:
            func_name = name_match.group(1).strip()

        # Find all webhook URLs in this script
        for match in WEBHOOK_PATTERN.finditer(content):
            url = match.group(0)
            zapikey = extract_zapikey(url)
            if zapikey and zapikey in zapikeys:
                if zapikey not in results:
                    results[zapikey] = []
                results[zapikey].append({
                    'source_name': func_name,
                    'file_path': str(filepath),
                })

    return results


def scan_scripts_for_connections(script_dir: Path, connection_names: Set[str]) -> Dict[str, List[Dict]]:
    """
    Scan .txt scripts for direct connection references in invokeurl calls
    or zoho.<app>.updateRecord/createRecord calls.

    Matches patterns like:
        connection:"zoho_crm"
        connection: "zoho_recruit_super"

    Returns: {connection_link_name: [{source_name, file_path}, ...]}
    """
    results = {}
    if not script_dir.exists():
        return results

    # Build regex that matches connection:"<name>" for any known connection
    conn_pattern = re.compile(
        r'connection\s*:\s*"([^"]+)"',
        re.IGNORECASE
    )

    for filepath in sorted(script_dir.glob('*.txt')):
        try:
            content = filepath.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue

        func_name = filepath.stem
        name_match = re.search(r'^// Function:\s*(.+)$', content, re.MULTILINE)
        if name_match:
            func_name = name_match.group(1).strip()

        for match in conn_pattern.finditer(content):
            conn_name = match.group(1)
            # Match against both link_name and deluge_link_name
            if conn_name in connection_names:
                if conn_name not in results:
                    results[conn_name] = []
                results[conn_name].append({
                    'source_name': func_name,
                    'file_path': str(filepath),
                })

    return results


# =====================================================
# Build the audit
# =====================================================

def build_connection_lookup(connections: List[Dict]) -> Dict[str, Dict]:
    """
    Build lookups by both link_name and deluge_link_name.
    Returns: {name: connection_dict}
    """
    lookup = {}
    for c in connections:
        ln = c.get('link_name', '')
        if ln:
            lookup[ln] = c
        dln = c.get('deluge_link_name', '')
        if dln and dln != ln:
            lookup[dln] = c
    return lookup


def identify_product(file_path: str, client: str) -> str:
    """Determine Zoho product from file path"""
    if f'{client}-recruit' in file_path or 'recruit_functions' in file_path:
        return 'Recruit'
    elif f'{client}-flow' in file_path or 'flow_functions' in file_path:
        return 'Flow'
    else:
        return 'CRM'


def run_audit(client: str, admin_name: str) -> Dict:
    """
    Main audit logic.

    1. Load connections, filter to non-admin
    2. Load flows, find which use non-admin connections
    3. For webhook-triggered flows, find callers in scripts
    4. Also scan scripts for direct connection references
    """
    data_root = Path('data')

    # Directories
    crm_raw = data_root / client / 'raw'
    flow_raw = data_root / f'{client}-flow' / 'raw'
    recruit_raw = data_root / f'{client}-recruit' / 'raw'

    # --- Step 1: Load and filter connections ---
    print(f"Loading connections from {flow_raw}...")
    all_connections = load_connections(flow_raw)
    print(f"  Total connections: {len(all_connections)}")

    non_admin = [c for c in all_connections if c.get('created_by', '') != admin_name]
    print(f"  Non-admin connections: {len(non_admin)} (admin = '{admin_name}')")

    if not non_admin:
        print("  No non-admin connections found. Nothing to audit.")
        return {'findings': [], 'summary': {}}

    # Build lookup of ALL connection names for script scanning
    all_conn_lookup = build_connection_lookup(all_connections)

    # Build set of non-admin connection identifiers (link_name + deluge_link_name)
    non_admin_names = set()
    non_admin_by_name = {}  # name -> connection record
    for c in non_admin:
        ln = c.get('link_name', '')
        dln = c.get('deluge_link_name', '')
        if ln:
            non_admin_names.add(ln)
            non_admin_by_name[ln] = c
        if dln:
            non_admin_names.add(dln)
            non_admin_by_name[dln] = c

    # --- Step 2: Load flows and find affected ones ---
    print(f"\nLoading flows from {flow_raw}...")
    flows = load_flows(flow_raw)
    print(f"  Total flows: {len(flows)}")

    # Map: connection_name -> list of flows that use it
    conn_to_flows = {}
    for flow in flows:
        for conn_name in flow['connections_used']:
            if conn_name in non_admin_names:
                if conn_name not in conn_to_flows:
                    conn_to_flows[conn_name] = []
                conn_to_flows[conn_name].append(flow)

    print(f"  Flows using non-admin connections: {sum(len(v) for v in conn_to_flows.values())}")

    # --- Step 3: For webhook-triggered flows, find script callers ---
    # Collect all zapikeys from affected webhook-triggered flows
    webhook_flows = {}  # zapikey -> flow
    for flow_list in conn_to_flows.values():
        for flow in flow_list:
            if flow['webhook_url']:
                zk = extract_zapikey(flow['webhook_url'])
                if zk:
                    webhook_flows[zk] = flow

    target_zapikeys = set(webhook_flows.keys())
    print(f"\n  Webhook-triggered affected flows: {len(target_zapikeys)}")

    # Scan all script directories for webhook references
    script_dirs = [
        (crm_raw / 'functions', 'CRM'),
        (recruit_raw / 'recruit_functions', 'Recruit'),
        (flow_raw / 'flow_functions', 'Flow'),
    ]

    webhook_callers = {}  # zapikey -> [{source_name, product, file_path}]
    if target_zapikeys:
        print("\nScanning scripts for webhook references...")
        for script_dir, product in script_dirs:
            if script_dir.exists():
                hits = scan_scripts_for_webhooks(script_dir, target_zapikeys)
                for zk, sources in hits.items():
                    if zk not in webhook_callers:
                        webhook_callers[zk] = []
                    for s in sources:
                        s['product'] = product
                    webhook_callers[zk].extend(sources)
                print(f"  {product}: {sum(len(v) for v in hits.values())} webhook references found")

    # --- Step 4: Scan scripts for direct connection references ---
    print("\nScanning scripts for direct connection references...")
    direct_conn_refs = {}  # conn_name -> [{source_name, product, file_path}]
    for script_dir, product in script_dirs:
        if script_dir.exists():
            hits = scan_scripts_for_connections(script_dir, non_admin_names)
            for cn, sources in hits.items():
                if cn not in direct_conn_refs:
                    direct_conn_refs[cn] = []
                for s in sources:
                    s['product'] = product
                direct_conn_refs[cn].extend(sources)
            print(f"  {product}: {sum(len(v) for v in hits.values())} direct connection references found")

    # --- Step 5: Assemble findings per connection ---
    findings = []
    seen_connections = set()

    for c in non_admin:
        ln = c.get('link_name', '')
        dln = c.get('deluge_link_name', '')

        finding = {
            'connection_display_name': c.get('display_name', ''),
            'connection_link_name': ln,
            'connection_deluge_link_name': dln,
            'created_by': c.get('created_by', ''),
            'service': c.get('service', {}).get('display_name', ''),
            'status': 'Active' if c.get('status', 0) == 1 else 'Inactive',
            'flows': [],
            'direct_script_refs': [],
        }

        # Flows using this connection
        affected_flows = conn_to_flows.get(ln, [])
        for flow in affected_flows:
            flow_entry = {
                'flow_name': flow['display_name'],
                'flow_status': flow['status'],
                'is_webhook_triggered': flow['webhook_url'] is not None,
                'functions_called_by_flow': flow['functions_called'],
                'webhook_callers': [],
            }

            # If webhook-triggered, find what calls it
            if flow['webhook_url']:
                zk = extract_zapikey(flow['webhook_url'])
                if zk and zk in webhook_callers:
                    flow_entry['webhook_callers'] = webhook_callers[zk]

            finding['flows'].append(flow_entry)

        # Direct script references to this connection
        for name in [ln, dln]:
            if name and name in direct_conn_refs:
                for ref in direct_conn_refs[name]:
                    # Avoid duplicates
                    key = (ref['source_name'], ref['file_path'])
                    if key not in seen_connections:
                        finding['direct_script_refs'].append(ref)
                        seen_connections.add(key)

        # Only include if the connection is actually used somewhere
        if finding['flows'] or finding['direct_script_refs']:
            findings.append(finding)

    # Also include connections with no detected usage (orphaned but still a risk)
    used_link_names = {f['connection_link_name'] for f in findings}
    orphaned = [c for c in non_admin
                if c.get('link_name', '') not in used_link_names]

    return {
        'findings': findings,
        'orphaned_connections': [{
            'connection_display_name': c.get('display_name', ''),
            'connection_link_name': c.get('link_name', ''),
            'created_by': c.get('created_by', ''),
            'service': c.get('service', {}).get('display_name', ''),
            'status': 'Active' if c.get('status', 0) == 1 else 'Inactive',
        } for c in orphaned],
        'summary': {
            'total_connections': len(all_connections),
            'non_admin_connections': len(non_admin),
            'connections_with_usage': len(findings),
            'orphaned_connections': len(orphaned),
            'total_affected_flows': sum(len(f['flows']) for f in findings),
            'webhook_triggered_flows': sum(
                1 for f in findings
                for fl in f['flows']
                if fl['is_webhook_triggered']
            ),
            'external_function_callers': sum(
                len(caller)
                for f in findings
                for fl in f['flows']
                for caller in [fl['webhook_callers']]
            ),
            'admin_name': admin_name,
            'client': client,
            'audit_date': datetime.now().isoformat(),
        }
    }


# =====================================================
# Report generation
# =====================================================

def generate_report(audit: Dict) -> str:
    """Generate a human-readable text report"""
    lines = []
    summary = audit['summary']

    lines.append("=" * 70)
    lines.append("ZOHO CONNECTION RISK AUDIT")
    lines.append("=" * 70)
    lines.append(f"Client:       {summary['client']}")
    lines.append(f"System Admin: {summary['admin_name']}")
    lines.append(f"Audit Date:   {summary['audit_date'][:10]}")
    lines.append("")
    lines.append(f"Total Connections:           {summary['total_connections']}")
    lines.append(f"Non-Admin Connections:        {summary['non_admin_connections']}")
    lines.append(f"  With detected usage:       {summary['connections_with_usage']}")
    lines.append(f"  Orphaned (no usage found): {summary['orphaned_connections']}")
    lines.append(f"Affected Flows:              {summary['total_affected_flows']}")
    lines.append(f"  Webhook-triggered:         {summary['webhook_triggered_flows']}")
    lines.append(f"External Function Callers:   {summary['external_function_callers']}")
    lines.append("")

    # --- Active risk connections (with usage) ---
    findings = audit['findings']
    if findings:
        lines.append("=" * 70)
        lines.append("CONNECTIONS WITH DETECTED USAGE")
        lines.append("=" * 70)

        for i, f in enumerate(findings, 1):
            lines.append("")
            lines.append(f"{'─' * 60}")
            lines.append(f"  CONNECTION {i}: {f['connection_display_name']}")
            lines.append(f"  Created By:   {f['created_by']}")
            lines.append(f"  Service:      {f['service']}")
            lines.append(f"  Link Name:    {f['connection_link_name']}")
            lines.append(f"  Status:       {f['status']}")
            lines.append(f"{'─' * 60}")

            if f['flows']:
                lines.append("")
                lines.append("  FLOWS USING THIS CONNECTION:")
                for j, fl in enumerate(f['flows'], 1):
                    trigger_type = "WEBHOOK" if fl['is_webhook_triggered'] else "other"
                    lines.append(f"    {j}. {fl['flow_name']}  [{fl['flow_status']}]  trigger: {trigger_type}")

                    # Flow's own Deluge function calls
                    if fl['functions_called_by_flow']:
                        for func in fl['functions_called_by_flow']:
                            lines.append(f"       └─ calls Flow function: {func['name']}")

                    # External callers (CRM/Recruit functions calling this flow's webhook)
                    if fl['webhook_callers']:
                        lines.append(f"       EXTERNAL CALLERS OF THIS WEBHOOK:")
                        for caller in fl['webhook_callers']:
                            lines.append(f"         • {caller['product']} Function: {caller['source_name']}")

            if f['direct_script_refs']:
                lines.append("")
                lines.append("  DIRECT SCRIPT REFERENCES TO THIS CONNECTION:")
                for ref in f['direct_script_refs']:
                    lines.append(f"    • {ref['product']} Function: {ref['source_name']}")

    # --- Orphaned connections ---
    orphaned = audit.get('orphaned_connections', [])
    if orphaned:
        lines.append("")
        lines.append("=" * 70)
        lines.append("ORPHANED NON-ADMIN CONNECTIONS (no detected usage)")
        lines.append("=" * 70)
        lines.append("")
        lines.append("  These connections were created by non-admin users but no")
        lines.append("  Flow or script was found referencing them. They may be")
        lines.append("  unused, or used by integrations not yet scanned.")
        lines.append("")
        for c in orphaned:
            lines.append(f"  • {c['connection_display_name']}")
            lines.append(f"    Created By: {c['created_by']}  |  Service: {c['service']}  |  {c['status']}")

    lines.append("")
    lines.append("=" * 70)
    lines.append("END OF AUDIT")
    lines.append("=" * 70)

    return "\n".join(lines)


# =====================================================
# Entry point
# =====================================================

def main():
    if len(sys.argv) < 3:
        print("Usage: python connection_audit.py <client> \"<Admin First Last>\"")
        print("Example: python connection_audit.py blades \"Andrew Blades\"")
        sys.exit(1)

    client = sys.argv[1]
    admin_name = sys.argv[2]

    # Validate data exists
    flow_raw = Path('data') / f'{client}-flow' / 'raw'
    if not flow_raw.exists():
        print(f"ERROR: Flow data directory not found: {flow_raw}")
        print(f"Run Flow extraction first: python -m src.extractors.main --client {client}-flow --extract-all")
        sys.exit(1)

    # Run audit
    audit = run_audit(client, admin_name)

    # Output
    output_dir = Path('output') / client
    output_dir.mkdir(parents=True, exist_ok=True)

    # Text report
    report = generate_report(audit)
    report_path = output_dir / f'{client}_connection_audit.txt'
    report_path.write_text(report, encoding='utf-8')
    print(f"\nReport saved: {report_path}")

    # JSON export
    # Convert sets to lists for JSON serialization
    json_audit = json.loads(json.dumps(audit, default=lambda x: list(x) if isinstance(x, set) else str(x)))
    json_path = output_dir / f'{client}_connection_audit.json'
    json_path.write_text(json.dumps(json_audit, indent=2), encoding='utf-8')
    print(f"JSON saved:   {json_path}")

    # Print the report
    print("\n")
    print(report)


if __name__ == '__main__':
    main()
